"""The administrator's side: system settings (kept in the database, changed from the page, no restart) and what the system is doing.

A setting has a default, a type and limits; anything outside them is refused with a sentence, never clipped silently. Reading a setting is
cheap (a small cache) so the rest of the code can ask for one on every request."""
from __future__ import annotations

import json
import os
import shutil
import sys
import threading
import time
from typing import Any, Optional

from . import store

START = time.time()


# key -> (default, kind, lo, hi, group, label, help)
SPEC: dict[str, tuple] = {
    "time_limit_default": (0, "int", 0, 600, "solver", "เวลาจัดตารางตั้งต้น (วินาที)",
                           "0 = ให้ระบบเลือกเองตามขนาดข้อมูล (แนะนำ) ใส่เลขเมื่ออยากให้ทุกครั้งที่ผู้ใช้ไม่ได้ระบุเวลาใช้ค่านี้"),
    "time_limit_max": (600, "int", 10, 600, "solver", "เวลาจัดตารางสูงสุดที่ยอมให้ (วินาที)",
                       "ผู้ใช้ตั้งเวลานานกว่านี้ ระบบตัดให้เหลือเท่านี้ ใช้กันเซิร์ฟเวอร์ถูกใช้นานเกินไป"),
    "upload_max_mb": (25, "int", 1, 200, "upload", "ขนาดไฟล์อัปโหลดสูงสุดต่อครั้ง (MB)",
                      "รวมทุกไฟล์ที่ส่งพร้อมกันในครั้งเดียว ใหญ่กว่านี้ระบบปฏิเสธและบอกเหตุผล"),
    "llm_enabled": (False, "bool", None, None, "ai", "เปิดใช้ผู้ช่วย AI (LLM)",
                    "ค่าเริ่มต้นคือปิด (LLM ตอบช้า) ปิดอยู่ ผู้ช่วยพิมพ์เงื่อนไขใช้เฉพาะตัวอ่านภาษาไทยแบบกฎในตัว แม้เซิร์ฟเวอร์จะตั้งคีย์ไว้ เปิดเมื่ออยากให้ LLM ช่วยตีความ (คีย์ไม่แสดงในหน้านี้)"),
    "session_hours": (12, "int", 1, 168, "login", "อายุการเข้าสู่ระบบ (ชั่วโมง)", "ครบเวลานี้ต้องเข้าสู่ระบบใหม่"),
    "login_max_failures": (5, "int", 0, 50, "login", "ใส่รหัสผิดได้กี่ครั้งก่อนล็อก",
                           "0 = ไม่ล็อก นับแยกตามชื่อผู้ใช้และเครื่องที่เข้า"),
    "login_lock_minutes": (10, "int", 1, 1440, "login", "ล็อกการเข้าระบบนานกี่นาที", "ใช้เมื่อใส่รหัสผิดครบจำนวนด้านบน"),
    "builtin_off": (False, "bool", None, None, "login", "ปิดบัญชีเริ่มต้นของครูและนักเรียน",
                    "เปิดแล้ว บัญชี teacher / student ที่ตั้งรหัสไว้ใน environment เข้าระบบไม่ได้ เหลือแต่บัญชีที่ผู้ดูแลสร้างในหน้า “ผู้ใช้” (บัญชี admin เริ่มต้นยังใช้ได้เสมอ)"),
    "signup_open": (False, "bool", None, None, "login", "เปิดรับสมัครสมาชิก",
                    "เปิดแล้ว หน้าเข้าสู่ระบบมีลิงก์ “สมัครสมาชิก” ครูและนักศึกษาสมัครเองได้ แต่ต้องรอผู้ดูแลอนุมัติในหน้า “ผู้ใช้” ก่อนจึงเข้าระบบได้"),
    "signup_max_pending": (50, "int", 1, 500, "login", "คำขอสมัครที่รออนุมัติได้สูงสุด",
                           "เกินจำนวนนี้ระบบไม่รับคำขอใหม่จนกว่าผู้ดูแลจะอนุมัติหรือปฏิเสธบางส่วน ใช้กันคนสมัครรัวจนรายการท่วม"),
    "maintenance": (False, "bool", None, None, "maintenance", "โหมดปิดปรับปรุง",
                    "เปิดแล้ว ครูและนักเรียนเข้าใช้ไม่ได้ (เห็นข้อความด้านล่าง) ผู้ดูแลยังใช้ได้ตามปกติ ใช้ตอนสำรอง/ย้ายข้อมูล"),
    "maintenance_message": ("ระบบปิดปรับปรุงชั่วคราว กรุณาลองใหม่ภายหลัง", "text", 0, 300, "maintenance", "ข้อความที่ผู้ใช้เห็นตอนปิดปรับปรุง", ""),
}
GROUPS = [("solver", "การจัดตาราง"), ("upload", "การอัปโหลดไฟล์"), ("ai", "ผู้ช่วย AI"), ("login", "การเข้าสู่ระบบ"), ("maintenance", "โหมดปิดปรับปรุง")]

