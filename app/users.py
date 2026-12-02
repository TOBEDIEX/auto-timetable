"""Accounts made on the administrator's page (or asked for on the sign-up form and approved there), next to the three built-in ones (admin / teacher / student, whose passwords come from the environment).

  * a password is kept only as PBKDF2-HMAC-SHA256 (200,000 rounds, its own salt); nothing here ever writes one to a log or an answer except the
    temporary one the administrator is shown once after a reset;
  * every request of a signed-in database account is checked against the table (small cache), so a closed or deleted account stops at its next click;
  * a teacher / student account may be limited to some colleges; the administrator always sees all of them.

Rules the page cannot break: nobody closes / deletes / demotes themself. The built-in admin account (its password is in the environment) can be neither
closed nor deleted from the page, so the system always has an administrator who can get in.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import threading
import time
from typing import Optional

from . import store

ROUNDS = 200_000
ROLES = ("admin", "teacher", "student")
ROLE_TH = {"admin": "ผู้ดูแลระบบ", "teacher": "ครู", "student": "นักเรียน"}
MIN_PASSWORD = 8
_CACHE: dict = {}
_LOCK = threading.Lock()
_TTL = 2.0


class UserError(Exception):
    """A request the rules refuse; the message is shown to the administrator (Thai)."""


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), ROUNDS)
    return f"pbkdf2_sha256${ROUNDS}${salt}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        kind, rounds, salt, want = stored.split("$")
        if kind != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", str(password).encode("utf-8"), bytes.fromhex(salt), int(rounds))
        return hmac.compare_digest(dk.hex(), want)
    except (ValueError, TypeError):
        return False


def valid_username(name: str, builtin) -> str:
    name = str(name or "").strip()
    if not re.fullmatch(r"[\w.\-\u0e00-\u0e7f]{3,32}", name):
        raise UserError("ชื่อผู้ใช้ต้องยาว 3–32 ตัวอักษร ใช้ได้เฉพาะตัวอักษร ตัวเลข จุด ขีดกลาง และขีดล่าง (ไม่มีช่องว่าง)")
    if name.lower() in {b.lower() for b in builtin}:
        raise UserError(f"ชื่อ {name} ใช้ไม่ได้ เพราะเป็นชื่อบัญชีเริ่มต้นของระบบ")
    return name


def valid_password(pw: str) -> str:
    pw = str(pw or "")
    if len(pw) < MIN_PASSWORD:
        raise UserError(f"รหัสผ่านต้องยาวอย่างน้อย {MIN_PASSWORD} ตัวอักษร")
    return pw


def temp_password() -> str:
    alphabet = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKMNPQRSTUVWXYZ23456789"   # no 0/O, 1/l/I: read aloud or off a screen without mistakes
    return "".join(secrets.choice(alphabet) for _ in range(10))


def invalidate() -> None:
    with _LOCK:
        _CACHE.clear()


def fresh(uid: int) -> Optional[dict]:
    """The row of a database account as it is now (cached for a couple of seconds); None when it is gone."""
    now = time.time()
    with _LOCK:
        hit = _CACHE.get(uid)
        if hit and now - hit[0] < _TTL:
            return hit[1]
    row = store.user_get(uid)
    with _LOCK:
        _CACHE[uid] = (now, row)
    return row


def authenticate(username: str, password: str, builtin: dict, builtin_off: bool = False) -> Optional[dict]:
    """The account that matches, or None. A database account comes back with `active` (the caller says "closed" only after the password was right).
    A built-in teacher / student account is refused while the administrator has switched those off."""
    row = store.user_by_name(username, with_hash=True)
    if row is not None:
        if not verify_password(password, row["pw_hash"]):
            return None
        return {"uid": row["id"], "username": row["username"], "role": row["role"], "active": row["active"], "builtin": False,
                "status": row["status"], "display": row["display_name"] or row["username"]}
    acc = builtin.get(username)
    if acc is None or acc["password"] != password:
        return None
    if builtin_off and acc["role"] != "admin":
        return None
    return {"uid": None, "username": username, "role": acc["role"], "active": True, "builtin": True, "status": "active", "display": username}


def visible_ids(sess_user: dict) -> Optional[set]:
    """None = every college; otherwise the college ids this signed-in user may open (an administrator and a built-in account see all)."""
    uid = (sess_user or {}).get("uid")
    if uid is None or (sess_user or {}).get("role") == "admin":
        return None
    row = fresh(uid)
    if row is None or row["scope"] != "some":
        return None
    return set(row["colleges"])


def create(username: str, display_name: str, role: str, password: Optional[str], scope: str, colleges: list, builtin, by: str, ref_id: str = "") -> tuple[dict, str]:
    """(the new account, the password to show once: "" when the administrator chose it)."""
    username = valid_username(username, builtin)
    if role not in ROLES:
        raise UserError("บทบาทต้องเป็น ผู้ดูแลระบบ ครู หรือ นักเรียน")
    shown = ""
    if not str(password or "").strip():
        password = shown = temp_password()
    valid_password(password)
    scope = "all" if role == "admin" or scope != "some" else "some"
    try:
        uid = store.user_add(username, str(display_name or "").strip()[:80], role, hash_password(password), scope, list(colleges or []), by,
                           ref_id=re.sub(r"\s+", "", str(ref_id or ""))[:30])
    except store.StoreError as e:
        raise UserError(str(e))
    invalidate()
    return store.user_get(uid), shown


def _identity(row: dict, body: dict, builtin) -> dict:
    """The fields that say who the account is: name shown, user name, student / teacher number (each only when the request carries it)."""
    fields: dict = {}
    if "display_name" in body:
        fields["display_name"] = re.sub(r"\s+", " ", str(body["display_name"] or "")).strip()[:80]
    if "ref_id" in body:
        fields["ref_id"] = re.sub(r"\s+", "", str(body["ref_id"] or ""))[:30]
    if "username" in body and str(body["username"] or "").strip() != row["username"]:
        fields["username"] = valid_username(body["username"], builtin)   # the same rules as when it was made; a taken name is refused by the table
    return fields


def update(uid: int, body: dict, me_uid: Optional[int], builtin=()) -> dict:
    row = store.user_get(uid)
    if row is None:
        raise UserError("ไม่พบบัญชีนี้")
    fields: dict = _identity(row, body, builtin)
    role = body.get("role", row["role"])
    if role not in ROLES:
        raise UserError("บทบาทต้องเป็น ผู้ดูแลระบบ ครู หรือ นักเรียน")
    active = bool(body["active"]) if "active" in body else row["active"]
    if uid == me_uid and (role != row["role"] or not active):
        raise UserError("แก้บทบาทหรือปิดบัญชีของตัวเองไม่ได้ ให้ผู้ดูแลคนอื่นทำให้")
    fields["role"], fields["active"] = role, active
    scope = body.get("scope", row["scope"])
    scope = "all" if role == "admin" or scope != "some" else "some"
    fields["scope"] = scope
    colleges = body.get("colleges") if scope == "some" and "colleges" in body else None
    if scope == "some" and colleges is None and row["scope"] != "some":
        colleges = []
    try:
        store.user_update(uid, fields, colleges)
    except store.StoreError as e:
        raise UserError(str(e))
    invalidate()
    return store.user_get(uid)


def delete(uid: int, me_uid: Optional[int]) -> dict:
    row = store.user_get(uid)
    if row is None:
        raise UserError("ไม่พบบัญชีนี้")
    if uid == me_uid:
        raise UserError("ลบบัญชีของตัวเองไม่ได้")
    store.user_delete(uid)
    invalidate()
    return row


def reset_password(uid: int, chosen: Optional[str] = None) -> str:
    """A new password the owner must replace at the next sign-in. The administrator may type one; otherwise a random one is made.
    Returns the password to SHOW (the random one); "" when the administrator typed it (they know it)."""
    if store.user_get(uid) is None:
        raise UserError("ไม่พบบัญชีนี้")
    if chosen is not None and str(chosen) != "":
        pw = valid_password(chosen)
        store.user_update(uid, {"pw_hash": hash_password(pw), "must_change": True})
        invalidate()
        return ""
    pw = temp_password()
    store.user_update(uid, {"pw_hash": hash_password(pw), "must_change": True})   # the administrator saw it: the owner must choose another at once
    invalidate()
    return pw


def change_password(uid: int, current: str, new: str) -> None:
    row = store.user_get(uid, with_hash=True)
    if row is None:
        raise UserError("ไม่พบบัญชีนี้")
    if not verify_password(current, row["pw_hash"]):
        raise UserError("รหัสผ่านเดิมไม่ถูกต้อง")
    valid_password(new)
    if new == current:
        raise UserError("รหัสผ่านใหม่ต้องไม่ซ้ำกับรหัสเดิม")
    store.user_update(uid, {"pw_hash": hash_password(new), "must_change": False})
    invalidate()


# ---------------------------------------------------------------- sign-up: asked for by the person, approved by the administrator
SIGNUP_ROLES = ("teacher", "student")
SIGNUP_PER_HOUR = 5
_SIGNUPS: dict = {}


def reset_signup_limits() -> None:
    _SIGNUPS.clear()


def _signup_rate(ip: str) -> None:
    now = time.time()
    hits = [t for t in _SIGNUPS.get(ip, []) if now - t < 3600]
    if len(hits) >= SIGNUP_PER_HOUR:
        raise UserError("สมัครจากเครื่องนี้บ่อยเกินไป กรุณารอสักครู่แล้วลองใหม่")
    hits.append(now)
    _SIGNUPS[ip] = hits


def _same_name(a: str, b: str) -> bool:
    flat = lambda s: re.sub(r"\s+", "", str(s or "")).lower()
    return bool(flat(a)) and flat(a) == flat(b)


def signup(username: str, display_name: str, ref_id: str, role: str, affiliation, password: str, builtin, ip: str, max_pending: int) -> dict:
    """A pending account. It cannot sign in until the administrator approves it. Only a teacher or a student can ask; never an administrator."""
    if role not in SIGNUP_ROLES:
        raise UserError("สมัครได้เฉพาะบทบาท ครู หรือ นักเรียน/นักศึกษา")
    username = valid_username(username, builtin)
    display_name = re.sub(r"\s+", " ", str(display_name or "")).strip()
    if len(display_name) < 3:
        raise UserError("กรุณากรอกชื่อ-นามสกุลจริง เพื่อให้ผู้ดูแลตรวจสอบได้")
    ref_id = re.sub(r"\s+", "", str(ref_id or ""))[:30]
    if role == "student" and not ref_id:
        raise UserError("นักศึกษาต้องกรอกรหัสนักศึกษา")
    valid_password(password)
    affiliation = re.sub(r"\s+", " ", str(affiliation or "")).strip()
    if len(affiliation) < 3:
        raise UserError("กรุณาเลือกหรือพิมพ์ชื่อวิทยาลัยที่สังกัด")
    if len(affiliation) > 120:
        raise UserError("ชื่อวิทยาลัยยาวเกินไป (ไม่เกิน 120 ตัวอักษร)")
    # the college the person says they belong to is a name, not a right: the colleges they may open are chosen by the administrator
    # on approval (a college of the same name that is already in the system is ticked for them)
    linked = [c["id"] for c in store.list_colleges() if _same_name(c["name"], affiliation)]
    if store.user_pending_count() >= max(1, int(max_pending)):
        raise UserError("ตอนนี้มีคำขอสมัครรออนุมัติจำนวนมาก กรุณาติดต่อผู้ดูแลระบบโดยตรง")
    _signup_rate(ip or "-")
    try:
        uid = store.user_add(username, display_name[:80], role, hash_password(password), "some", linked, "signup", status="pending", ref_id=ref_id, requested_ip=(ip or "")[:64], affiliation=affiliation)
    except store.StoreError as e:
        raise UserError(str(e))
    invalidate()
    return store.user_get(uid)


def approve(uid: int, body: dict, builtin=()) -> dict:
    """Open a pending account. The administrator may correct the role, the name and the colleges first (an administrator role is not offered here:
    that is made on the accounts page, on purpose)."""
    row = store.user_get(uid)
    if row is None:
        raise UserError("ไม่พบบัญชีนี้")
    if row["status"] != "pending":
        raise UserError("บัญชีนี้ไม่ได้อยู่ในสถานะรออนุมัติ")
    role = body.get("role", row["role"])
    if role not in SIGNUP_ROLES:
        raise UserError("อนุมัติได้เฉพาะบทบาท ครู หรือ นักเรียน/นักศึกษา (ผู้ดูแลระบบต้องสร้างจากปุ่ม “เพิ่มผู้ใช้”)")
    scope = "some" if body.get("scope", "some") == "some" else "all"
    colleges = list(body.get("colleges", row["colleges"])) if scope == "some" else None
    fields = {"role": role, "status": "active", "active": True, "scope": scope, **_identity(row, body, builtin)}
    if not fields.get("display_name", row["display_name"]):
        fields["display_name"] = row["display_name"]
    try:
        store.user_update(uid, fields, colleges)
    except store.StoreError as e:
        raise UserError(str(e))
    invalidate()
    return store.user_get(uid)


def reject(uid: int) -> dict:
    row = store.user_get(uid)
    if row is None:
        raise UserError("ไม่พบบัญชีนี้")
    if row["status"] != "pending":
        raise UserError("บัญชีนี้ไม่ได้อยู่ในสถานะรออนุมัติ")
    store.user_update(uid, {"status": "rejected", "active": False})
    invalidate()
    return store.user_get(uid)
