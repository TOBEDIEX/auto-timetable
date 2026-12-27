"""The database of colleges (SQLite, one file): every college keeps its own data set, conditions, timetable, uploaded files, form header and logo.

  colleges  one row per college. `norm` is the name with spaces and punctuation removed; it is UNIQUE, so two rows can never be the same college.
  states    the college's working state as one JSON document (problem, conditions, findings, timetable, form header ...)
  sources   the uploaded files as they were (zips expanded), so step 2 can show and edit them after a restart

Nothing here knows about the timetable itself: main.py hands over documents and gets them back. Writes are serialised by one lock and
done in transactions (WAL mode), so a crash never leaves half a college.
"""
from __future__ import annotations

import gzip
import json
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
from pathlib import Path
from typing import Optional

_LOCK = threading.RLock()
_DB: Optional[sqlite3.Connection] = None
_PATH: Optional[Path] = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS colleges (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL,
  norm TEXT NOT NULL UNIQUE,
  created REAL NOT NULL,
  updated REAL NOT NULL,
  summary TEXT NOT NULL DEFAULT '{}',
  logo BLOB
);
CREATE TABLE IF NOT EXISTS states (
  college_id INTEGER PRIMARY KEY REFERENCES colleges(id) ON DELETE CASCADE,
  doc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sources (
  college_id INTEGER NOT NULL REFERENCES colleges(id) ON DELETE CASCADE,
  idx INTEGER NOT NULL,
  name TEXT NOT NULL,
  data BLOB NOT NULL,
  edited INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (college_id, idx)
);
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT NOT NULL,
  uname TEXT NOT NULL UNIQUE,
  display_name TEXT NOT NULL DEFAULT '',
  role TEXT NOT NULL,
  pw_hash TEXT NOT NULL,
  active INTEGER NOT NULL DEFAULT 1,
  scope TEXT NOT NULL DEFAULT 'all',
  created REAL NOT NULL,
  created_by TEXT NOT NULL DEFAULT '',
  last_login REAL,
  last_ip TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'active',
  ref_id TEXT NOT NULL DEFAULT '',
  must_change INTEGER NOT NULL DEFAULT 0,
  requested REAL,
  requested_ip TEXT NOT NULL DEFAULT '',
  affiliation TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS user_colleges (
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  college_id INTEGER NOT NULL REFERENCES colleges(id) ON DELETE CASCADE,
  PRIMARY KEY (user_id, college_id)
);
CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  updated REAL NOT NULL,
  updated_by TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts REAL NOT NULL,
  actor TEXT NOT NULL DEFAULT '',
  action TEXT NOT NULL,
  college_id INTEGER,
  college TEXT NOT NULL DEFAULT '',
  detail TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS job_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job TEXT NOT NULL,
  college_id INTEGER,
  college TEXT NOT NULL DEFAULT '',
  method TEXT NOT NULL DEFAULT '',
  time_limit REAL,
  started REAL NOT NULL,
  seconds REAL NOT NULL DEFAULT 0,
  status TEXT NOT NULL,
  placed INTEGER,
  demand INTEGER,
  error TEXT NOT NULL DEFAULT ''
);
"""
AUTO_PREFIX = "ไม่ระบุชื่อ"


class StoreError(Exception):
    """A request the database cannot honour; the message is shown to the user (Thai)."""


def norm(name: str) -> str:
    """Two spellings of one name must compare equal: case, spaces and punctuation do not count."""
    return re.sub(r"[\s\.\,\-\_\/\(\)\[\]\"'“”‘’:;·]+", "", str(name or "")).lower()


def is_auto_name(name: str) -> bool:
    return str(name or "").startswith(AUTO_PREFIX)


def init(path) -> None:
    """Open (and create) the database. Calling it again with another path switches to that file (used by tests)."""
    global _DB, _PATH
    with _LOCK:
        if _DB is not None:
            _DB.close()
        _PATH = Path(path)
        _PATH.parent.mkdir(parents=True, exist_ok=True)
        _DB = sqlite3.connect(str(_PATH), check_same_thread=False, isolation_level=None)
        _DB.row_factory = sqlite3.Row
        _DB.execute("PRAGMA journal_mode=WAL")
        _DB.execute("PRAGMA foreign_keys=ON")
        _DB.executescript(SCHEMA)
        have = {r["name"] for r in _DB.execute("PRAGMA table_info(users)")}
        for col, ddl in (("status", "TEXT NOT NULL DEFAULT 'active'"), ("ref_id", "TEXT NOT NULL DEFAULT ''"), ("must_change", "INTEGER NOT NULL DEFAULT 0"),
                         ("requested", "REAL"), ("requested_ip", "TEXT NOT NULL DEFAULT ''"), ("affiliation", "TEXT NOT NULL DEFAULT ''"),
                         ("consent_at", "REAL"), ("consent_version", "TEXT NOT NULL DEFAULT ''"), ("delete_requested", "REAL")):
            if col not in have:   # a database made before sign-up existed keeps every account as it was (all active)
                _DB.execute(f"ALTER TABLE users ADD COLUMN {col} {ddl}")


def _db() -> sqlite3.Connection:
    if _DB is None:
        raise StoreError("ฐานข้อมูลยังไม่พร้อม")
    return _DB


class _Tx:
    def __enter__(self):
        _LOCK.acquire()
        _db().execute("BEGIN IMMEDIATE")
        return _db()

    def __exit__(self, et, ev, tb):
        try:
            _db().execute("ROLLBACK" if et else "COMMIT")
        finally:
            _LOCK.release()
        return False


# ---------------------------------------------------------------- colleges
def _row(r) -> dict:
    return {"id": r["id"], "name": r["name"], "created": r["created"], "updated": r["updated"], "summary": json.loads(r["summary"] or "{}"),
            "has_logo": bool(r["logo"]) if "logo" in r.keys() else False}


def list_colleges(with_data_only: bool = True) -> list[dict]:
    with _LOCK:
        rows = _db().execute("SELECT id, name, created, updated, summary, (logo IS NOT NULL) AS logo FROM colleges ORDER BY updated DESC").fetchall()
    out = [_row(r) for r in rows]
    return [c for c in out if c["summary"].get("groups")] if with_data_only else out


def get(cid: int) -> Optional[dict]:
    with _LOCK:
        r = _db().execute("SELECT id, name, created, updated, summary, (logo IS NOT NULL) AS logo FROM colleges WHERE id=?", (cid,)).fetchone()
    return _row(r) if r else None


def find_by_name(name: str) -> Optional[dict]:
    with _LOCK:
        r = _db().execute("SELECT id, name, created, updated, summary, (logo IS NOT NULL) AS logo FROM colleges WHERE norm=?", (norm(name),)).fetchone()
    return _row(r) if r else None


def similar(name: str, limit: int = 3) -> list[dict]:
    """Colleges whose name is close to `name` but not the same: one contains the other, or the two read almost alike
    (a spelling slip, a missing word). Used to ask "is this the same college?" before a second copy is made."""
    from difflib import SequenceMatcher
    key = norm(name)
    out = []
    if len(key) < 4:
        return out
    for c in list_colleges(with_data_only=False):
        other = norm(c["name"])
        if other == key or is_auto_name(c["name"]):
            continue
        short, long_ = sorted((key, other), key=len)
        if (len(short) >= 5 and short in long_) or SequenceMatcher(None, key, other).ratio() >= 0.85:
            out.append(c)
    return out[:limit]


def create(name: str) -> int:
    """A new college. The name must be new: a repeated name raises StoreError (the caller decides between replace and add)."""
    name = re.sub(r"\s+", " ", str(name or "")).strip()[:120]
    if not name:
        raise StoreError("ต้องระบุชื่อวิทยาลัย")
    with _Tx() as db:
        if db.execute("SELECT 1 FROM colleges WHERE norm=?", (norm(name),)).fetchone():
            raise StoreError(f"มีวิทยาลัยชื่อ {name} อยู่แล้ว")
        now = time.time()
        cur = db.execute("INSERT INTO colleges (name, norm, created, updated) VALUES (?,?,?,?)", (name, norm(name), now, now))
        return int(cur.lastrowid)


def create_unnamed() -> int:
    """A college whose name is not known yet ("ไม่ระบุชื่อ 1", 2 ...): the first upload of a client that did not say which college this is."""
    with _Tx() as db:
        n = 1
        while db.execute("SELECT 1 FROM colleges WHERE norm=?", (norm(f"{AUTO_PREFIX} {n}"),)).fetchone():
            n += 1
        name = f"{AUTO_PREFIX} {n}"
        now = time.time()
        return int(db.execute("INSERT INTO colleges (name, norm, created, updated) VALUES (?,?,?,?)", (name, norm(name), now, now)).lastrowid)


def rename(cid: int, name: str) -> None:
    name = re.sub(r"\s+", " ", str(name or "")).strip()[:120]
    if not name:
        raise StoreError("ต้องระบุชื่อวิทยาลัย")
    with _Tx() as db:
        other = db.execute("SELECT id FROM colleges WHERE norm=?", (norm(name),)).fetchone()
        if other and other["id"] != cid:
            raise StoreError(f"มีวิทยาลัยชื่อ {name} อยู่แล้ว")
        db.execute("UPDATE colleges SET name=?, norm=?, updated=? WHERE id=?", (name, norm(name), time.time(), cid))


def delete(cid: int) -> None:
    with _Tx() as db:
        db.execute("DELETE FROM sources WHERE college_id=?", (cid,))
        db.execute("DELETE FROM states WHERE college_id=?", (cid,))
        db.execute("DELETE FROM colleges WHERE id=?", (cid,))


def purge_empty() -> int:
    """Colleges that never got a data set (an upload that failed after the row was made). Returns how many were removed."""
    n = 0
    for c in list_colleges(with_data_only=False):
        if not c["summary"].get("groups") and not _has_state(c["id"]):
            delete(c["id"])
            n += 1
    return n


def _has_state(cid: int) -> bool:
    with _LOCK:
        r = _db().execute("SELECT doc FROM states WHERE college_id=?", (cid,)).fetchone()
    if not r:
        return False
    try:
        return bool(json.loads(r["doc"]).get("problem"))
    except Exception:
        return False


# ---------------------------------------------------------------- state document
def save_state(cid: int, doc: dict, summary: dict) -> None:
    text = json.dumps(doc, ensure_ascii=False)
    with _Tx() as db:
        db.execute("INSERT INTO states (college_id, doc) VALUES (?,?) ON CONFLICT(college_id) DO UPDATE SET doc=excluded.doc", (cid, text))
        db.execute("UPDATE colleges SET updated=?, summary=? WHERE id=?", (time.time(), json.dumps(summary, ensure_ascii=False), cid))


def load_state(cid: int) -> Optional[dict]:
    with _LOCK:
        r = _db().execute("SELECT doc FROM states WHERE college_id=?", (cid,)).fetchone()
    return json.loads(r["doc"]) if r else None


# ---------------------------------------------------------------- uploaded files
def save_sources(cid: int, files: list[tuple[str, bytes]], edited: Optional[set] = None) -> None:
    with _Tx() as db:
        db.execute("DELETE FROM sources WHERE college_id=?", (cid,))
        db.executemany("INSERT INTO sources (college_id, idx, name, data, edited) VALUES (?,?,?,?,?)",
                       [(cid, i, n, d, 1 if edited and n in edited else 0) for i, (n, d) in enumerate(files)])


def load_sources(cid: int) -> tuple[list[tuple[str, bytes]], set]:
    with _LOCK:
        rows = _db().execute("SELECT name, data, edited FROM sources WHERE college_id=? ORDER BY idx", (cid,)).fetchall()
    return [(r["name"], bytes(r["data"])) for r in rows], {r["name"] for r in rows if r["edited"]}


# ---------------------------------------------------------------- logo
def set_logo(cid: int, data: Optional[bytes]) -> None:
    with _Tx() as db:
        db.execute("UPDATE colleges SET logo=? WHERE id=?", (data, cid))


def get_logo(cid: int) -> Optional[bytes]:
    with _LOCK:
        r = _db().execute("SELECT logo FROM colleges WHERE id=?", (cid,)).fetchone()
    return bytes(r["logo"]) if r and r["logo"] else None


# ---------------------------------------------------------------- one-time import of the old single-project files
def import_legacy(name: str, doc: dict, summary: dict, files: list[tuple[str, bytes]], edited: set) -> Optional[int]:
    """The data/state.json of the version with one project becomes a college, in one transaction. Nothing is imported twice:
    if the database already holds any college, or one with this name, nothing happens."""
    with _Tx() as db:
        if db.execute("SELECT 1 FROM colleges LIMIT 1").fetchone():
            return None
        now = time.time()
        cid = int(db.execute("INSERT INTO colleges (name, norm, created, updated, summary) VALUES (?,?,?,?,?)",
                             (name, norm(name), now, now, json.dumps(summary, ensure_ascii=False))).lastrowid)
        db.execute("INSERT INTO states (college_id, doc) VALUES (?,?)", (cid, json.dumps(doc, ensure_ascii=False)))
        db.executemany("INSERT INTO sources (college_id, idx, name, data, edited) VALUES (?,?,?,?,?)",
                       [(cid, i, n, d, 1 if n in edited else 0) for i, (n, d) in enumerate(files)])
        return cid


# ---------------------------------------------------------------- admin: settings and the log of timetable jobs
def settings_all() -> dict:
    """{key: (json text, updated, updated_by)} of every setting that was ever saved (the rest use their defaults)."""
    with _LOCK:
        return {r["key"]: (r["value"], r["updated"], r["updated_by"]) for r in _db().execute("SELECT key, value, updated, updated_by FROM settings")}


def settings_save(values: dict, who: str) -> None:
    """All or nothing: {key: json text}."""
    with _Tx() as db:
        for k, v in values.items():
            db.execute("INSERT INTO settings(key, value, updated, updated_by) VALUES(?,?,?,?) "
                       "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated=excluded.updated, updated_by=excluded.updated_by",
                       (k, v, time.time(), who))


def settings_forget(keys: list) -> None:
    with _Tx() as db:
        for k in keys:
            db.execute("DELETE FROM settings WHERE key=?", (k,))


JOB_LOG_KEEP = 2000


def job_log_add(row: dict) -> None:
    with _Tx() as db:
        db.execute("INSERT INTO job_log(job, college_id, college, method, time_limit, started, seconds, status, placed, demand, error) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (row["job"], row.get("college_id"), row.get("college", ""), row.get("method", ""), row.get("time_limit"), row["started"],
                    row.get("seconds", 0), row["status"], row.get("placed"), row.get("demand"), (row.get("error") or "")[:500]))
        db.execute("DELETE FROM job_log WHERE id <= (SELECT MAX(id) FROM job_log) - ?", (JOB_LOG_KEEP,))


def job_log_list(limit: int = 100) -> list[dict]:
    with _LOCK:
        return [dict(r) for r in _db().execute("SELECT * FROM job_log ORDER BY id DESC LIMIT ?", (int(limit),))]


def job_log_counts(since: float) -> dict:
    with _LOCK:
        return {r["status"]: r["n"] for r in _db().execute("SELECT status, COUNT(*) n FROM job_log WHERE started >= ? GROUP BY status", (since,))}


def db_bytes() -> int:
    try:
        return sum(p.stat().st_size for p in (_PATH, Path(str(_PATH) + "-wal"), Path(str(_PATH) + "-shm")) if p and p.exists())
    except OSError:
        return 0


def db_path() -> Optional[Path]:
    return _PATH


# ---------------------------------------------------------------- accounts (the ones made on the administrator's page)
def _user(r, ids) -> dict:
    d = {k: r[k] for k in r.keys() if k != "pw_hash"}
    d["active"] = bool(d["active"])
    d["must_change"] = bool(d.get("must_change"))
    d["colleges"] = sorted(ids.get(r["id"], []))
    return d


def _user_ids(db) -> dict:
    out: dict = {}
    for r in db.execute("SELECT user_id, college_id FROM user_colleges"):
        out.setdefault(r["user_id"], []).append(r["college_id"])
    return out


def user_list() -> list[dict]:
    with _LOCK:
        ids = _user_ids(_db())
        return [_user(r, ids) for r in _db().execute("SELECT * FROM users ORDER BY id")]


def user_get(uid: int, with_hash: bool = False) -> Optional[dict]:
    with _LOCK:
        r = _db().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if r is None:
            return None
        d = _user(r, _user_ids(_db()))
        if with_hash:
            d["pw_hash"] = r["pw_hash"]
        return d


def user_by_name(name: str, with_hash: bool = False) -> Optional[dict]:
    with _LOCK:
        r = _db().execute("SELECT id FROM users WHERE uname=?", (str(name).strip().lower(),)).fetchone()
    return user_get(r["id"], with_hash) if r else None


def user_add(username: str, display_name: str, role: str, pw_hash: str, scope: str, colleges: list, by: str,
             status: str = "active", ref_id: str = "", requested_ip: str = "", affiliation: str = "") -> int:
    with _Tx() as db:
        try:
            now = time.time()
            cur = db.execute("INSERT INTO users(username, uname, display_name, role, pw_hash, active, scope, created, created_by, status, ref_id, requested, requested_ip, affiliation) "
                             "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                             (username, username.lower(), display_name, role, pw_hash, 1 if status == "active" else 0, scope, now, by, status, ref_id,
                              now if status != "active" or by == "signup" else None, requested_ip, affiliation))
        except sqlite3.IntegrityError:
            raise StoreError(f"มีชื่อผู้ใช้ {username} อยู่แล้ว")
        uid = cur.lastrowid
        _set_user_colleges(db, uid, colleges if scope == "some" else [])
        return uid


def _set_user_colleges(db, uid: int, ids: list) -> None:
    db.execute("DELETE FROM user_colleges WHERE user_id=?", (uid,))
    for cid in sorted({int(i) for i in ids}):
        if db.execute("SELECT 1 FROM colleges WHERE id=?", (cid,)).fetchone():
            db.execute("INSERT INTO user_colleges(user_id, college_id) VALUES(?,?)", (uid, cid))


def user_update(uid: int, fields: dict, colleges: Optional[list] = None) -> None:
    allowed = {"display_name", "role", "pw_hash", "active", "scope", "status", "ref_id", "must_change", "username", "affiliation",
               "consent_at", "consent_version", "delete_requested"}
    sets = {k: (int(v) if k in ("active", "must_change") else v) for k, v in fields.items() if k in allowed}
    if "username" in sets:
        sets["uname"] = str(sets["username"]).lower()
    with _Tx() as db:
        if sets:
            try:
                db.execute("UPDATE users SET " + ", ".join(f"{k}=?" for k in sets) + " WHERE id=?", (*sets.values(), uid))
            except sqlite3.IntegrityError:
                raise StoreError(f"มีชื่อผู้ใช้ {sets.get('username', '')} อยู่แล้ว")
        if colleges is not None:
            _set_user_colleges(db, uid, colleges)
        if sets.get("scope") == "all":
            db.execute("DELETE FROM user_colleges WHERE user_id=?", (uid,))


def user_delete(uid: int) -> None:
    with _Tx() as db:
        db.execute("DELETE FROM user_colleges WHERE user_id=?", (uid,))
        db.execute("DELETE FROM users WHERE id=?", (uid,))


def user_login_mark(uid: int, ip: str) -> None:
    with _Tx() as db:
        db.execute("UPDATE users SET last_login=?, last_ip=? WHERE id=?", (time.time(), ip[:64], uid))


def user_active_admins() -> list[int]:
    with _LOCK:
        return [r["id"] for r in _db().execute("SELECT id FROM users WHERE role='admin' AND active=1")]


def user_pending_count() -> int:
    with _LOCK:
        return _db().execute("SELECT COUNT(*) n FROM users WHERE status='pending'").fetchone()["n"]


# ---------------------------------------------------------------- audit log: who did what (append-only, newest AUDIT_KEEP rows)
AUDIT_KEEP = 20000


def audit_add(actor: str, action: str, college_id: Optional[int] = None, college: str = "", detail: str = "") -> None:
    with _Tx() as db:
        db.execute("INSERT INTO audit_log(ts, actor, action, college_id, college, detail) VALUES(?,?,?,?,?,?)",
                   (time.time(), str(actor or "")[:80], str(action)[:60], college_id, str(college or "")[:120], str(detail or "")[:500]))
        db.execute("DELETE FROM audit_log WHERE id <= (SELECT MAX(id) FROM audit_log) - ?", (AUDIT_KEEP,))


def audit_list(limit: int = 200, college_id: Optional[int] = None) -> list[dict]:
    with _LOCK:
        if college_id is None:
            rows = _db().execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (int(limit),))
        else:
            rows = _db().execute("SELECT * FROM audit_log WHERE college_id=? ORDER BY id DESC LIMIT ?", (college_id, int(limit)))
        return [dict(r) for r in rows]


# ---------------------------------------------------------------- safety copies taken before a college is deleted or replaced
# (the daily whole-database copy is tools/backup.py; these are the ones taken at the moment of a destructive step, and they let
#  ONE college come back without touching the others)
SNAP_PREFIX = "pre-"
SNAP_KEEP = {"delete": 40, "replace": 20, "manual": 20}   # one pool per reason: a run of re-uploads can never push out the copy taken before a delete
_SNAP_RE = re.compile(r"^pre-(\d{8}-\d{6})(?:-\d+)?-([a-z]+)\.db\.gz$")


def snapshot_dir() -> Path:
    if _PATH is None:
        raise StoreError("ฐานข้อมูลยังไม่พร้อม")
    return _PATH.parent / "snapshots"


def snapshot(reason: str) -> str:
    """A consistent, integrity-checked, gzipped copy of the whole database, named pre-<time>-<reason>.db.gz. Raises StoreError when it
    cannot be made (the caller must then NOT go on with the destructive step). Returns the file name."""
    reason = re.sub(r"[^a-z]", "", str(reason).lower())[:12]
    reason = reason if reason in SNAP_KEEP else "manual"
    d = snapshot_dir()
    d.mkdir(parents=True, exist_ok=True)
    need = db_bytes() * 2 + 1_000_000
    if shutil.disk_usage(d).free < need:
        raise StoreError("พื้นที่ดิสก์ไม่พอสำหรับสำเนาสำรองก่อนลบ จึงยังไม่ลบ")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    name, n = f"{SNAP_PREFIX}{stamp}-{reason}.db.gz", 1
    while (d / name).exists():
        n += 1
        name = f"{SNAP_PREFIX}{stamp}-{n}-{reason}.db.gz"
    try:
        with tempfile.TemporaryDirectory(dir=d) as tmp:
            plain = Path(tmp) / "copy.db"
            with _LOCK:   # one lock: nothing is written while the page copy runs, so the copy is of one moment
                src = sqlite3.connect(f"file:{_PATH}?mode=ro", uri=True)
                dst = sqlite3.connect(plain)
                try:
                    src.backup(dst)
                finally:
                    dst.close()
                    src.close()
            chk = sqlite3.connect(f"file:{plain}?mode=ro", uri=True)
            try:
                ok = chk.execute("PRAGMA integrity_check").fetchone()[0]
            finally:
                chk.close()
            if ok != "ok":
                raise StoreError("สำเนาสำรองไม่ผ่านการตรวจ จึงยังไม่ลบ")
            part = d / (name + ".part")
            with open(plain, "rb") as f, gzip.open(part, "wb", compresslevel=6) as g:
                shutil.copyfileobj(f, g)
            os.replace(part, d / name)
    except StoreError:
        raise
    except Exception as e:   # disk full, permission ...: the same answer, never a silent skip
        raise StoreError(f"ทำสำเนาสำรองก่อนลบไม่ได้ ({type(e).__name__}) จึงยังไม่ลบ")
    os.chmod(d / name, 0o600)
    mine = sorted(p.name for p in d.glob("pre-*.db.gz") if (m := _SNAP_RE.match(p.name)) and m.group(2) == reason)
    for old in mine[:-SNAP_KEEP.get(reason, 20)]:
        (d / old).unlink(missing_ok=True)
    return name


def snapshot_list() -> list[dict]:
    d = snapshot_dir()
    out = []
    for p in sorted(d.glob("pre-*.db.gz"), reverse=True) if d.exists() else []:
        m = _SNAP_RE.match(p.name)
        if m:
            out.append({"name": p.name, "reason": m.group(2), "size": p.stat().st_size, "time": p.stat().st_mtime})
    return out


def snapshot_path(name: str) -> Optional[Path]:
    """The file for a name from snapshot_list(), or None. The name is matched against the listing, never joined into a path as typed."""
    for x in snapshot_list():
        if x["name"] == name:
            return snapshot_dir() / x["name"]
    return None


def _open_snapshot(name: str):
    p = snapshot_path(name)
    if p is None:
        raise StoreError("ไม่พบไฟล์สำรองนี้")
    tmp = tempfile.TemporaryDirectory(dir=snapshot_dir())
    plain = Path(tmp.name) / "snap.db"
    with gzip.open(p, "rb") as g, open(plain, "wb") as f:
        shutil.copyfileobj(g, f)
    con = sqlite3.connect(f"file:{plain}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return tmp, con


def snapshot_colleges(name: str) -> list[dict]:
    """The colleges inside a safety copy (id, name, whether it holds a data set), so the administrator can pick one to bring back."""
    tmp, con = _open_snapshot(name)
    try:
        out = []
        for r in con.execute("SELECT id, name, updated, summary FROM colleges ORDER BY updated DESC"):
            sm = json.loads(r["summary"] or "{}")
            if sm.get("groups"):
                out.append({"id": r["id"], "name": r["name"], "updated": r["updated"], "groups": sm.get("groups")})
        return out
    finally:
        con.close()
        tmp.cleanup()


def restore_college(name: str, old_id: int) -> dict:
    """Bring ONE college back from a safety copy as a NEW college named "<name> (กู้คืน)" (never over an existing one, never touching
    the others, accounts or settings). Returns {id, name}."""
    tmp, con = _open_snapshot(name)
    try:
        r = con.execute("SELECT name, summary, logo FROM colleges WHERE id=?", (old_id,)).fetchone()
        st = con.execute("SELECT doc FROM states WHERE college_id=?", (old_id,)).fetchone()
        if r is None or st is None:
            raise StoreError("ไม่พบวิทยาลัยนี้ในไฟล์สำรอง")
        srcs = con.execute("SELECT idx, name, data, edited FROM sources WHERE college_id=? ORDER BY idx", (old_id,)).fetchall()
        with _Tx() as db:
            base = f"{r['name']} (กู้คืน)"
            nm, n = base, 1
            while db.execute("SELECT 1 FROM colleges WHERE norm=?", (norm(nm),)).fetchone():
                n += 1
                nm = f"{base} {n}"
            now = time.time()
            cid = int(db.execute("INSERT INTO colleges (name, norm, created, updated, summary, logo) VALUES (?,?,?,?,?,?)",
                                 (nm, norm(nm), now, now, r["summary"], r["logo"])).lastrowid)
            db.execute("INSERT INTO states (college_id, doc) VALUES (?,?)", (cid, st["doc"]))
            db.executemany("INSERT INTO sources (college_id, idx, name, data, edited) VALUES (?,?,?,?,?)",
                           [(cid, s["idx"], s["name"], bytes(s["data"]), s["edited"]) for s in srcs])
        return {"id": cid, "name": nm}
    finally:
        con.close()
        tmp.cleanup()