_CACHE: dict = {"at": 0.0, "rows": {}}
_LOCK = threading.Lock()
_TTL = 2.0


def _rows() -> dict:
    now = time.time()
    with _LOCK:
        if now - _CACHE["at"] > _TTL:
            try:
                _CACHE["rows"] = store.settings_all()
            except Exception:           # the database is not open (a unit test of another module): defaults
                _CACHE["rows"] = {}
            _CACHE["at"] = now
        return _CACHE["rows"]


def invalidate() -> None:
    with _LOCK:
        _CACHE["at"] = 0.0


def get(key: str) -> Any:
    default = SPEC[key][0]
    raw = _rows().get(key)
    if raw is None:
        return default
    try:
        return json.loads(raw[0])
    except ValueError:
        return default


def coerce(key: str, value: Any) -> Any:
    """The value as the setting's type, or ValueError with a sentence that says what is wrong."""
    default, kind, lo, hi, _g, label, _h = SPEC[key]
    if kind == "bool":
        if isinstance(value, bool):
            return value
        if str(value).strip().lower() in ("1", "true", "on", "yes", "ใช่", "เปิด"):
            return True
        if str(value).strip().lower() in ("0", "false", "off", "no", "ไม่", "ปิด"):
            return False
        raise ValueError(f"{label}: ต้องเป็น เปิด หรือ ปิด")
    if kind == "text":
        v = str(value if value is not None else "").strip()
        if len(v) > hi:
            raise ValueError(f"{label}: ยาวเกิน {hi} ตัวอักษร")
        return v
    try:
        if isinstance(value, bool):
            raise ValueError
        n = int(float(str(value).strip()))
    except (TypeError, ValueError):
        raise ValueError(f"{label}: ต้องเป็นจำนวนเต็ม")
    if not lo <= n <= hi:
        raise ValueError(f"{label}: ต้องอยู่ระหว่าง {lo} ถึง {hi}")
    return n


def save(changes: dict, who: str) -> None:
    """All or nothing. `None` puts a setting back to its default."""
    clean, forget = {}, []
    for k, v in changes.items():
        if k not in SPEC:
            raise ValueError(f"ไม่รู้จักการตั้งค่า '{k}'")
        if v is None:
            forget.append(k)
        else:
            clean[k] = json.dumps(coerce(k, v), ensure_ascii=False)
    if clean:
        store.settings_save(clean, who)
    if forget:
        store.settings_forget(forget)
    invalidate()


def listing() -> list[dict]:
    rows = _rows()
    out = []
    for key, (default, kind, lo, hi, group, label, help_) in SPEC.items():
        saved = rows.get(key)
        out.append({"key": key, "group": group, "label": label, "help": help_, "kind": kind, "min": lo, "max": hi, "default": default,
                    "value": get(key), "is_default": saved is None, "updated": saved[1] if saved else None, "updated_by": saved[2] if saved else ""})
    return out


# ---------------------------------------------------------------- the rules the settings drive
def clamp_limit(requested: Optional[float], auto: float) -> float:
    """The time limit of a run: what was asked, else the default setting, else the automatic choice; never above the maximum."""
    base = float(requested) if requested else (float(get("time_limit_default")) or float(auto))
    return max(2.0, min(float(get("time_limit_max")), base))


def session_expired(at: Optional[float], now: Optional[float] = None) -> bool:
    if not at:
        return False
    return ((now or time.time()) - float(at)) > get("session_hours") * 3600


_FAILS: dict = {}
_FAILS_LOCK = threading.Lock()


def login_locked(key: str, now: Optional[float] = None) -> int:
    """Seconds left of the lock for this username+machine (0 = free)."""
    limit = get("login_max_failures")
    if not limit:
        return 0
    now = now or time.time()
    span = get("login_lock_minutes") * 60
    with _FAILS_LOCK:
        hits = [t for t in _FAILS.get(key, []) if now - t < span]
        _FAILS[key] = hits
        return int(span - (now - hits[0])) + 1 if len(hits) >= limit else 0


def login_failed(key: str, now: Optional[float] = None) -> None:
    with _FAILS_LOCK:
        _FAILS.setdefault(key, []).append(now or time.time())


def login_ok(key: str) -> None:
    with _FAILS_LOCK:
        _FAILS.pop(key, None)


def reset_login_failures() -> None:
    with _FAILS_LOCK:
        _FAILS.clear()


# ---------------------------------------------------------------- what the system is doing
def _git_version() -> str:
    import subprocess
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=3, cwd=os.path.dirname(os.path.dirname(__file__)))
        return out.stdout.strip() if out.returncode == 0 else ""
    except Exception:
        return ""


def _rss_mb() -> Optional[float]:
    try:
        with open("/proc/self/statm") as f:
            return round(int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 1048576, 1)
    except Exception:
        return None


def system_info(data_dir) -> dict:
    try:
        du = shutil.disk_usage(str(data_dir))
        disk = {"free_gb": round(du.free / 1e9, 1), "total_gb": round(du.total / 1e9, 1)}
    except OSError:
        disk = {"free_gb": None, "total_gb": None}
    try:
        import ortools
        ort = ortools.__version__
    except Exception:
        ort = ""
    return {"version": _git_version() or "ไม่ทราบ", "python": sys.version.split()[0], "ortools": ort, "cpus": os.cpu_count() or 1,
            "uptime_s": int(time.time() - START), "db_mb": round(store.db_bytes() / 1048576, 2), "memory_mb": _rss_mb(), **disk}


def health_checks(info: dict, insecure: list, llm: dict) -> list[dict]:
    """Things the administrator should know are wrong (or fine): [{ok, text, hint}]."""
    out = []
    free = info.get("free_gb")
    out.append({"ok": free is None or free >= 1.0, "text": "พื้นที่ว่างของดิสก์" + (f" {free} GB" if free is not None else " (อ่านไม่ได้)"),
                "hint": "" if free is None or free >= 1.0 else "เหลือน้อยกว่า 1 GB ฐานข้อมูลและไฟล์สำรองอาจเขียนไม่ได้"})
    out.append({"ok": not insecure, "text": "รหัสผ่านและคีย์ลับ" + (": ตั้งค่าเองครบแล้ว" if not insecure else ": ยังใช้ค่าเริ่มต้นอยู่"),
                "hint": "" if not insecure else "ตั้ง TT_ADMIN_PASSWORD, TT_TEACHER_PASSWORD, TT_STUDENT_PASSWORD, TT_SECRET ก่อนเปิดให้คนอื่นใช้ (ดู DEPLOY.md)"})
    mem = info.get("memory_mb")
    out.append({"ok": mem is None or mem < 2500, "text": "หน่วยความจำของระบบ" + (f" {mem} MB" if mem is not None else " (อ่านไม่ได้)"),
                "hint": "" if mem is None or mem < 2500 else "ใช้มากผิดปกติ ถ้ามีงานใหญ่ค้างอยู่ให้ยกเลิก หรือรีสตาร์ตระบบ"})
    out.append({"ok": True, "text": "ผู้ช่วย AI (LLM): " + (f"ต่อไว้ ({llm.get('model', '')})" + ("" if get("llm_enabled") else " แต่ปิดใช้ในหน้าตั้งค่า") if llm else "ไม่ได้ต่อ ใช้ตัวอ่านภาษาไทยแบบกฎในตัว"), "hint": ""})
    try:
        waiting = store.user_pending_count()
    except Exception:           # the database is not open (a unit test of another module)
        waiting = 0
    if waiting:
        out.append({"ok": False, "text": f"มีคำขอสมัครสมาชิกรออนุมัติ {waiting} รายการ",
                    "hint": "ไปที่แท็บ “ผู้ใช้” ตรวจชื่อและรหัสประจำตัว แล้วกดอนุมัติหรือปฏิเสธ"})
    elif get("signup_open"):
        out.append({"ok": True, "text": "เปิดรับสมัครสมาชิกอยู่ ไม่มีคำขอที่รออนุมัติ", "hint": ""})
    if get("maintenance"):
        out.append({"ok": False, "text": "โหมดปิดปรับปรุงเปิดอยู่", "hint": "ครูและนักเรียนเข้าใช้ไม่ได้จนกว่าจะปิดในหน้าตั้งค่า"})
    return out
