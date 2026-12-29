"""FastAPI app: auth, import, generate (background job), view, export."""
from __future__ import annotations

import contextvars
import hashlib
import io
import json
import re
import os
import threading
import time
import uuid
import zipfile
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from . import admin as adm, archives, assistant, conditions as conditions_mod, editing, filecheck, loader, merge, official, sample, security, views
from . import weeks, college_logos, explain, fontsel, livechat, manage, plans, privacy, report_pdf, report_xlsx, rubric, sections, sections_sample, severity, shortfall as sf, sources, store, users
from .agent import RunResult, run_agent
from .metrics import compute_metrics
from .model import DAY_NAMES, DAY_SHORT, Placement, Problem
from .solvers.common import DEFAULT_WEIGHTS, late_from
from .validator import has_errors, validate
from .verify import verify

BASE = Path(__file__).parent
DATA_DIR = Path(os.environ.get("TT_DATA_DIR", BASE.parent / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
STATE_FILE = DATA_DIR / "state.json"
SOURCE_DIR = DATA_DIR / "sources"

USERS = {
    "admin": {"password": os.environ.get("TT_ADMIN_PASSWORD", "admin1234"), "role": "admin"},
    "teacher": {"password": os.environ.get("TT_TEACHER_PASSWORD", "teacher1234"), "role": "teacher"},
    "student": {"password": os.environ.get("TT_STUDENT_PASSWORD", "student1234"), "role": "student"},
}

security.enforce()  # exits when TT_REQUIRE_SECURE=1 and a default password/secret is still in use
INSECURE = security.insecure_defaults()
app = FastAPI(title="Auto Timetable")
# the session middleware is added after the workspace middleware (below): the later one added is the outer one


# ---------------------------------------------------------------- state
class State:
    def __init__(self):
        self.lock = threading.RLock()
        self.problem: Optional[Problem] = None
        self.pending: Optional[Problem] = None
        self.pending_issues: list = []
        self.pending_source: str = ""
        self.pending_unmapped: list = []
        self.raw: dict = {}
        self.raw_cfg = None
        self.read_issues: list = []
        self.mapping: dict = {}
        self.weights = dict(DEFAULT_WEIGHTS)
        self.runs: dict[str, RunResult] = {}
        self.current: Optional[str] = None
        self.jobs: dict[str, dict] = {}
        self.undo: list = []
        self.chat_undo: list = []   # what the live chat can take back: whole earlier states, newest last (memory only)
        self.week_items: list[dict] = []   # changes for single calendar weeks (see weeks.py), valid for the run in week_run only
        self.week_run: Optional[str] = None
        self.fix_log: dict = {"total": 0, "groups": []}
        self.stats = {"runs": 0, "errors": 0, "seconds": []}  # session counters shown in the test summary
        self.file_report: list = []  # step 2: what each uploaded file is
        self.findings: list = []     # steps 2-3: cross-file problems and feasibility
        self.report_meta: dict = {}   # the printed form's header as the admin typed it (wins over what the settings table of the files said)
        self.conditions: list[dict] = []  # conditions the admin added by chat; each can be undone
        self.drafts: dict = {}       # draft timetables from "see the options when it is incomplete": id -> {problem, conditions, run, option}; never saved, never the main timetable
        self.staged: list = []       # an incomplete competition set, kept so the missing files can be added one by one
        self.sources: list = []      # [(file name, bytes)] as uploaded (zips expanded): what step 2 can show and edit
        self.edited: set = set()     # names of files the admin changed in step 2
        self.college_id: Optional[int] = None   # the college this workspace belongs to (None = a scratch workspace that is never saved)
        self.college_name: str = ""
        self.sources_dirty: bool = False        # the uploaded files changed since they were last written to the database

    def current_run(self) -> Optional[RunResult]:
        return self.runs.get(self.current) if self.current else None


# ---------------------------------------------------------------- workspaces: one per college
# `S` is not one state any more: it forwards to the workspace of the college the current request is about (a context variable set by
# WorkspaceMiddleware, or by a job thread for its own college). All the code that says S.problem, S.conditions ... keeps working unchanged.
_CTX: contextvars.ContextVar = contextvars.ContextVar("tt_workspace", default=None)
WORKSPACES: dict = {}          # college id -> State (loaded from the database on first use)
_LAST: list = [None]           # the workspace most recently created / opened / changed: what a request with no college bound may READ
_SCRATCH = State()             # empty, never saved: what reads see when there is no college at all
JOB_WS: dict = {}              # job id -> the workspace it belongs to (a tab may poll a job after its cookie moved to another college)


def _ws() -> State:
    return _CTX.get() or _LAST[0] or _SCRATCH


class _Proxy:
    def __getattr__(self, name):
        return getattr(_ws(), name)

    def __setattr__(self, name, value):
        setattr(_ws(), name, value)


S = _Proxy()


def _problem_from_dict(doc: dict) -> Problem:
    return Problem.from_dict(doc)


def _doc_of(ws: State) -> dict:
    doc = {"problem": ws.problem.to_dict() if ws.problem else None, "weights": ws.weights, "conditions": ws.conditions,
           "file_report": ws.file_report, "findings": ws.findings, "report_meta": ws.report_meta, "run": None,
           "week_changes": {"run_id": ws.week_run, "items": ws.week_items}}
    r = ws.current_run()
    if r:
        doc["run"] = {"id": r.id, "method": r.method, "seed": r.seed, "params": r.params, "trace": r.trace,
                      "comparison": r.comparison, "unplaced": r.unplaced, "seconds": r.seconds,
                      "placements": [vars(p) for p in r.placements]}
    return doc


def _summary_of(ws: State) -> dict:
    """What the home page shows about a college, kept beside the document so listing never has to parse it."""
    p = ws.problem
    if p is None:
        return {}
    tok = _CTX.set(ws)
    try:
        gate, clean = _gate(), _is_clean()
    finally:
        _CTX.reset(tok)
    return {"groups": len(p.groups), "teachers": len(p.teachers), "courses": len(p.courses), "subjects": p.summary()["subjects"], "rooms": len(p.rooms),
            "periods": sum(c.periods for c in p.courses.values()), "has_schedule": ws.current_run() is not None, "tier": gate["tier"], "clean": bool(clean)}


def save_state(ws: Optional[State] = None):
    ws = ws or _ws()
    if ws.college_id is None:
        return   # a scratch workspace: nothing to keep
    with ws.lock:
        store.save_state(ws.college_id, _doc_of(ws), _summary_of(ws))
        if ws.sources_dirty:
            store.save_sources(ws.college_id, ws.sources, ws.edited)
            ws.sources_dirty = False


def _audit(actor, action: str, cid=None, college: str = "", detail: str = "") -> None:
    """One line in the audit log. A failure to write the log must never break the action that is being logged."""
    try:
        if isinstance(actor, dict):
            actor = actor.get("username", "")
        store.audit_add(actor, action, cid, college, detail)
    except Exception:
        pass


def _snapshot_or_refuse(reason: str) -> None:
    """A safety copy before something is deleted or replaced; if it cannot be made the step does not happen."""
    try:
        store.snapshot(reason)
    except store.StoreError as e:
        raise HTTPException(503, str(e))


def _restore(ws: State, doc: dict) -> None:
    if doc.get("problem"):
        ws.problem = _problem_from_dict(doc["problem"])
    ws.weights = {**DEFAULT_WEIGHTS, **doc.get("weights", {})}
    ws.conditions = list(doc.get("conditions") or [])
    ws.file_report = list(doc.get("file_report") or [])
    ws.findings = list(doc.get("findings") or [])
    ws.report_meta = dict(doc.get("report_meta") or {})
    wk = doc.get("week_changes") or {}
    ws.week_run, ws.week_items = wk.get("run_id"), list(wk.get("items") or [])
    r = doc.get("run")
    if r and ws.problem:
        pls = [Placement(**p) for p in r["placements"]]
        run = RunResult(r["id"], r["method"], r["seed"], r["params"], trace=r["trace"], placements=pls,
                        comparison=r["comparison"], unplaced=r["unplaced"], seconds=r["seconds"], status="done")
        run.verification = verify(ws.problem, pls)
        run.metrics = compute_metrics(ws.problem, pls, ws.weights)
        ws.runs[run.id] = run
        ws.current = run.id


def _load_workspace(cid: Optional[int]) -> Optional[State]:
    """The workspace of college `cid`: from memory, else built from the database. None when there is no such college."""
    if cid is None:
        return None
    if cid in WORKSPACES:
        return WORKSPACES[cid]
    info = store.get(cid)
    if info is None:
        return None
    ws = State()
    ws.college_id, ws.college_name = cid, info["name"]
    try:
        doc = store.load_state(cid)
        if doc:
            _restore(ws, doc)
        ws.sources, ws.edited = store.load_sources(cid)
    except Exception as e:  # a damaged college must never stop the server or the others
        print("college", cid, "load failed:", e)
    WORKSPACES[cid] = ws
    return ws


def _cancel_jobs(ws: State) -> None:
    with ws.lock:
        for j in ws.jobs.values():
            if j["status"] == "running":
                j["superseded"] = True
                j["cancel"].set()
                j["status"] = "cancelled"


def _discard_workspace(ws: State) -> None:
    """Forget a college: stop its jobs, drop it from memory and from the database."""
    _cancel_jobs(ws)
    if ws.college_id is not None:
        WORKSPACES.pop(ws.college_id, None)
        store.delete(ws.college_id)
    if _LAST[0] is ws:
        _LAST[0] = None
        fresh = store.list_colleges()
        if fresh:
            _LAST[0] = _load_workspace(fresh[0]["id"])


def _migrate_legacy() -> None:
    """The first start after upgrading: the old single project (data/state.json and data/sources/) becomes the college "ข้อมูลเดิม"."""
    if not STATE_FILE.exists() or store.list_colleges(with_data_only=False):
        return
    try:
        doc = json.loads(STATE_FILE.read_text())
        if not doc.get("problem"):
            return
        files, edited = sources.load(SOURCE_DIR)
        pr = doc["problem"]
        summary = {"groups": len(pr.get("groups", [])), "teachers": len(pr.get("teachers", [])), "courses": len(pr.get("courses", [])),
                   "rooms": len(pr.get("rooms", [])), "periods": sum(c.get("periods", 0) for c in pr.get("courses", [])),
                   "has_schedule": bool(doc.get("run")), "tier": "ok", "clean": False}
        if store.import_legacy("ข้อมูลเดิม", doc, summary, files, edited) is not None:
            STATE_FILE.rename(STATE_FILE.with_name("state.json.migrated"))   # renamed only after the commit: a crash before it just retries
            if SOURCE_DIR.exists():
                SOURCE_DIR.rename(SOURCE_DIR.with_name("sources.migrated"))
    except Exception as e:
        print("legacy import failed:", e)


store.init(DATA_DIR / "timetable.db")
_migrate_legacy()
store.purge_empty()
_first = store.list_colleges()
if _first:
    _LAST[0] = _load_workspace(_first[0]["id"])


COLLEGE_COOKIE = "tt_college"


def college_cookie(cid: Optional[int]) -> str:
    """The Set-Cookie value remembering which college this browser last worked on (empty id = forget). It only names a college;
    every request is still checked against the login."""
    return f"{COLLEGE_COOKIE}={cid if cid is not None else ''}; Path=/; SameSite=Lax; Max-Age={60 * 60 * 12 if cid is not None else 0}"


class WorkspaceMiddleware:
    """Binds every /api request to one college's workspace: the X-College header of the tab first, the session's college second.
    A request that binds nothing may only READ (it sees the college opened most recently); it can never write into somebody's data.
    An upload with nothing bound creates a new college. A write that names a college that no longer exists is refused."""

    CREATORS = ("/api/import", "/api/sample/", "/api/auto/import", "/api/auto/sample/")   # (the sample loaders are GET but they replace data)
    UNBOUND_OK = ("/api/login", "/api/logout", "/api/loginhint", "/api/me", "/api/signup", "/api/signup/info", "/api/me/password", "/api/privacy", "/api/me/data", "/api/me/delete-request")

    def __init__(self, app):
        self.app = app

    @staticmethod
    def _cookie(raw: str, name: str):
        from http.cookies import SimpleCookie
        try:
            jar = SimpleCookie()
            jar.load(raw)
            return jar[name].value if name in jar else None
        except Exception:
            return None

    @staticmethod
    def _int(v):
        try:
            return int(v)
        except (TypeError, ValueError):
            return None

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        if scope["type"] != "http" or not path.startswith("/api/") or path in self.UNBOUND_OK or path.startswith("/api/admin/"):
            return await self.app(scope, receive, send)
        method = scope["method"]
        headers = {k.decode("latin1").lower(): v.decode("latin1") for k, v in scope.get("headers", [])}
        from urllib.parse import parse_qs, unquote
        query = parse_qs(scope.get("query_string", b"").decode("latin1"))
        explicit = self._int(headers.get("x-college")) if headers.get("x-college") else self._int((query.get("college") or [None])[0])   # a plain link carries it in the address
        cookie = self._int(self._cookie(headers.get("cookie", ""), COLLEGE_COOKIE))   # a cookie of its own, NOT the session: the session cookie is rewritten by every concurrent response, which would undo a switch
        ws = _load_workspace(explicit if explicit is not None else cookie)
        sess_user = (scope.get("session") or {}).get("user") or {}
        limit = users.visible_ids(sess_user) if sess_user else None   # None = every college
        if limit is not None and ws is not None and ws.college_id not in limit:
            if explicit is not None and not path.startswith("/api/colleges"):   # a tab that names a college this account may not open
                return await JSONResponse({"detail": "บัญชีนี้ไม่มีสิทธิ์เปิดวิทยาลัยนี้", "code": "college_forbidden"}, status_code=403)(scope, receive, send)
            ws = None   # a stale cookie: bind nothing, the page then offers the colleges that are allowed
        creator = path.startswith(self.CREATORS)
        new_name = unquote(headers["x-college-new"]).strip() if headers.get("x-college-new") else ""   # the home page says "this is a NEW college called ..."
        if creator and new_name and (scope.get("session") or {}).get("user", {}).get("role") == "admin":
            old = store.find_by_name(new_name)
            if old is not None:   # the page asks first (/api/colleges/check); this only stops a stale page from overwriting by accident
                return await JSONResponse({"detail": f"มีวิทยาลัยชื่อ {old['name']} อยู่แล้ว", "code": "college_exists", "college": old["id"]}, status_code=409)(scope, receive, send)
            try:
                ws = _load_workspace(store.create(new_name))
            except store.StoreError as e:
                return await JSONResponse({"detail": str(e)}, status_code=422)(scope, receive, send)
            created_named = True
        else:
            created_named = False
        colleges_api = path.startswith("/api/colleges")
        mutating = (method in ("POST", "PUT", "DELETE", "PATCH") or creator) and not colleges_api
        if explicit is not None and ws is None and not colleges_api and not created_named:   # the tab names a college that is gone: never fall back to another one
            return await JSONResponse({"detail": "วิทยาลัยที่เปิดอยู่ไม่พบหรือถูกลบแล้ว", "code": "college_gone"}, status_code=409)(scope, receive, send)
        created = created_named
        user_ = (scope.get("session") or {}).get("user") or {}
        can_write = user_.get("role") == "admin"   # anybody else is refused by the route itself (401 / 403): no college is made or demanded for them
        if created_named:
            pass
        elif ws is None and not colleges_api and can_write:
            if creator:
                ws = _load_workspace(store.create_unnamed())
                created = True
            elif mutating:
                msg = ("วิทยาลัยที่เปิดอยู่ไม่พบหรือถูกลบแล้ว โปรดรีเฟรชหน้า" if explicit is not None else "ยังไม่ได้เลือกวิทยาลัย โปรดเลือกหรือเพิ่มข้อมูลวิทยาลัยที่หน้าแรกก่อน")
                return await JSONResponse({"detail": msg}, status_code=409)(scope, receive, send)
        if ws is None and not created:
            ws = _LAST[0]   # reads (and requests that will be refused anyway): the college opened most recently
            if limit is not None and ws is not None and ws.college_id not in limit:
                ws = None
        if ws is None and limit is not None:
            ws = _SCRATCH   # a limited account with nothing bound sees an empty workspace, never the college somebody else opened last
        if created:
            _LAST[0] = ws
        if creator and can_write and not created and ws is not None and ws.college_id is not None and ws.problem is not None:
            try:   # an upload over a college that already has a data set: keep the old one first (no copy, no replace)
                store.snapshot("replace")
            except store.StoreError as e:
                return await JSONResponse({"detail": str(e)}, status_code=503)(scope, receive, send)
        token = _CTX.set(ws)
        status = {"code": 200}

        async def send2(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
                keep = ws is not None and ws.college_id is not None and not (created and message["status"] >= 400 and ws.problem is None and not ws.staged)
                if keep:
                    message = {**message, "headers": list(message.get("headers", [])) + [(b"x-college", str(ws.college_id).encode())]}
                    if created:
                        message = {**message, "headers": message["headers"] + [(b"set-cookie", college_cookie(ws.college_id).encode())]}
            await send(message)

        try:
            await self.app(scope, receive, send2)
        finally:
            _CTX.reset(token)
            if created and status["code"] >= 400 and ws.problem is None and not ws.staged:
                _discard_workspace(ws)   # an upload that failed before any data existed leaves no empty college behind
            elif mutating and ws is not None and ws is not _SCRATCH:
                _LAST[0] = ws


class GuardMiddleware:
    """Two refusals that need no route: the maintenance mode (everybody but the administrator) and an upload that is too big (judged by its
    Content-Length before the body is read into memory)."""
    OPEN = ("/api/login", "/api/logout", "/api/loginhint", "/api/me")

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        if scope["type"] == "http" and path.startswith("/api/"):
            role = ((scope.get("session") or {}).get("user") or {}).get("role")
            if adm.get("maintenance") and role != "admin" and path not in self.OPEN and not path.startswith("/api/admin/"):
                return await JSONResponse({"detail": adm.get("maintenance_message") or "ระบบปิดปรับปรุงชั่วคราว", "code": "maintenance"}, status_code=503)(scope, receive, send)
            if scope["method"] == "POST" and path in ("/api/import", "/api/auto/import"):
                headers = {k.decode("latin1").lower(): v.decode("latin1") for k, v in scope.get("headers", [])}
                limit = adm.get("upload_max_mb") * 1048576
                try:
                    size = int(headers.get("content-length", "0"))
                except ValueError:
                    size = 0
                if size > limit + 65536:     # a little room for the form's own framing
                    return await JSONResponse({"detail": f"ไฟล์ที่ส่งมาใหญ่เกิน {adm.get('upload_max_mb')} MB (ตั้งไว้ที่หน้าผู้ดูแลระบบ > ตั้งค่าระบบ) ลดจำนวนไฟล์หรือแบ่งส่งทีละชุด",
                                               "code": "upload_too_big"}, status_code=413)(scope, receive, send)
        await self.app(scope, receive, send)


class AuditMiddleware:
    """Writes who did what: every write request that succeeded (POST / PUT / DELETE / PATCH under /api), with the account and the college
    the answer names. Routes that log themselves in more detail are listed in OWN and skipped here."""
    OWN = ("/api/login", "/api/logout", "/api/me/password", "/api/assistant/chat", "/api/assistant/propose", "/api/jobs/")
    SELF = re.compile(r"^/api/(colleges/\d+(/open)?$|admin/snapshots)")

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        if scope["type"] != "http" or scope["method"] not in ("POST", "PUT", "DELETE", "PATCH") or not path.startswith("/api/") \
                or path.startswith(self.OWN) or self.SELF.match(path):
            return await self.app(scope, receive, send)
        seen = {"code": 0, "college": None}

        async def send2(message):
            if message["type"] == "http.response.start":
                seen["code"] = message["status"]
                for k, v in message.get("headers", []):
                    if k == b"x-college":
                        seen["college"] = v.decode("latin1")
            await send(message)

        await self.app(scope, receive, send2)
        if 0 < seen["code"] < 400:
            user_ = (scope.get("session") or {}).get("user") or {}
            cid = int(seen["college"]) if (seen["college"] or "").isdigit() else None
            info = store.get(cid) if cid is not None else None
            label = re.sub(r"/\d+(?=/|$)", "/{id}", path)
            _audit(user_.get("username", ""), f"{scope['method']} {label}", cid, (info or {}).get("name", ""))


app.add_middleware(WorkspaceMiddleware)
app.add_middleware(GuardMiddleware)
app.add_middleware(AuditMiddleware)
app.add_middleware(SessionMiddleware, secret_key=os.environ.get("TT_SECRET", "dev-secret-change-me"),
                   max_age=60 * 60 * 12, same_site="lax")


# ---------------------------------------------------------------- auth
async def _json(request: Request) -> dict:
    """The JSON object a request carries. No body at all is an empty object (the route then uses its defaults); a body that is not a
    JSON object is a clear 400, never an unexplained 500."""
    raw = await request.body()
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        raise HTTPException(400, "ข้อมูลที่ส่งมาไม่ใช่ JSON")
    if not isinstance(data, dict):
        raise HTTPException(400, "ข้อมูลที่ส่งมาต้องเป็น JSON แบบออบเจ็กต์")
    return data


def user(request: Request) -> dict:
    u = request.session.get("user")
    if not u:
        raise HTTPException(401, "กรุณาเข้าสู่ระบบ")
    if adm.session_expired(u.get("at")):
        request.session.clear()
        raise HTTPException(401, "หมดเวลาเข้าสู่ระบบ กรุณาเข้าสู่ระบบใหม่")
    if u.get("uid") is not None:   # an account made on the administrator's page: it must still exist, be open, and have the role it had
        row = users.fresh(u["uid"])
        if row is None or not row["active"]:
            request.session.clear()
            raise HTTPException(401, "บัญชีนี้ถูกปิดหรือถูกลบแล้ว")
        if row["role"] != u.get("role") or row["username"] != u.get("username"):
            u = {**u, "role": row["role"], "username": row["username"]}
            request.session["user"] = u
        if row.get("must_change") and request.url.path not in ("/api/me", "/api/me/password", "/api/logout"):   # the administrator saw this password: choose another first
            raise HTTPException(403, "กรุณาตั้งรหัสผ่านใหม่ก่อนใช้งานต่อ", headers={"X-Error-Code": "must_change_password"})
    elif u.get("role") != "admin" and adm.get("builtin_off"):
        request.session.clear()
        raise HTTPException(401, "บัญชีเริ่มต้นนี้ถูกปิดแล้ว กรุณาใช้บัญชีที่ผู้ดูแลสร้างให้")
    return u


def admin(u: dict = Depends(user)) -> dict:
    if u["role"] != "admin":
        raise HTTPException(403, "เฉพาะผู้ดูแลระบบ")
    return u


@app.post("/api/login")
async def login(request: Request):
    body = await _json(request)
    name = str(body.get("username", "")).strip()
    key = f"{(request.client.host if request.client else '-')}|{name.lower()}"
    wait = adm.login_locked(key)
    if wait:
        raise HTTPException(429, f"ใส่รหัสผิดหลายครั้ง ถูกล็อกชั่วคราว ลองใหม่อีก {max(1, round(wait / 60))} นาที")
    acc = users.authenticate(name, str(body.get("password", "")), USERS, bool(adm.get("builtin_off")))
    if not acc:
        adm.login_failed(key)
        _audit(name[:40], "login_failed", detail=(request.client.host if request.client else "-"))
        raise HTTPException(401, "ชื่อผู้ใช้หรือรหัสผ่านไม่ถูกต้อง")
    if acc.get("status") == "pending":
        raise HTTPException(403, "บัญชีนี้รอผู้ดูแลระบบอนุมัติ ยังเข้าระบบไม่ได้ กรุณารอหรือติดต่อผู้ดูแล")
    if acc.get("status") == "rejected":
        raise HTTPException(403, "คำขอสมัครของบัญชีนี้ไม่ได้รับการอนุมัติ กรุณาติดต่อผู้ดูแลระบบ")
    if not acc["active"]:
        raise HTTPException(403, "บัญชีนี้ถูกปิดการใช้งาน ติดต่อผู้ดูแลระบบ")
    if adm.get("maintenance") and acc["role"] != "admin":
        raise HTTPException(503, adm.get("maintenance_message") or "ระบบปิดปรับปรุงชั่วคราว")
    adm.login_ok(key)
    _audit(acc["username"], "login", detail=(request.client.host if request.client else "-"))
    if acc["uid"] is not None:
        store.user_login_mark(acc["uid"], request.client.host if request.client else "")
    request.session["user"] = {"username": acc["username"], "role": acc["role"], "at": time.time(), "uid": acc["uid"], "display": acc["display"]}
    return {k: v for k, v in request.session["user"].items() if k not in ("at", "uid")}


@app.post("/api/logout")
async def logout(request: Request, response: Response):
    request.session.clear()
    response.headers.append("set-cookie", college_cookie(None))
    return {"ok": True}


@app.get("/api/me")
async def me(u: dict = Depends(user)):
    must = bool(u.get("uid") is not None and (users.fresh(u["uid"]) or {}).get("must_change"))
    return {**{k: v for k, v in u.items() if k not in ("at", "uid")}, "can_change_password": u.get("uid") is not None, "must_change": must,
            "pending_signups": store.user_pending_count() if u.get("role") == "admin" else 0,
            "insecure": INSECURE if u.get("role") == "admin" else [],
            "maintenance": (adm.get("maintenance_message") or "ระบบปิดปรับปรุงชั่วคราว") if adm.get("maintenance") and u.get("role") != "admin" else ""}


# ---------------------------------------------------------------- import
def _pending_payload():
    p = S.pending
    issues = [i.to_dict() for i in S.pending_issues]
    errors = sum(1 for i in S.pending_issues if i.level == "error")
    preview = {}
    if p:
        d = p.to_dict()
        for k in ("teachers", "rooms", "groups", "courses", "students"):
            preview[k] = d[k][:5]
    return {"source": S.pending_source, "summary": p.summary() if p else None, "issues": issues,
            "errors": errors, "warnings": len(issues) - errors, "preview": preview,
            "unmapped": S.pending_unmapped, "can_commit": bool(p) and errors == 0}


def _set_pending(prob: Problem, issues: list, source: str, unmapped=None, raw=None, cfg=None, read_issues=None):
    issues = list(issues) + validate(prob)
    # keep order: errors first
    issues.sort(key=lambda i: (i.level != "error", i.file, i.row))
    with S.lock:
        S.pending, S.pending_issues, S.pending_source = prob, issues, source
        S.pending_unmapped = unmapped or []
        S.raw, S.raw_cfg, S.read_issues, S.mapping = raw or {}, cfg, read_issues or [], {}
    return _pending_payload()


def _check_upload_size(data: list) -> None:
    """The same limit the guard applies to Content-Length, for an upload that did not state its size."""
    limit = adm.get("upload_max_mb")
    if sum(len(d) for _n, d in data) > limit * 1048576:
        raise HTTPException(413, f"ไฟล์ที่ส่งมาใหญ่เกิน {limit} MB (ตั้งไว้ที่หน้าผู้ดูแลระบบ > ตั้งค่าระบบ) ลดจำนวนไฟล์หรือแบ่งส่งทีละชุด")


@app.post("/api/import")
async def import_files(files: list[UploadFile] = File(...), _: dict = Depends(admin)):
    data = [(f.filename or "file", await f.read()) for f in files]
    _check_upload_size(data)
    if not data:
        raise HTTPException(400, "ไม่พบไฟล์")
    raw, cfg, read_issues = loader.read_files(data)
    prob, issues, unmapped = loader.build_problem(raw, cfg)
    return _set_pending(prob, read_issues + issues, ", ".join(n for n, _ in data), unmapped, raw, cfg, read_issues)


@app.get("/api/sample/{size}")
async def load_sample(size: str, errors: bool = False, _: dict = Depends(admin)):
    if size not in sample.SIZES:
        raise HTTPException(404, "ไม่มีชุดตัวอย่างนี้")
    files = sample.sample_files(size, with_errors=errors)
    prob, issues = loader.load_files(files)
    return _set_pending(prob, issues, f"ตัวอย่าง {size}" + (" (มี error)" if errors else ""))


@app.post("/api/import/mapping")
async def remap(request: Request, _: dict = Depends(admin)):
    """User picks which column is which; rebuild from the already-uploaded raw tables."""
    body = await _json(request)
    if not S.raw:
        raise HTTPException(400, "ไม่มีไฟล์ที่อัปโหลดค้างอยู่")
    m = body.get("mapping") or {}
    merged = {t: {**S.mapping.get(t, {}), **(m.get(t) or {})} for t in set(S.mapping) | set(m)}
    prob, issues, unmapped = loader.build_problem(S.raw, S.raw_cfg, merged)
    payload = _set_pending(prob, list(S.read_issues) + issues, S.pending_source, unmapped, S.raw, S.raw_cfg, S.read_issues)
    S.mapping = merged
    return payload


@app.get("/api/import/pending")
async def pending(_: dict = Depends(admin)):
    return _pending_payload()


@app.post("/api/import/commit")
async def commit(_: dict = Depends(admin)):
    with S.lock:
        if S.pending is None:
            raise HTTPException(400, "ยังไม่มีข้อมูลที่รอบันทึก")
        if has_errors(S.pending_issues):
            raise HTTPException(400, "ยังมี error ต้องแก้ก่อนบันทึก")
        _supersede_running_jobs()
        S.problem, S.pending = S.pending, None
        S.runs.clear()
        S.current = None
        S.undo.clear()
        S.conditions, S.file_report, S.findings = [], [], []
        S.sources, S.edited = [], set()
        S.staged = []
    S.sources_dirty = True
    save_state()
    return {"ok": True, "summary": S.problem.summary()}


@app.get("/api/template/{fmt}")
async def template(fmt: str, _: dict = Depends(user)):
    if fmt == "xlsx":
        return Response(loader.template_xlsx(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": 'attachment; filename="template.xlsx"'})
    if fmt == "sections":  # one workbook, a sheet per table, filled with invented sample data
        return Response(sections_sample.workbook("small"), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": 'attachment; filename="sections_template.xlsx"'})
    if fmt == "official":  # the 7 CSV files of the organisers' format, filled with invented sample data
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for name, data in official.sample_files():
                z.writestr(name, data)
        return Response(buf.getvalue(), media_type="application/zip",
                        headers={"Content-Disposition": 'attachment; filename="official_format_sample.zip"'})
    if fmt == "json":
        return Response(loader.template_json(), media_type="application/json",
                        headers={"Content-Disposition": 'attachment; filename="template.json"'})
    if fmt == "csv":
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for t in loader.TABLES:
                z.writestr(f"{t}.csv", loader.template_csv(t))
        return Response(buf.getvalue(), media_type="application/zip",
                        headers={"Content-Disposition": 'attachment; filename="template_csv.zip"'})
    raise HTTPException(404)


def _account(u: dict) -> dict:
    """The stored row of an account made on the administrator's page ({} for the built-in ones)."""
    return (users.fresh(u["uid"]) or {}) if u.get("uid") is not None else {}


@app.get("/api/problem")
async def problem(_: dict = Depends(user)):
    if not S.problem:
        return {"loaded": False}
    d = S.problem.to_dict()
    if _["role"] != "admin":
        d = privacy.scrub_problem(d, privacy.own_student(S.problem, _account(_)))
    return {"loaded": True, "summary": S.problem.summary(), "data": d, "official": S.problem.source_format == "official"}


# ---------------------------------------------------------------- rules
HARD_RULES = [
    ("H1", "ครูคนเดียวไม่สอนซ้อนคาบ"),
    ("H2", "ห้องเดียวไม่ถูกใช้ซ้อนคาบ"),
    ("H3", "กลุ่มเรียนไม่เรียนซ้อนคาบ"),
    ("H4", "ความจุห้อง ≥ จำนวนนักเรียนในกลุ่ม"),
    ("H5", "ประเภทห้องต้องตรงกับวิชา (เช่น วิชาปฏิบัติ = แล็บ) เมื่อข้อมูลระบุ"),
    ("H6", "ไม่จัดคาบที่ครู ห้อง หรือกลุ่มเรียนไม่ว่าง"),
    ("H7", "ครูสอนไม่เกินเพดานคาบต่อวันและต่อสัปดาห์"),
    ("H8", "คาบติดกันต้องไม่ข้ามช่วงพัก (พักเที่ยงไม่มีคาบเรียน)"),
    ("H9", "จำนวนคาบของแต่ละวิชาที่กลุ่มลงทะเบียนต้องครบ (ชุด 7 ไฟล์: ทฤษฎี + ปฏิบัติ)"),
    ("H10", "กลุ่มเรียนไม่เกินเพดานคาบต่อวัน (ชุด 7 ไฟล์: 10 คาบ ถ้าไม่ได้ตั้งค่าอื่น)"),
    ("H11", "ครูสอนเฉพาะวิชาที่มีสิทธิ์สอน (ชุด 7 ไฟล์: ตาม teach.csv)"),
]
SOFT_RULES = [
    ("group_gaps", "S1", "ลดคาบว่างระหว่างวันของกลุ่มเรียน"),
    ("teacher_gaps", "S2", "ลดคาบว่างระหว่างวันของครู"),
    ("spread", "S3", "กระจายวิชาเดียวกันไม่ให้ลงวันเดียวกัน"),
    ("late", "S4", "หลีกเลี่ยงคาบดึก (หลัง 16:00)"),
]


@app.get("/api/rules")
async def rules(_: dict = Depends(user)):
    return {"hard": [{"id": i, "text": t} for i, t in HARD_RULES],
            "soft": [{"key": k, "id": i, "text": t, "weight": S.weights.get(k, 0)} for k, i, t in SOFT_RULES]}


@app.put("/api/rules")
async def set_rules(request: Request, _: dict = Depends(admin)):
    _refuse_if_stopped("แก้น้ำหนักกติกา")
    body = await _json(request)
    for k, _i, _t in SOFT_RULES:
        if k in body:
            try:
                S.weights[k] = max(0, min(100, int(body[k])))
            except (TypeError, ValueError):
                raise HTTPException(400, f"น้ำหนัก {k} ต้องเป็นจำนวนเต็ม 0-100")
    save_state()
    return {"ok": True, "weights": S.weights}


# ---------------------------------------------------------------- generate
QUALITY = {"fast": 0.5, "normal": 1.0, "best": 3.0}  # multiplier on the automatic time budget


def auto_time_limit(prob: Problem, quality: str = "normal") -> float:
    """Time budget chosen from problem size so the user never has to think about it.
    More time = a more even, more compact timetable (the polishing phase uses all of it)."""
    n = len(prob.units())
    base = max(10, min(240, 10 + n / 8))
    if any(c.joint for c in prob.courses.values()):
        base = max(base, 45.0)   # common subjects held jointly by paired groups: room, time and teacher must agree for two groups at once; a small timetable can still be hard
    return float(min(600, max(10, base * QUALITY.get(quality, 1.0))))


@app.post("/api/generate")
async def generate(request: Request, _: dict = Depends(admin)):
    body = await _json(request)
    if not S.problem:
        raise HTTPException(400, "ยังไม่ได้นำเข้าข้อมูล")
    method = body.get("method", "cpsat")
    if method not in ("greedy", "ga", "cpsat", "compare"):
        raise HTTPException(400, "วิธีไม่ถูกต้อง")
    _refuse_if_stopped("จัดตาราง")   # fatal: no timetable, and no "go on anyway"
    with S.lock:   # data imported before the default existed gets it now (unless the administrator removed it)
        n_before = len(S.conditions)
        conditions_mod.default_conditions(S.problem, S.conditions)
        added_default = len(S.conditions) > n_before
    if added_default:
        save_state()
    blocking = _blocking()
    if S.current_run() is None and blocking and not body.get("ack"):   # first timetable only: a deliberate "go on anyway"
        raise HTTPException(409, f"พบปัญหา {len(blocking)} ข้อที่ทำให้จัดไม่ครบ เช่น: {blocking[0]['message']} "
                                 "กดยืนยันเพื่อจัดต่อโดยข้ามรายการที่ผิด หรือแก้ไฟล์แล้วอัปโหลดใหม่")
    try:
        seed = int(body.get("seed", 42))
        quality = body.get("quality", "normal")
        tl = adm.clamp_limit(float(body["time_limit"]) if body.get("time_limit") not in (None, "", 0) else None, auto_time_limit(S.problem, quality))
    except (TypeError, ValueError):
        raise HTTPException(400, "seed/เวลาต้องเป็นตัวเลข")
    prev = S.current_run()
    keep = list(prev.placements) if (body.get("stable") and prev and method == "cpsat") else None
    return {"job_id": _start_job(method, seed, tl, bool(body.get("deterministic", False)),
                                 quick=(quality == "fast"), keep=keep)}


def _diff_runs(prev, new) -> Optional[dict]:
    """How much of the old timetable the new one kept (None when there was no earlier timetable)."""
    if prev is None:
        return None
    key = lambda p: (p.course_id, p.index, p.day, p.start, p.room_id)
    old = {key(p) for p in prev.placements}
    now = [key(p) for p in new.placements]
    return {"moved": sum(1 for k in now if k not in old), "total": len(now)}


def _gate() -> dict:
    """The one decision on how serious the problems in the files are (weights: severity.py). Computed from what was saved with
    the data, so it survives a restart and is the same for every endpoint that must refuse."""
    if S.problem is None:
        return {"tier": "ok", "stop": False, "needs_ack": False, "score": 0, "total": 0, "fatal": 0, "serious": 0, "minor": 0, "why": "",
                "can_remove_conditions": True, "items": []}
    return severity.assess(S.findings, S.file_report, S.problem)


def _blocking() -> list:
    """Serious problems (they make the first timetable incomplete) that need a deliberate go-ahead; minor ones pass."""
    g = _gate()
    return [i for i in g["items"] if i["tier"] in ("serious", "fatal") and i.get("level") != "info"]


def _is_clean() -> bool:
    """A clean pass: nothing was repaired or substituted, no file is broken, nothing in the cross-file checks needs a look.
    What was read / not specified / defaulted (info) does not count: that is how the format works, not a problem."""
    if S.problem is None:
        return False
    g = _gate()
    return bool(S.fix_log.get("total", 0) == 0 and not S.problem.skipped and g["tier"] == "ok"
                and all(e.get("status") == "ok" and all(filecheck.BENIGN in n for n in e.get("notes") or []) for e in S.file_report)
                and not any(f.get("level") in ("error", "warn") for f in S.findings))


def _refuse_if_stopped(what: str, removing: bool = False) -> None:
    """A fatal problem in the files stops generating, adding / removing conditions and moving blocks (423). Fixing the files stays open."""
    g = _gate()
    if g["stop"] and not (removing and g["can_remove_conditions"]):
        raise HTTPException(423, severity.stop_message(g, what))


def _refresh_findings() -> None:
    """The step-3 feasibility findings describe the data as it is now, so they are recomputed whenever a condition is
    added or removed. Cross-file findings (step 2) come from the uploaded files and stay as they were."""
    fresh = filecheck.feasibility(S.problem)
    with S.lock:
        S.findings = [f for f in S.findings if f.get("stage") != 3] + fresh


def _supersede_running_jobs() -> None:
    """Whatever is still solving belongs to data that is about to be replaced: stop it and ignore its result."""
    with S.lock:
        for j in S.jobs.values():
            if j["status"] == "running":
                j["superseded"] = True
                j["cancel"].set()
                j["status"] = "cancelled"


def _job_running() -> bool:
    return any(j["status"] == "running" for j in S.jobs.values())


def _start_job(method: str, seed: int, tl: float, det: bool, replace: bool = False, quick: bool = False,
               keep: Optional[list] = None, draft: Optional[dict] = None) -> str:
    running = [j for j in S.jobs.values() if j["status"] == "running"]
    if running and not replace:
        raise HTTPException(409, "มีงานจัดตารางกำลังทำงานอยู่")
    for j in running:  # a newer upload supersedes the old job: stop it and ignore its result
        j["superseded"] = True
        j["cancel"].set()
        j["status"] = "cancelled"
    job_id = uuid.uuid4().hex[:8]
    job = {"id": job_id, "status": "running", "trace": [], "cancel": threading.Event(), "started": time.time(),
           "run_id": None, "error": None, "limit": tl, "method": method}
    S.jobs[job_id] = job
    ws = _ws()
    JOB_WS[job_id] = ws
    prob, weights = (draft["problem"] if draft else S.problem), dict(S.weights)
    if draft:
        job["draft_id"] = draft["id"]

    def work():
        _CTX.set(ws)   # this thread works for ITS college, whatever the page shows now
        try:
            def log(kind, text):
                job["trace"].append({"step": kind, "text": text, "t": round(time.time() - job["started"], 1)})

            def live(stage, board):   # the solver's real answer of the moment, for the live board on the page
                prev = job.get("live")
                job["live"] = {"seq": (prev["seq"] + 1) if prev else 1, "stage": stage, "board": board,
                               "t": round(time.time() - job["started"], 1), "rounds": ((prev or {}).get("rounds", 0) + 1) if stage in ("place", "polish") else (prev or {}).get("rounds", 0)}
            job["problem"] = prob
            run = run_agent(prob, method, seed, tl, det, weights, job["cancel"], log, quick=quick, keep=keep, live=live)
            if draft:   # a draft never touches the main timetable: the result waits beside it until the administrator uses it
                with S.lock:
                    if job.get("superseded") or draft["base"] is not S.problem or S.drafts.get(draft["id"]) is not draft:
                        job["status"] = "cancelled"
                        return
                    draft["run"] = run
                    job["run_id"] = run.id
                    job["status"] = "cancelled" if job["cancel"].is_set() and not run.placements else "done"
                return
            with S.lock:
                if job.get("superseded") or prob is not S.problem:
                    return
                if job["cancel"].is_set() and not run.placements:
                    job["status"] = "cancelled"
                else:
                    job["changes"] = _diff_runs(S.current_run(), run)
                    S.runs[run.id] = run
                    S.current = run.id
                    S.undo.clear()
                    while len(S.runs) > 10:
                        S.runs.pop(next(iter(S.runs)))
                    job["run_id"] = run.id
                    job["status"] = "cancelled" if job["cancel"].is_set() else "done"
                    if job["status"] == "done":
                        S.stats["runs"] += 1
                        S.stats["seconds"] = (S.stats["seconds"] + [run.seconds])[-20:]
            if job["run_id"]:
                save_state()
        except Exception as e:  # surface instead of dying silently
            job["status"], job["error"] = "error", f"{type(e).__name__}: {e}"
            with S.lock:
                S.stats["errors"] += 1

    def log_end():
        """One line in the system's log of timetable jobs, whatever the way it ended."""
        try:
            run = S.runs.get(job.get("run_id")) if job.get("run_id") else None
            status = "cancelled" if job.get("superseded") else job["status"]
            demand = sum(c.periods for c in prob.courses.values()) if prob else None
            store.job_log_add({"job": job_id, "college_id": ws.college_id, "college": ws.college_name, "method": method, "time_limit": tl,
                               "started": job["started"], "seconds": round(time.time() - job["started"], 1), "status": status,
                               "placed": sum(p.length for p in run.placements) if run else None, "demand": demand, "error": job.get("error") or ""})
        except Exception as e:     # a failed log line must never break a run
            print("job log failed:", e)

    def work_logged():
        try:
            work()
        finally:
            log_end()

    threading.Thread(target=work_logged, daemon=True).start()
    return job_id


# ---------------------------------------------------------------- one-step flow (drop a file -> timetable)
def _fix_groups(issues: list) -> dict:
    """The repairs and substitutions (counted: 0 = a clean pass) and, apart, what was read / not specified / defaulted (info, never counted)."""
    groups: dict = {}
    info = [{"kind": i.kind, "file": i.file, "message": i.message} for i in issues if i.level == "info"]
    for i in issues:
        if i.level not in ("fix", "warn"):
            continue
        g = groups.setdefault(i.kind or i.level, {"kind": i.kind or i.level, "count": 0, "examples": []})
        g["count"] += 1
        if len(g["examples"]) < 3:
            g["examples"].append(i.message)
    return {"total": sum(g["count"] for g in groups.values()), "groups": list(groups.values()), "info": info}


def _job_choice(method: str, quality: str) -> tuple[str, str]:
    if method not in ("greedy", "ga", "cpsat", "compare"):
        raise HTTPException(400, "วิธีไม่ถูกต้อง")
    return method, (quality if quality in QUALITY else "normal")


def _adopt(prob: Problem, issues: list, source: str, method: str = "cpsat", quality: str = "normal", start: bool = True,
           files: Optional[list] = None, findings: Optional[list] = None, ack: bool = False,
           raw: Optional[list] = None, edited: Optional[set] = None) -> dict:
    _supersede_running_jobs()   # also when no new job starts (start=False): an old result must never land on the new data
    with S.lock:
        S.problem = prob
        S.weights = {**DEFAULT_WEIGHTS, **prob.weights_hint}  # weights stated in the file win over defaults
        S.fix_log = _fix_groups(issues)
        S.fix_log["source"] = source
        S.runs.clear()
        S.current = None
        S.undo.clear()
        S.chat_undo.clear()
        S.conditions = []
        conditions_mod.default_conditions(prob, S.conditions)   # the organisers' rule: common subjects are studied by pairs of groups, from the start
        S.file_report = files or []
        S.findings = findings or []
        S.sources, S.edited = list(raw or []), set(edited or ())
        for e in S.file_report:   # a file the admin changed says so in the report
            if e.get("idx") is not None and e["file"].split(" › ")[0] in S.edited:
                e["edited"] = True
        S.pending = None
    S.sources_dirty = True   # written to the database with the state
    save_state()
    # start=False: the data is loaded and the admin may add conditions first; the timetable is generated on request
    gate = _gate()
    clean = _is_clean()
    needs_ack = bool(start and not ack and not gate["stop"] and _blocking())   # the same rules as /api/generate, for an import that starts straight away
    job_id = _start_job(method, 42, adm.clamp_limit(None, auto_time_limit(prob, quality)), False, replace=True, quick=(quality == "fast")) if (start and not needs_ack and not gate["stop"]) else None
    return {"job_id": job_id, "needs_ack": needs_ack, "stopped": bool(gate["stop"]), "gate": gate, "clean": clean, "summary": prob.summary(), "fixes": S.fix_log, "files": S.file_report,
            "findings": S.findings, "merge": filecheck.merge_summary(prob, S.file_report)}


def _ingest(data: list, zip_notes: list) -> tuple:
    """Files -> (problem, issues, file report, cross-file findings). Raises 422 with a Thai message and changes nothing."""
    gone = official.describe_missing(data)
    if gone:
        raise HTTPException(422, gone + " (ระบบจะไม่กำหนดข้อมูลแทน)")
    prob, issues = loader.auto_load(data)
    if not prob.courses:
        raise HTTPException(422, "ไม่สามารถอ่านรายวิชาจากไฟล์นี้ได้ (ไม่พบตารางที่มีรหัสวิชา/ครู/กลุ่ม/จำนวนคาบ) ลองส่งไฟล์ที่มีรายวิชา")
    if prob.source_format == "sections":
        report, found = sections.file_report(data, prob), prob.extra_findings + filecheck.feasibility(prob)
        return prob, issues, report, found
    report = filecheck.check_files(data) + [{"file": zn, "kind": "ไฟล์ zip", "rows": 0, "status": "warn", "notes": [msg], "size": 0, "idx": None, "sheet": ""} for zn, msg in zip_notes]
    return prob, issues, report, filecheck.crosscheck(data, prob)


def _merge_staged(staged: list, new: list) -> list:
    """The earlier incomplete upload plus the new files; a new file replaces an old one of the same name or the same kind."""
    def key(f):
        return (official.kind_of(f[0], f[1]) or "", f[0].lower())
    out = list(staged)
    for f in new:
        k = key(f)
        out = [o for o in out if o[0].lower() != f[0].lower() and not (k[0] and key(o)[0] == k[0])]
        out.append(f)
    return out


def _overlaps(staged: list, new: list) -> bool:
    names = {f[0].lower() for f in staged}
    kinds = {official.kind_of(f[0], f[1]) for f in staged} - {None}
    return any(f[0].lower() in names or official.kind_of(f[0], f[1]) in kinds for f in new)


def _ingest_staged(data: list, zip_notes: list) -> tuple:
    """Like _ingest, but an incomplete competition set is remembered so the missing files can be added one by one.
    The new files alone are tried first (a complete set never mixes with old leftovers)."""
    try:
        res = _ingest(data, zip_notes)
        S.staged = []
        return res, data
    except HTTPException as first:
        # Only an addition completes the earlier set. If the new files repeat a name or kind that is already staged, the
        # user is sending a whole new set, and leftovers from the old attempt must not fill its gaps.
        merged = _merge_staged(S.staged, data) if S.staged and not _overlaps(S.staged, data) else None
        if merged is not None:
            try:
                res = _ingest(merged, zip_notes)
                S.staged = []
                return res, merged
            except HTTPException as second:
                if official.missing_files(merged):
                    S.staged = merged[:60]
                    raise HTTPException(422, f"{second.detail} · ระบบจำไฟล์ที่ส่งมาแล้ว {len(merged)} ไฟล์ไว้ สามารถแนบเฉพาะไฟล์ที่ขาดเพิ่มเติมได้")
                raise second
        if official.missing_files(data):
            S.staged = data[:60]
            raise HTTPException(422, f"{first.detail} · ระบบจำไฟล์ที่ส่งมาแล้ว {len(data)} ไฟล์ไว้ สามารถแนบเฉพาะไฟล์ที่ขาดเพิ่มเติมได้")
        raise


@app.post("/api/auto/import")
async def auto_import(files: list[UploadFile] = File(...), method: str = Form("cpsat"), quality: str = Form("normal"),
                      start: bool = Form(True), ack: bool = Form(False), append: bool = Form(False), on_conflict: str = Form(""),
                      _: dict = Depends(admin)):
    """Any file(s) in -> repaired -> timetable job started. Never asks the user to fix anything.
    append=true adds the files to the college's existing data instead of replacing it (see merge.py)."""
    data = [(f.filename or "file", await f.read()) for f in files]
    _check_upload_size(data)
    if not data:
        raise HTTPException(400, "ไม่พบไฟล์")
    try:
        data, zip_notes = archives.expand(data)  # a .zip is treated as the files inside it
    except archives.ArchiveError as e:
        raise HTTPException(422, str(e))
    if append:
        return _append(data, zip_notes, on_conflict, ack)
    (prob, issues, report, found), data = _ingest_staged(data, zip_notes)   # data = the files actually used (may include an earlier incomplete set)
    method, quality = _job_choice(method, quality)
    return _adopt(prob, issues, ", ".join(n for n, _ in data), method, quality, start, report, found, ack, raw=data)


def _append(data: list, zip_notes: list, on_conflict: str, ack: bool) -> dict:
    """Add `data` to the open college's own files. Any problem (not mergeable, unreadable result) leaves the college exactly as it was.
    The conditions and the timetable were made for the old data, so a change clears them (the page says so before it asks)."""
    if not S.sources:
        raise HTTPException(422, "วิทยาลัยนี้ยังไม่มีข้อมูลเดิมให้เพิ่มต่อ")
    if _job_running():
        raise HTTPException(409, "กำลังจัดตารางอยู่ รอให้เสร็จ (หรือกดยกเลิก) ก่อนเพิ่มข้อมูล")
    try:
        res = merge.merge_files(list(S.sources), data, on_conflict or None)
    except merge.MergeError as e:
        raise HTTPException(422, str(e))
    info = {"report": res["report"], "conflicts": res["conflicts"][:20], "conflict_count": len(res["conflicts"])}
    if res["needs_choice"]:
        return {"needs_choice": True, "appended": info}
    if not res["changed"]:
        return {"unchanged": True, "appended": info}
    prob, issues, report, found = _ingest(res["files"], zip_notes)
    out = _adopt(prob, issues, ", ".join(n for n, _ in res["files"]), "cpsat", "normal", False, report, found, ack, raw=res["files"], edited=set(S.edited))
    out["appended"] = info
    return out


def _source(idx: int):
    if not (0 <= idx < len(S.sources)):
        raise HTTPException(404, "ไม่พบไฟล์นี้ (ไฟล์ต้นฉบับอาจหายหลังรีสตาร์ตระบบ กรุณาอัปโหลดใหม่)")
    return S.sources[idx]


@app.get("/api/files/{idx}/table")
async def file_table(idx: int, sheet: str = "", offset: int = 0, limit: int = 200, _: dict = Depends(admin)):
    """A page of the whole table of one uploaded file (every row, not just the preview)."""
    name, data = _source(idx)
    try:
        return sources.page(name, data, sheet, offset, limit)
    except sources.SourceError as e:
        raise HTTPException(422, str(e))
    except Exception:
        raise HTTPException(422, "อ่านไฟล์นี้ไม่ได้")


@app.put("/api/files/{idx}/table")
async def file_edit(idx: int, request: Request, _: dict = Depends(admin)):
    """Change cells / delete rows / add rows of one uploaded file, then read all the files again from scratch.
    Conditions and any timetable belong to the old data, so they are cleared (the page asks first). On any problem
    the old data stays exactly as it was."""
    body = await _json(request)
    if _job_running():
        raise HTTPException(409, "กำลังจัดตารางอยู่ รอให้เสร็จ (หรือกดยกเลิก) ก่อนแก้ไฟล์")
    name, data = _source(idx)
    if body.get("version") != sources.version(data):
        raise HTTPException(409, "ไฟล์เปลี่ยนไปแล้วตั้งแต่เปิดดู กรุณาเปิดใหม่")
    return _commit_file_edit(idx, body.get("sheet") or "", body)


def _commit_file_edit(idx: int, sheet: str, edits: dict) -> dict:
    """Write the edit into file `idx`, read all the files again; on any problem the old data stays as it was."""
    name, data = _source(idx)
    try:
        new = sources.apply_edits(name, data, sheet, edits)
    except sources.SourceError as e:
        raise HTTPException(422, str(e))
    files = list(S.sources)
    files[idx] = (name, new)
    prob, issues, report, found = _ingest(files, [])
    out = _adopt(prob, issues, ", ".join(n for n, _ in files), start=False, files=report, findings=found,
                 raw=files, edited=set(S.edited) | {name})
    return {**out, "edited_file": name}


# ---------------------------------------------------------------- master-data pages (teachers, groups, subjects, rooms ...)
@app.get("/api/manage")
async def manage_tables(_: dict = Depends(admin)):
    if not S.sources:
        return {"tables": [], "has_schedule": False}
    return {"tables": manage.tables(list(S.sources)), "has_schedule": S.current_run() is not None, "conditions": len(S.conditions)}


@app.get("/api/manage/rows")
async def manage_rows(key: str, q: str = "", offset: int = 0, limit: int = 100, _: dict = Depends(admin)):
    try:
        return manage.rows(list(S.sources), key, q, max(0, offset), max(1, min(300, limit)))
    except sources.SourceError as e:
        raise HTTPException(422, str(e))


@app.post("/api/manage/save")
async def manage_save(request: Request, u: dict = Depends(admin)):
    """One add / edit / delete of a row of a master-data table (checked first), then the files are read again. A timetable and conditions that exist are
    kept as far as they still hold (the same way as an order in the chat)."""
    body = await _json(request)
    if _job_running():
        raise HTTPException(409, "กำลังจัดตารางอยู่ รอให้เสร็จ (หรือกดยกเลิก) ก่อนแก้ข้อมูล")
    files = list(S.sources)
    try:
        edits = manage.plan(files, body)
    except manage.InUse as e:
        raise HTTPException(409, f"ยังถูกใช้อยู่ใน {e.used} รายการ ถ้าลบ รายการเหล่านั้นจะชี้ไปหาสิ่งที่ไม่มีแล้ว", headers={"X-Error-Code": "in_use"})
    except sources.SourceError as e:
        raise HTTPException(422, str(e))
    idx = next(t["idx"] for t in manage.tables(files) if t["key"] == str(body.get("key")))
    sheet = next(t["sheet"] for t in manage.tables(files) if t["key"] == str(body.get("key")))
    if not S.problem or (S.current_run() is None and not S.conditions):
        return _commit_file_edit(idx, sheet, edits)
    name, data = _source(idx)
    try:
        files[idx] = (name, sources.apply_edits(name, data, sheet, edits))
    except sources.SourceError as e:
        raise HTTPException(422, str(e))
    title = next(t["title"] for t in manage.tables(files) if t["key"] == str(body.get("key")))
    text = {"add": "เพิ่ม", "delete": "ลบ"}.get(str(body.get("op")), "แก้ไข") + f"ข้อมูล{title}"
    try:
        sim = _live_store([], text, u, (files, text))
    except livechat.ChatError as e:
        if body.get("force"):   # the person was told that the rest of the data may no longer be usable, and said yes
            return _commit_file_edit(idx, sheet, edits)
        raise HTTPException(422, str(e))
    return {"ok": True, "edited_file": name, "kept": True, "regenerate": sim["regenerate"], "lost": sim["lost"], "conditions": S.conditions, "text": text}


def _grid_settings() -> dict:
    """The grid values now in force and where each came from (shown on the optional-settings card). Only a competition-format data set
    reads a settings table, so only there can they be changed from the page."""
    p = S.problem
    cfg = p.config
    longest = max(official._runs(cfg), default=0)
    src = cfg.sources or {}
    return {"editable": bool(p.source_format == "official" and S.sources), "break": [b for b in cfg.break_after], "cap": cfg.group_max_per_day,
            "block": cfg.max_block, "periods": cfg.periods, "longest_run": longest, "split": bool(cfg.split_same_day),
            "lunch": bool(cfg.lunch_join),
            "sources": {"break": src.get("break", ""), "cap": src.get("cap", ""), "block": src.get("block", ""), "split": src.get("split", ""),
                        "lunch": src.get("lunch", "")},
            "break_from_column": str(src.get("break", "")).startswith("คอลัมน์ในไฟล์")}


@app.put("/api/settings")
async def settings_put(request: Request, _: dict = Depends(admin)):
    """Change the break periods, the per-day cap of a class or the longest block. The values are written into the data set's own settings
    table (config.csv, added when absent) and every file is read again exactly as after a file edit: conditions and any timetable are
    cleared (the page asks first). A value that is null / "default" removes the key, so the document's default applies again."""
    body = await _json(request)
    if not S.problem or not S.sources:
        raise HTTPException(400, "ยังไม่ได้นำเข้าข้อมูล")
    if S.problem.source_format != "official":
        raise HTTPException(422, "ข้อมูลชุดนี้ไม่ใช้ไฟล์ตั้งค่า ให้แก้ไขในไฟล์ต้นฉบับ (ชีต config)")
    if _job_running():
        raise HTTPException(409, "กำลังจัดตารางอยู่ รอให้เสร็จ (หรือกดยกเลิก) ก่อนเปลี่ยนค่า")
    cfg = S.problem.config
    longest = max(official._runs(cfg), default=0)
    want: dict = {}   # canonical key -> text value, or None = remove
    if "break" in body:
        v = body["break"]
        if v in (None, "default"):
            want["break"] = None
        elif v in ("none", [], ""):
            want["break"] = "ไม่มี"
        else:
            try:
                nums = sorted({int(x) for x in (v if isinstance(v, list) else str(v).replace(";", ",").split(","))})
            except (TypeError, ValueError):
                raise HTTPException(422, "คาบพักต้องเป็นตัวเลขคาบ เช่น 5 หรือ 5,6")
            if not nums or any(not 1 <= n <= cfg.periods for n in nums):
                raise HTTPException(422, f"คาบพักต้องอยู่ระหว่างคาบที่ 1 ถึง {cfg.periods}")
            want["break"] = ",".join(str(n) for n in nums)
    if "cap" in body:
        v = body["cap"]
        if v in (None, "default"):
            want["cap"] = None
        elif v in ("none", "unlimited"):
            want["cap"] = "ไม่จำกัด"
        else:
            try:
                n = int(v)
            except (TypeError, ValueError):
                raise HTTPException(422, "เพดานคาบต่อวันต้องเป็นจำนวนเต็มบวก หรือเลือก ไม่จำกัด")
            if n < 1:
                raise HTTPException(422, "เพดานคาบต่อวันต้องเป็นจำนวนเต็มบวก หรือเลือก ไม่จำกัด")
            want["cap"] = str(n)
    if "block" in body:
        v = body["block"]
        if v in (None, "default"):
            want["block"] = None
        else:
            try:
                n = int(v)
            except (TypeError, ValueError):
                raise HTTPException(422, "จำนวนคาบติดกันต้องเป็นจำนวนเต็มบวก")
            if n < 1 or (longest and n > longest):
                raise HTTPException(422, f"จำนวนคาบติดกันต้องอยู่ระหว่าง 1 ถึง {longest} (ช่วงต่อเนื่องที่ยาวที่สุดของวัน)")
            want["block"] = str(n)
    if "split" in body:
        v = body["split"]
        want["split"] = None if v in (None, "default", False, "false", "off") else "ใช่"
    if "lunch" in body:
        v = body["lunch"]
        want["lunch"] = None if v in (None, "default", True, "true", "on") else "ไม่"   # no key = the system's choice (on)
    if not want:
        raise HTTPException(400, "ไม่มีค่าที่ต้องการเปลี่ยน")
    files = list(S.sources)
    kv, kv_name = official.settings_table(files)
    name = kv_name or "config.csv"
    rows: list = []
    if kv_name:   # keep what the file already says (header texts, other keys), changing only these keys
        import csv as _csv
        import io as _io
        data = next(d for n, d in files if n == kv_name)
        rows = [[c for c in r] for r in _csv.reader(_io.StringIO(official._decode(data))) if len(r) >= 2 and r[0].strip()]
    keys = {"break": official._K_BREAK, "cap": official._K_GROUP_MAX, "block": official._K_BLOCK, "split": official._K_SPLIT, "lunch": official._K_LUNCH}
    from .loader import _norm
    for k, val in want.items():
        norm = {_norm(x) for x in keys[k]}
        rows = [r for r in rows if _norm(r[0]) not in norm]
        if val is not None:
            rows.append([{"break": "คาบพัก", "cap": "เพดานคาบต่อวัน", "block": "คาบติดกันสูงสุด", "split": "แบ่งวิชาในวันเดียวกัน", "lunch": "ต่อวิชาข้ามพักเที่ยง"}[k], val])
    import csv as _csv
    import io as _io
    buf = _io.StringIO()
    _csv.writer(buf, lineterminator="\n").writerows(rows if rows else [["ตั้งค่า", "ค่า"]])
    new = buf.getvalue().encode("utf-8-sig")
    idx = next((i for i, (n, _d) in enumerate(files) if n == name), None)
    if idx is None:
        files.append((name, new))
    else:
        files[idx] = (name, new)
    prob, issues, report, found = _ingest(files, [])
    out = _adopt(prob, issues, ", ".join(n for n, _ in files), start=False, files=report, findings=found, raw=files, edited=set(S.edited) | {name})
    return {**out, "settings": _grid_settings()}


@app.get("/api/auto/sample/{size}")
async def auto_sample(size: str, method: str = "cpsat", quality: str = "normal", start: bool = True, fmt: str = "", _: dict = Depends(admin)):
    if size not in sample.SIZES:
        raise HTTPException(404, "ไม่มีชุดตัวอย่างนี้")
    if fmt == "sections":   # the one-workbook format, invented and known to be solvable
        name = f"sections_{size}.xlsx"
        data = [(name, sections_sample.workbook(size))]
        prob, issues, report, found = _ingest(data, [])
        method, quality = _job_choice(method, quality)
        return _adopt(prob, issues, f"ตัวอย่างแบบตอนเรียน {size}", method, quality, start, report, found, raw=data)
    prob, issues = loader.auto_load(sample.sample_files(size))
    method, quality = _job_choice(method, quality)
    sfiles = sample.sample_files(size)
    return _adopt(prob, issues, f"ตัวอย่าง {size}", method, quality, start, filecheck.check_files(sfiles), filecheck.crosscheck(sfiles, prob),
                  raw=sfiles)


@app.get("/api/prep")
async def prep(_: dict = Depends(admin)):
    """Steps 2 and 3 of the flow: what each file is, and what they became once merged."""
    if not S.problem:
        raise HTTPException(400, "ยังไม่ได้นำเข้าข้อมูล")
    for e in S.file_report:   # an edit button only where the original file is really still here
        i = e.get("idx")
        e["editable"] = bool(i is not None and 0 <= i < len(S.sources) and S.sources[i][0] == e["file"].split(" › ")[0]
                             and sources.editable(S.sources[i][0]))
    return {"files": S.file_report, "settings": _grid_settings(), "gate": _gate(), "clean": _is_clean(), "findings": S.findings or filecheck.feasibility(S.problem),
            "merge": filecheck.merge_summary(S.problem, S.file_report), "fixes": S.fix_log,
            "summary": S.problem.summary()}


@app.get("/api/heat")
async def heat(_: dict = Depends(user)):
    """Occupancy per (day, period) for the hero grid. Without a timetable: just the empty grid shape."""
    if not S.problem:
        return {"days": ["จ.", "อ.", "พ.", "พฤ.", "ศ."], "periods": 12, "breaks": [4], "times": [f"{8 + i:02d}:00" for i in range(12)],
                "rooms_total": 0, "groups_total": 0, "rooms": None, "groups": None}
    r = S.current_run()
    if not r:
        cfg = S.problem.config
        return {"days": [(cfg.day_labels[d] if cfg.day_labels and d < len(cfg.day_labels) else str(d + 1)) for d in range(cfg.days)],
                "periods": cfg.periods, "breaks": sorted(cfg.break_set()), "times": [cfg.time_of(p) for p in range(cfg.periods)],
                "rooms_total": len(S.problem.rooms), "groups_total": len(S.problem.groups), "rooms": None, "groups": None}
    from .metrics import heatmap
    return heatmap(S.problem, r.placements)


@app.get("/api/overview")
async def overview(_: dict = Depends(user)):
    if not S.problem:
        return {"loaded": False}
    p = S.problem
    r = S.current_run()
    demand = sum(c.periods for c in p.courses.values())
    placed = sum(pl.length for pl in r.placements) if r else 0
    return {
        "loaded": True, "gate": _gate(), "summary": p.summary(), "demand": demand, "placed": placed,
        "pct": round(100 * placed / demand) if demand else 0,
        "has_schedule": r is not None, "official": p.source_format == "official",
        "run": {"id": r.id, "method": r.method, "seconds": r.seconds, "conflicts": r.verification.get("conflicts"),
                "ok": r.verification.get("ok"), "unplaced": len(r.unplaced),
                "skipped": len(S.problem.skipped)} if r else None,
        "fixes": getattr(S, "fix_log", {"total": 0, "groups": []}),
        "config": {"days": p.config.days, "periods": p.config.periods, "break_after": p.config.break_after,
                   "start": p.config.start, "end": p.config.end_time()},
    }


def _bind_job(job_id: str) -> None:
    """A job is looked up in the college it was started for (a tab may poll it after the session moved to another college)."""
    ws = JOB_WS.get(job_id)
    if ws is not None:
        _CTX.set(ws)


@app.get("/api/jobs/{job_id}")
async def job_status(job_id: str, _: dict = Depends(user)):
    _bind_job(job_id)
    j = S.jobs.get(job_id)
    if not j:
        raise HTTPException(404, "ไม่พบงาน")
    return {"id": j["id"], "status": j["status"], "trace": j["trace"], "run_id": j["run_id"], "error": j["error"],
            "elapsed": round(time.time() - j["started"], 1), "limit": j["limit"], "method": j["method"],
            "changes": j.get("changes"), "draft_id": j.get("draft_id")}


@app.get("/api/jobs/{job_id}/live")
async def job_live(job_id: str, seq: int = 0, _: dict = Depends(user)):
    """The live board of a running job: every group's week as the solver holds it NOW (real solver values, no rooms yet).
    Sent again only when it changed (seq). rows = groups; blocks = [row, day, start, length, subject number, teacher number];
    subjects[i] = [code, name]."""
    _bind_job(job_id)
    j = S.jobs.get(job_id)
    if not j:
        raise HTTPException(404, "ไม่พบงาน")
    lv, prob = j.get("live"), j.get("problem")
    head = {"status": j["status"], "elapsed": round(time.time() - j["started"], 1)}
    if not lv or prob is None or lv["seq"] == seq:
        return {**head, "seq": lv["seq"] if lv else 0, "changed": False}
    cfg = prob.config
    groups = sorted(prob.groups.values(), key=lambda g: (g.row, g.name))
    row = {g.id: i for i, g in enumerate(groups)}
    subjects, sid, teachers, tid, blocks = [], {}, [], {}, []
    for (cid, _idx), (d, s, ln) in lv["board"].items():
        c = prob.courses.get(cid)
        if c is None or c.group_id not in row:
            continue
        key = (c.code or cid, c.subject or c.code or cid)
        if key not in sid:
            sid[key] = len(subjects)
            subjects.append(list(key))
        t = prob.teachers[c.teacher_id].name if c.teacher_id in prob.teachers else ""
        if t not in tid:
            tid[t] = len(teachers)
            teachers.append(t)
        blocks.append([row[c.group_id], d, s, ln, sid[key], tid[t]])
    demand = sum(c.periods for c in prob.courses.values())
    return {**head, "seq": lv["seq"], "changed": True, "stage": lv["stage"], "t": lv["t"], "rounds": lv["rounds"],
            "groups": [g.name for g in groups], "days": [DAY_NAMES[d] for d in range(cfg.days)], "periods": cfg.periods,
            "breaks": sorted(cfg.break_set()), "times": [f"{cfg.time_of(p)}-{cfg.time_of(p + 1)}" for p in range(cfg.periods)],
            "late": late_from(cfg),   # the first period at or after 16:00 (None: the day ends before)
            "subjects": subjects, "teachers": teachers, "blocks": blocks,
            "placed": sum(b[3] for b in blocks), "demand": demand}


@app.post("/api/jobs/{job_id}/cancel")
async def job_cancel(job_id: str, _: dict = Depends(admin)):
    _bind_job(job_id)
    j = S.jobs.get(job_id)
    if not j:
        raise HTTPException(404, "ไม่พบงาน")
    j["cancel"].set()
    return {"ok": True}


# ---------------------------------------------------------------- colleges
@app.get("/api/colleges")
async def colleges_list(request: Request, _: dict = Depends(user)):
    """Every college that holds data, newest first; `active` marks the one this tab is bound to."""
    bound = _ws().college_id
    limit = users.visible_ids(_)
    return {"colleges": [{**c, "active": c["id"] == bound, "running": bool(c["id"] in WORKSPACES and any(j["status"] == "running" for j in WORKSPACES[c["id"]].jobs.values())),
                          "logo": _college_logo_url(c)}
                         for c in store.list_colleges() if limit is None or c["id"] in limit], "active": bound}


def _college_logo_url(c: dict) -> str:
    """The picture shown beside a college's name: the logo its administrator uploaded, else the one the system holds for that name, else none."""
    own = store.get_logo(c["id"])
    return f"/api/colleges/{c['id']}/logo?v={hashlib.md5(own).hexdigest()[:8]}" if own else college_logos.url_for(c["name"])


@app.get("/api/colleges/{cid}/logo")
async def college_logo(cid: int, u: dict = Depends(user)):
    limit = users.visible_ids(u)
    data = store.get_logo(cid) if (limit is None or cid in limit) else None
    if not data:
        raise HTTPException(404)
    return Response(data, media_type="image/png" if data.startswith(b"\x89PNG") else "image/jpeg", headers={"Cache-Control": "private, max-age=3600"})


@app.get("/api/colleges/check")
async def colleges_check(name: str = "", _: dict = Depends(admin)):
    """Before an upload: is this name already a college? (the page then asks replace / add / cancel) and which names look like it."""
    name = re.sub(r"\s+", " ", name).strip()
    if not name:
        raise HTTPException(422, "ต้องระบุชื่อวิทยาลัย")
    old = store.find_by_name(name)
    return {"name": name, "exists": old, "similar": [{"id": c["id"], "name": c["name"]} for c in store.similar(name)]}


@app.get("/api/colleges/{cid}/files")
async def colleges_files(cid: int, _: dict = Depends(admin)):
    """The files this college was loaded from, as one zip (what a user downloads before replacing or deleting the data)."""
    info = store.get(cid)
    if info is None:
        raise HTTPException(404, "ไม่พบวิทยาลัยนี้")
    ws = _load_workspace(cid)
    files = list(ws.sources) if ws else []
    if not files:
        raise HTTPException(404, "วิทยาลัยนี้ไม่มีไฟล์ต้นฉบับเก็บไว้")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files:
            z.writestr(name, data)
    from urllib.parse import quote
    fname = re.sub(r'[\\/:*?"<>|]+', "_", info["name"]) + "-ไฟล์ต้นฉบับ.zip"
    return Response(buf.getvalue(), media_type="application/zip", headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(fname)}"})


@app.put("/api/colleges/{cid}")
async def colleges_rename(cid: int, request: Request, _: dict = Depends(admin)):
    """Change a college's name (the form header follows it unless the admin typed another). A name another college has is refused."""
    _prev = store.get(cid)
    if _prev is None:
        raise HTTPException(404, "ไม่พบวิทยาลัยนี้")
    old_name = _prev["name"]
    body = await _json(request)
    try:
        store.rename(cid, str(body.get("name", "")))
    except store.StoreError as e:
        raise HTTPException(422, str(e))
    ws = _load_workspace(cid)
    if ws is not None:
        ws.college_name = store.get(cid)["name"]
    _audit(_, "college_rename", cid, store.get(cid)["name"], f"จาก {old_name}")
    return {"id": cid, "name": store.get(cid)["name"]}


@app.delete("/api/colleges/{cid}")
async def colleges_delete(cid: int, request: Request, _: dict = Depends(admin)):
    """Really deletes a college (data, files, timetable). The caller must send its exact name, so a stray click or a stale page cannot do it."""
    info = store.get(cid)
    if info is None:
        raise HTTPException(404, "ไม่พบวิทยาลัยนี้")
    try:
        body = await _json(request)
    except Exception:
        body = {}
    if store.norm(str(body.get("confirm_name", ""))) != store.norm(info["name"]) or not str(body.get("confirm_name", "")).strip():
        raise HTTPException(422, "ชื่อที่พิมพ์ยืนยันไม่ตรงกับชื่อวิทยาลัย จึงยังไม่ลบ")
    _snapshot_or_refuse("delete")   # fail closed: no safety copy, no delete
    ws = _load_workspace(cid)
    if ws is not None:
        _discard_workspace(ws)
    else:
        store.delete(cid)
    _audit(_, "college_delete", cid, info["name"], "มีสำเนาสำรองก่อนลบ")
    return {"deleted": cid, "name": info["name"]}


@app.post("/api/colleges/{cid}/open")
async def colleges_open(cid: int, response: Response, u: dict = Depends(user)):
    limit = users.visible_ids(u)
    if limit is not None and cid not in limit:
        raise HTTPException(403, "บัญชีนี้ไม่มีสิทธิ์เปิดวิทยาลัยนี้")
    ws = _load_workspace(cid)
    if ws is None:
        raise HTTPException(404, "ไม่พบวิทยาลัยนี้")
    _LAST[0] = ws
    response.headers.append("set-cookie", college_cookie(cid))
    return {"id": cid, "name": ws.college_name}


# ---------------------------------------------------------------- results
def _need_run() -> RunResult:
    r = S.current_run()
    if not r or not S.problem:
        raise HTTPException(404, "ยังไม่มีตารางสอน กรุณานำเข้าข้อมูลแล้วกดจัดตาราง")
    return r


def _refresh_run(r: RunResult):
    r.verification = verify(S.problem, r.placements)
    r.metrics = compute_metrics(S.problem, r.placements, S.weights)
    placed = {(p.course_id, p.index) for p in r.placements}
    r.unplaced = [u for u in r.unplaced if (u["course_id"], u.get("index")) not in placed]


@app.get("/api/edit/options")
async def edit_options(course_id: str, index: int, _: dict = Depends(admin)):
    r = _need_run()
    pl = editing.find_unit(r.placements, course_id, index)
    if pl is None:
        raise HTTPException(404, "ไม่พบบล็อกนี้")
    return {"slots": editing.options_for(S.problem, r.placements, pl), "length": pl.length}


@app.post("/api/edit/move")
async def edit_move(request: Request, _: dict = Depends(admin)):
    _refuse_if_stopped("ย้ายคาบ")
    body = await _json(request)
    with S.lock:
        r = _need_run()
        try:
            cid, idx, day, start = str(body["course_id"]), int(body["index"]), int(body["day"]), int(body["start"])
        except (KeyError, TypeError, ValueError):
            raise HTTPException(400, "ข้อมูลไม่ครบ")
        new, errs = editing.move(S.problem, r.placements, cid, idx, day, start, body.get("room_id") or None)
        if errs:
            return JSONResponse({"ok": False, "errors": errs}, status_code=200)
        S.undo.append(list(r.placements))
        del S.undo[:-30]
        r.placements = new
        _refresh_run(r)
    save_state()
    return {"ok": True, "conflicts": r.verification["conflicts"], "undo": len(S.undo)}


@app.post("/api/edit/undo")
async def edit_undo(_: dict = Depends(admin)):
    _refuse_if_stopped("ย้อนกลับการย้ายคาบ")
    with S.lock:
        r = _need_run()
        if not S.undo:
            raise HTTPException(400, "ไม่มีรายการให้ย้อนกลับ")
        r.placements = S.undo.pop()
        _refresh_run(r)
    save_state()
    return {"ok": True, "undo": len(S.undo)}


@app.get("/api/assistant/status")
async def assistant_status(_: dict = Depends(user)):
    ex = []
    if S.problem and S.problem.teachers:
        ts = list(S.problem.teachers.values())
        ex = [f"{ts[0].name} ไม่ว่างบ่ายวันศุกร์", f"{ts[min(1, len(ts) - 1)].name} สอนไม่เกิน 4 คาบต่อวัน"]
        if S.problem.rooms:
            rn = next(iter(S.problem.rooms.values())).name
            ex.append(f"{rn if rn.startswith('ห้อง') else 'ห้อง ' + rn} ปิดใช้วันจันทร์")
        cfg = S.problem.config
        last = [q for q in range(cfg.periods) if not cfg.is_break(q)]
        if last:   # the clock time comes from the uploaded timeslots, not a fixed 17:00
            ex.append(f"ปิดคาบหลัง {cfg.time_of(last[-1])} ทุกกลุ่ม")
        from .conditions import pair_groups
        if pair_groups(S.problem):   # groups 1/1 + 1/2, 1/3 + 1/4 ... can study the common subjects together
            ex.append("กลุ่มเรียนที่เป็นคู่ (1/1 กับ 1/2, 1/3 กับ 1/4) เรียนวิชาสามัญรวมกัน")
        ex.append("ทำไมจัดตารางไม่ครบ")
    return {"llm": assistant.llm_available(), **assistant.llm_info(), "examples": ex}


@app.post("/api/assistant/propose")
async def assistant_propose(request: Request, _: dict = Depends(admin)):
    if not S.problem:
        raise HTTPException(400, "ยังไม่ได้นำเข้าข้อมูล")
    body = await _json(request)
    text = str(body.get("text", "")).strip()[:2000]
    if not text:
        raise HTTPException(400, "กรุณาพิมพ์คำสั่ง")
    return assistant.propose(S.problem, text)


@app.post("/api/assistant/chat")
async def assistant_chat(request: Request, _: dict = Depends(admin)):
    if not S.problem:
        raise HTTPException(400, "ยังไม่ได้นำเข้าข้อมูล")
    body = await _json(request)
    facts = None
    r = S.current_run()
    if r:
        facts, _un = assistant.summary_lines({"verification": r.verification, "metrics": r.metrics,
                                              "comparison": r.comparison, "unplaced": r.unplaced})
    out = assistant.chat(S.problem, body.get("messages"), facts)
    try:   # how the words were read (built by code from the user's text and the data, never by the model)
        hist = assistant._clean_history(body.get("messages"))
        last_ai = max([i for i, x in enumerate(hist) if x["role"] == "assistant" and x.get("kind") != "ask"], default=-1)
        texts = [x["content"] for x in hist[last_ai + 1:] if x["role"] == "user"] or [hist[-1]["content"]]
        out["explain"] = explain.build(S.problem, texts, out)
    except Exception:
        out["explain"] = None
    out["impact"] = assistant.impact(S.problem, list(r.placements), out["actions"]) if (r and out["actions"]) else None
    return out


@app.post("/api/assistant/apply")
async def assistant_apply(request: Request, _: dict = Depends(admin)):
    if not S.problem:
        raise HTTPException(400, "ยังไม่ได้นำเข้าข้อมูล")
    _refuse_if_stopped("เพิ่มหรือแก้เงื่อนไข")
    body = await _json(request)
    if _job_running():
        raise HTTPException(409, "กำลังจัดตารางอยู่ รอให้เสร็จ (หรือกดยกเลิก) ก่อนเพิ่มเงื่อนไข")
    with S.lock:
        recs, skipped = assistant.apply_conditions(S.problem, body.get("actions") or [], S.conditions)
        r = S.current_run()
        if r and recs:
            _refresh_run(r)
    if recs:
        _refresh_findings()
    save_state()
    return {"applied": [c["text"] for c in recs], "skipped": skipped, "conditions": S.conditions,
            "note": "ระบบจะจัดตารางใหม่ให้ตามเงื่อนไขนี้" if recs else "ไม่มีรายการที่ใช้ได้"}


@app.post("/api/conditions/relax")
async def conditions_relax(_: dict = Depends(admin)):
    """The "let the system fix it" choice for conditions that can never be met (minimum hours above what exists): each such
    minimum is lowered to what its teacher can really reach, as ordinary (removable) conditions. Nothing else is touched."""
    if not S.problem:
        raise HTTPException(400, "ยังไม่ได้นำเข้าข้อมูล")
    _refuse_if_stopped("ปรับเงื่อนไข")
    if _job_running():
        raise HTTPException(409, "กำลังจัดตารางอยู่ รอให้เสร็จ (หรือกดยกเลิก) ก่อนปรับเงื่อนไข")
    changes = filecheck.relax_minimums(S.problem)
    by_value: dict = {}
    for t, _old, new in changes:
        by_value.setdefault(new, []).append(t.id)
    actions = [{"action": "teacher_hours", "who": {"teachers": ids}, "min": v} for v, ids in by_value.items()]
    with S.lock:
        recs, skipped = assistant.apply_conditions(S.problem, actions, S.conditions) if actions else ([], [])
        r = S.current_run()
        if r and recs:
            _refresh_run(r)
    if recs:
        _refresh_findings()
    save_state()
    left = [f for f in (S.findings or []) if f.get("code") == "condition_infeasible"]
    return {"changed": [{"teacher": t.name, "from": old, "to": new} for t, old, new in changes], "applied": [c["text"] for c in recs],
            "left": [f["message"] for f in left], "conditions": S.conditions}


@app.get("/api/conditions")
async def conditions_list(_: dict = Depends(user)):
    return S.conditions


@app.delete("/api/conditions/{cid}")
async def condition_remove(cid: str, _: dict = Depends(admin)):
    if not S.problem:
        raise HTTPException(400, "ยังไม่ได้นำเข้าข้อมูล")
    _refuse_if_stopped("ลบเงื่อนไข", removing=True)
    if _job_running():
        raise HTTPException(409, "กำลังจัดตารางอยู่ รอให้เสร็จ (หรือกดยกเลิก) ก่อนยกเลิกเงื่อนไข")
    with S.lock:
        rec = next((c for c in S.conditions if c["id"] == cid), None)
        if rec is None:
            raise HTTPException(404, "ไม่พบเงื่อนไขนี้")
        assistant.revert_condition(S.problem, rec)
        S.conditions.remove(rec)
        if rec.get("action") == "groups_joint_common":
            off_key = "joint_other" if ":all:" in rec.get("key", "") else "joint_common"
            if off_key not in S.problem.defaults_off:
                S.problem.defaults_off.append(off_key)   # the administrator took the default away: it stays away
        r = S.current_run()
        if r:
            _refresh_run(r)
    _refresh_findings()
    save_state()
    return {"removed": rec["text"], "conditions": S.conditions}


def _joint_mode() -> dict:
    """Which way the pairs of groups (1/1+1/2 ...) are taught together: every subject they registered identically ("all": what the judges'
    validator demands), only the common subjects ("common"), or neither ("off"). `available` = this data set has such pairs."""
    pairs = conditions_mod.pair_groups(S.problem) if S.problem and S.problem.source_format == "official" else []
    recs = [c for c in S.conditions if c.get("action") == "groups_joint_common"]
    mode = "all" if any(":all:" in c.get("key", "") for c in recs) else "common" if recs else "off"
    return {"available": bool(pairs), "mode": mode}


@app.get("/api/joint-mode")
async def joint_mode_get(_: dict = Depends(user)):
    return _joint_mode()


@app.put("/api/joint-mode")
async def joint_mode_put(request: Request, _: dict = Depends(admin)):
    """The two ways of teaching a pair of groups together, as one switch (they are ordinary conditions underneath, listed and removable)."""
    body = await _json(request)
    mode = body.get("mode") if isinstance(body, dict) else None
    if mode not in ("all", "common"):
        raise HTTPException(422, "mode ต้องเป็น all หรือ common")
    if not S.problem:
        raise HTTPException(400, "ยังไม่ได้นำเข้าข้อมูล")
    _refuse_if_stopped("เปลี่ยนวิธีเรียนรวมของคู่กลุ่ม")
    if _job_running():
        raise HTTPException(409, "กำลังจัดตารางอยู่ รอให้เสร็จ (หรือกดยกเลิก) ก่อน")
    with S.lock:
        if not _joint_mode()["available"]:
            raise HTTPException(400, "ข้อมูลชุดนี้ไม่มีคู่กลุ่มเรียน (ชื่อแบบ ชั้น/ห้อง ในไฟล์ 7 ชุด)")
        off = S.problem.defaults_off
        if mode == "common":
            for rec in [c for c in S.conditions if c.get("action") == "groups_joint_common" and ":all:" in c.get("key", "")]:
                assistant.revert_condition(S.problem, rec)
                S.conditions.remove(rec)
            if "joint_other" not in off:
                off.append("joint_other")
            if "joint_common" in off:
                off.remove("joint_common")
        else:
            for k in ("joint_other", "joint_common"):
                if k in off:
                    off.remove(k)
        conditions_mod.default_conditions(S.problem, S.conditions)
        r = S.current_run()
        if r:
            _refresh_run(r)
    _refresh_findings()
    save_state()
    return {**_joint_mode(), "conditions": S.conditions}


# ---------------------------------------------------------------- live chat: order any change in plain Thai (see livechat.py)
def _live_state() -> dict:
    r = S.current_run()
    items = _week_items_now(r)[0] if r else []
    return {"problem": S.problem, "conditions": S.conditions, "placements": list(r.placements) if r else [], "files": list(S.sources), "week_items": items}


def _live_sim(commands, edited=None) -> dict:
    """The commands done on a copy (nothing live changes). A change that would leave data the system refuses to schedule is refused here."""
    def ingest(files):
        try:
            return _ingest(files, [])
        except HTTPException as e:
            raise livechat.ChatError(str(e.detail))
    sim = livechat.simulate(_live_state(), commands, ingest, edited)
    if sim["read"]:
        _p, issues, report, found = sim["read"]
        for e in report:
            if e.get("idx") is not None and e["file"].split(" › ")[0] in set(S.edited) | _changed_names(sim["files"]):
                e["edited"] = True
        sim["issues"], sim["report"] = issues, report
        sim["findings"] = [f for f in found if f.get("stage") != 3] + filecheck.feasibility(sim["problem"])
        gate = severity.assess(sim["findings"], report, sim["problem"])
        if gate["stop"] and not _gate()["stop"]:
            raise livechat.ChatError("ทำไม่ได้ เพราะข้อมูลจะเสียจนจัดตารางไม่ได้: " + "; ".join(i["message"] for i in gate["items"][:2]))
    return sim


def _changed_names(files) -> set:
    old = dict(S.sources)
    return {n for n, d in files or [] if old.get(n) != d}


def _live_view(sim: dict) -> dict:
    """What the card shows about a simulated change."""
    return {k: sim[k] for k in ("commands", "lost", "loose", "kept", "blocks", "regenerate", "fresh", "has_schedule")} | {"data": sim["files"] is not None}


def _live_remember(text: str) -> None:
    """Keep the state before a chat order. The objects are never changed in place afterwards: every order works on copies of them."""
    r = S.current_run()
    S.chat_undo.append({"text": text, "at": time.time(), "problem": S.problem, "conditions": S.conditions, "run": r, "sources": list(S.sources), "edited": set(S.edited),
                        "findings": S.findings, "file_report": S.file_report, "fix_log": S.fix_log, "week_items": list(S.week_items), "week_run": S.week_run})
    del S.chat_undo[:-5]


def _live_files(sim: dict) -> None:
    if sim.get("files") is None:
        return
    source = S.fix_log.get("source", "")
    S.edited = set(S.edited) | _changed_names(sim["files"])
    S.sources, S.sources_dirty = list(sim["files"]), True
    S.fix_log = {**_fix_groups(sim["issues"]), "source": source}
    S.file_report, S.findings = sim["report"], sim["findings"]


def _live_guard(what: str) -> None:
    if not S.problem:
        raise HTTPException(400, "ยังไม่ได้นำเข้าข้อมูล")
    if _job_running():
        raise HTTPException(409, f"กำลังจัดตารางอยู่ รอให้เสร็จ (หรือกดยกเลิก) ก่อน{what}")


def _live_check(commands) -> None:
    if any(isinstance(c, dict) and c.get("action") != "data_edit" for c in commands or []):
        _refuse_if_stopped("สั่งงานนี้")   # with fatal data only repairing the data stays open


@app.get("/api/live/status")
async def live_status(_: dict = Depends(admin)):
    ex = []
    if S.problem and S.problem.teachers:
        p, has = S.problem, S.current_run() is not None
        ts = sorted(p.teachers.values(), key=lambda t: t.id)
        busy = {c.teacher_id for c in p.courses.values()}
        t = next((t for t in ts if t.id in busy), ts[0])
        ex = ["ห้องไหนว่างวันพุธบ่าย", f"{t.name} ลาพรุ่งนี้", f"{t.name} ไม่ว่างวันศุกร์ เสนอ 3 แผน", f"ตารางของ {t.name}"] if has else \
             [f"เปลี่ยนชื่อครู {t.id} เป็น ", "เพิ่มห้อง ", f"{t.name} ไม่ว่างวันศุกร์บ่าย"]
    return {"llm": assistant.llm_available(), "examples": ex, "undo": S.chat_undo[-1]["text"] if S.chat_undo else None}


@app.post("/api/live/chat")
def live_chat(body: dict, _: dict = Depends(admin)):
    """One turn of the live chat: an answer, a question, or a card with commands to confirm. Changes nothing.
    A plain def: the model and the simulation run in a worker thread, so the other users of the server are not held up."""
    if not S.problem:
        return {"mode": "rule", "type": "answer", "text": "ยังไม่ได้เปิดข้อมูลวิทยาลัย อัปโหลดไฟล์หรือเลือกวิทยาลัยก่อน แล้วสั่งได้เลย"}
    facts, r = None, S.current_run()
    if r:
        facts, _un = assistant.summary_lines({"verification": r.verification, "metrics": r.metrics, "comparison": r.comparison, "unplaced": r.unplaced})

    def preview(commands):
        g = _gate()
        if g["stop"] and any(c.get("action") != "data_edit" for c in commands):
            raise livechat.ChatError(severity.stop_message(g, "สั่งงานนี้"))
        return _live_view(_live_sim(commands))
    try:
        return livechat.turn(_live_state(), body.get("messages"), facts, preview)
    except livechat.ChatError as e:
        return {"mode": "rule", "type": "ask" if e.choices else "answer", "text": str(e), "choices": e.choices}


def _live_run(sim: dict):
    """The timetable of a simulated change: the blocks that still hold, checked afresh."""
    from dataclasses import replace
    r = S.current_run()
    if r is None:
        return None
    new = replace(r, placements=list(sim["placements"]), unplaced=list(r.unplaced), trace=list(r.trace))
    prob = sim["problem"]
    new.verification, new.metrics = verify(prob, new.placements), compute_metrics(prob, new.placements, S.weights)
    placed = {(p.course_id, p.index) for p in new.placements}
    new.unplaced = [u for u in new.unplaced if u["course_id"] in prob.courses and (u["course_id"], u.get("index")) not in placed]
    return new


def _live_store(commands, text, u: dict, edited=None) -> dict:
    """Simulate on the state of this moment and store the result; the state before it is remembered. Raises ChatError with nothing changed."""
    ws = _ws()
    with S.lock:
        sim = _live_sim(commands, edited)
        text = text or " · ".join(c["text"] for c in sim["commands"])
        old_placements, run = S.current_run() and list(S.current_run().placements), _live_run(sim)
        _live_remember(text)
        _live_files(sim)
        S.problem, S.conditions = sim["problem"], sim["conditions"]
        S.drafts.clear()
        if run is not None:
            S.runs[run.id] = run
            S.current = run.id
            if sim["files"] is not None or sim["regenerate"]:
                S.undo.clear()   # single-block undo steps describe the timetable before this change
            elif sim["moves"]:
                S.undo.append(old_placements)
                del S.undo[:-30]
        if sim["week_items"]:
            if S.week_run != run.id:
                S.week_items, S.week_run = [], run.id
            S.week_items = (S.week_items + sim["week_items"])[-2000:]
    if sim["files"] is None:
        _refresh_findings()
    save_state()
    _audit(u, "data_edit" if edited else "live_chat", ws.college_id, ws.college_name, text[:500])
    return sim


@app.post("/api/live/do")
def live_do(body: dict, u: dict = Depends(admin)):
    """The administrator pressed the button on the card: the same commands, simulated again on the state of this moment, then stored."""
    _live_guard("สั่งงาน")
    commands = body.get("commands")
    _live_check(commands)
    try:
        sim = _live_store(commands, None, u)
    except livechat.ChatError as e:
        raise HTTPException(409, str(e))
    text = " · ".join(c["text"] for c in sim["commands"])
    return {"done": [c["text"] for c in sim["commands"]], "regenerate": sim["regenerate"], "fresh": sim["fresh"], "conditions": S.conditions, "data": sim["files"] is not None,
            "week": sim["week_items"][0]["week"] if sim["week_items"] else None, "undo": text}


@app.post("/api/live/undo")
def live_undo(u: dict = Depends(admin)):
    """Back to the state before the last chat order (data, conditions, timetable and weekly changes together)."""
    _live_guard("ย้อนกลับ")
    ws = _ws()
    with S.lock:
        if not S.chat_undo:
            raise HTTPException(400, "ไม่มีคำสั่งให้ย้อนกลับ")
        b = S.chat_undo.pop()
        cur = S.current_run()
        if b["run"] is None and cur is not None:   # a first timetable was made since: it is not thrown away, only the blocks that no longer fit
            b["run"] = _live_run({"problem": b["problem"], "placements": livechat.still_valid(S.problem, b["problem"], list(cur.placements))})
        S.problem, S.conditions, S.sources, S.edited = b["problem"], b["conditions"], b["sources"], b["edited"]
        S.findings, S.file_report, S.fix_log = b["findings"], b["file_report"], b["fix_log"]
        S.week_items, S.week_run, S.sources_dirty = b["week_items"], b["week_run"], True
        S.undo.clear()
        S.drafts.clear()
        if b["run"] is not None:
            S.runs[b["run"].id] = b["run"]
            S.current = b["run"].id
    save_state()
    _audit(u, "live_undo", ws.college_id, ws.college_name, b["text"][:500])
    return {"undone": b["text"], "conditions": S.conditions, "undo": S.chat_undo[-1]["text"] if S.chat_undo else None}


@app.post("/api/live/whatif")
def live_whatif(body: dict, _: dict = Depends(admin)):
    """Try the commands on a copy and make the timetable they would give, as a draft beside the main one (read and used through /api/shortfall)."""
    _live_guard("ลองผล")
    _need_run()
    commands, plan = body.get("commands"), None
    _live_check(commands)
    try:
        sim = _live_sim(commands)
        if body.get("plan"):   # one of the ways of /api/live/plans, worked out again here: the page only names it
            plan = next((p for p in plans.variants(S.problem, sim, list(S.current_run().placements)) if p["id"] == body["plan"]), None)
            if plan is None:
                raise livechat.ChatError("แผนนี้ใช้ไม่ได้แล้ว เพราะข้อมูลหรือตารางเปลี่ยนไป")
            if plan["commands"] is not sim["commands"]:
                sim = _live_sim(plan["commands"])
            sim["fresh"] = plan["fresh"]
    except livechat.ChatError as e:
        raise HTTPException(409, str(e))
    if sim["week_items"]:
        raise HTTPException(400, "การลาเฉพาะวันดูผลได้จากการ์ดแล้ว ไม่ต้องลองจัด")
    draft_id = uuid.uuid4().hex[:8]
    draft = {"id": draft_id, "problem": sim["problem"], "conditions": sim["conditions"], "option": {"text": " · ".join(c["text"] for c in sim["commands"])}, "base": S.problem,
             "sig": _draft_sig(), "run": None, "summary": None, "live": {k: sim.get(k) for k in ("files", "issues", "report", "findings")},
             "plan": plan and {"id": plan["id"], "watch": plan.get("watch")}}
    if not sim["regenerate"]:
        from dataclasses import replace
        draft["run"] = replace(_live_run(sim), id=uuid.uuid4().hex[:8], seconds=0.0)
    with S.lock:
        S.drafts[draft_id] = draft
        while len(S.drafts) > 3:
            S.drafts.pop(next(iter(S.drafts)))
    if draft["run"]:
        return {"job_id": None, "draft_id": draft_id}
    try:
        return {"job_id": _start_job("cpsat", 42, adm.clamp_limit(None, auto_time_limit(sim["problem"], "normal")), False, keep=None if sim["fresh"] else list(sim["placements"]), draft=draft), "draft_id": draft_id}
    except HTTPException:
        S.drafts.pop(draft_id, None)
        raise


@app.post("/api/live/plans")
def live_plans(body: dict, _: dict = Depends(admin)):
    """The ways this order can be carried out (names and reasons only; each is then tried through /api/live/whatif with its id)."""
    _live_guard("เทียบแผน")
    _need_run()
    commands = body.get("commands")
    _live_check(commands)
    try:
        sim = _live_sim(commands)
    except livechat.ChatError as e:
        raise HTTPException(409, str(e))
    return {"plans": [{k: p[k] for k in ("id", "title", "why")} for p in plans.variants(S.problem, sim, list(S.current_run().placements))]}


@app.get("/api/live/plans/compare")
def live_plans_compare(ids: str, _: dict = Depends(admin)):
    """The tried plans side by side, counted against the timetable in use, and the one the rules put first."""
    r, rows = _need_run(), []
    for i in ids.split(",")[:3]:
        d = S.drafts.get(i)
        if not d or not d.get("plan") or d["run"] is None:
            continue
        if d["sig"] != _draft_sig():
            raise HTTPException(409, "ข้อมูลหรือตารางเปลี่ยนไประหว่างลอง สั่งใหม่อีกครั้ง")
        if "facts" not in d:
            d["facts"] = plans.facts(S.problem, r, d["problem"], d["run"], d["plan"]["watch"])
        rows.append({"id": d["plan"]["id"], "draft_id": i, **d["facts"]})
    if not rows:
        raise HTTPException(404, "ไม่พบแผนที่ลองไว้")
    same: dict = {}   # two ways that came out as the very same timetable are one plan
    one = [x for x in rows if same.setdefault((x["same"], x["left"]), x["id"]) == x["id"]]
    best, why = plans.rank(one)
    return {"rows": [{**{k: v for k, v in x.items() if k != "same"}, "reason": why[x["id"]]} for x in one], "best": best,
            "twins": [{"id": x["id"], "of": same[(x["same"], x["left"])]} for x in rows if x not in one]}


@app.get("/api/assistant/explain")
async def assistant_explain(_: dict = Depends(user)):
    r = _need_run()
    rep = {"verification": r.verification, "metrics": r.metrics, "comparison": r.comparison, "unplaced": r.unplaced}
    return assistant.explain(rep, prob=S.problem)


@app.get("/api/status")
async def status(_: dict = Depends(user)):
    r = S.current_run()
    return {"has_problem": S.problem is not None, "has_schedule": r is not None, "gate": _gate(),
            "official": bool(S.problem and S.problem.source_format == "official"),
            "sections": bool(S.problem and S.problem.source_format == "sections"),
            "summary": S.problem.summary() if S.problem else None,
            "run": {"id": r.id, "method": r.method, "seed": r.seed, "seconds": r.seconds} if r else None}


@app.get("/api/entities")
async def api_entities(view: str = "group", _: dict = Depends(user)):
    if not S.problem or view not in views.VIEWS:
        raise HTTPException(404)
    return views.entities(S.problem, view)


@app.get("/api/special/options")
async def special_options(_: dict = Depends(user)):
    """Everything the 'special rules of the round' form lists, so nothing has to be typed: people, rooms, groups, subjects, days and periods."""
    if not S.problem:
        raise HTTPException(404)
    prob, cfg = S.problem, S.problem.config
    subj: dict = {}
    for c in prob.courses.values():
        subj.setdefault(c.code or c.id, c.subject)
    return {"teachers": views.entities(prob, "teacher"), "rooms": views.entities(prob, "room"), "groups": views.entities(prob, "group"),
            "subjects": [{"id": k, "name": f"{k} {v}"} for k, v in sorted(subj.items())],
            "days": [DAY_NAMES[i] for i in range(cfg.days)],
            "periods": [{"n": p + 1, "label": f"คาบ {p + 1} ({cfg.time_of(p)})"} for p in range(cfg.periods)]}


@app.post("/api/special/check")
async def special_check(request: Request, _: dict = Depends(admin)):
    """One rule from the form, checked against the real data and described in plain Thai. Nothing is saved."""
    if not S.problem:
        raise HTTPException(400, "ยังไม่ได้นำเข้าข้อมูล")
    body = await _json(request)
    clean, err = assistant.validate_action(S.problem, body.get("action") or {})
    if clean is None:
        raise HTTPException(400, err or "ข้อกำหนดนี้ใช้ไม่ได้")
    return {"text": clean.get("text", ""), "action": body.get("action")}


@app.get("/api/timetable")
async def timetable(view: str = "group", id: str = "", _: dict = Depends(user)):
    r = _need_run()
    if view not in views.VIEWS:
        raise HTTPException(400, "view ไม่ถูกต้อง")
    ents = views.entities(S.problem, view)
    if not id and ents:
        id = ents[0]["id"]
    if id not in {e["id"] for e in ents}:
        raise HTTPException(404, "ไม่พบรายการนี้")
    return views.grid(S.problem, r.placements, view, id)


# ---------------------------------------------------------------- changes for one calendar week (the base timetable is never touched)
def _week_items_now(r) -> tuple[list, int]:
    """(the changes that describe the timetable on show, how many older ones belong to a timetable that has since been replaced)."""
    if S.week_run != r.id:
        return [], len(S.week_items)
    return list(S.week_items), 0


@app.get("/api/weeks")
async def weeks_list(_: dict = Depends(user)):
    r = _need_run()
    items, stale = _week_items_now(r)
    return {"weeks": weeks.week_summary(S.problem, items), "stale": stale}


@app.get("/api/week/timetable")
async def week_timetable(week: str, view: str = "group", id: str = "", _: dict = Depends(user)):
    r = _need_run()
    if view not in views.VIEWS:
        raise HTTPException(400, "view ไม่ถูกต้อง")
    try:
        mon = weeks.monday_of(week)
    except weeks.WeekError as e:
        raise HTTPException(422, str(e))
    ents = views.entities(S.problem, view)
    if not id and ents:
        id = ents[0]["id"]
    if id not in {e["id"] for e in ents}:
        raise HTTPException(404, "ไม่พบรายการนี้")
    items, stale = _week_items_now(r)
    mine = [x for x in items if x["week"] == mon]
    eff, rep = weeks.effective(S.problem, r.placements, mine)
    ok = {x["id"]: x for x in rep}
    out = views.grid(weeks.week_problem(S.problem, mine), eff, view, id)   # a substitute teacher's block is a course of the week only
    base_cells = views.grid(S.problem, r.placements, view, id)["cells"]
    same = lambda a, b: bool(a and b) and a["course_id"].split(weeks.SUB)[0] == b["course_id"].split(weeks.SUB)[0] and a["index"] == b["index"]
    for d, row in enumerate(out["cells"]):   # mark the blocks that are not where the base has them
        for q, cell in enumerate(row):
            if cell and not same(base_cells[d][q], cell):
                cell["changed"] = True
            if cell and cell["index"] >= weeks.MAKEUP_BASE:
                cell["makeup"] = True
            if cell and weeks.SUB in cell["course_id"]:   # same place, another teacher: the group's class still happens
                cell["substitute"] = True
                cell["changed"] = True
                cell["sub_for"] = S.problem.teachers[S.problem.courses[cell["course_id"].split(weeks.SUB)[0]].teacher_id].name
    gone = []
    for d, row in enumerate(base_cells):   # a block of the base that this week does not have in that place any more
        for q, cell in enumerate(row):
            if cell and not (same(out["cells"][d][q], cell) and (view != "teacher" or out["cells"][d][q]["course_id"] == cell["course_id"])):
                gone.append({"day": d, "start": q, "subject": cell["subject"], "length": cell["length"]})
    out.update({"week": mon, "label": weeks.week_label(mon), "stale": stale, "removed": gone,
                "changes": [{**x, "text": weeks.describe(S.problem, x), "applied": ok[x["id"]]["ok"], "errors": ok[x["id"]]["errors"]} for x in mine]})
    return out


@app.get("/api/week/options")
async def week_options(week: str, course_id: str, index: int, _: dict = Depends(admin)):
    r = _need_run()
    try:
        mon = weeks.monday_of(week)
    except weeks.WeekError as e:
        raise HTTPException(422, str(e))
    items, _stale = _week_items_now(r)
    mine = [x for x in items if x["week"] == mon]
    eff, _rep = weeks.effective(S.problem, r.placements, mine)
    pl = editing.find_unit(eff, course_id, index)
    if pl is None:
        raise HTTPException(404, "ไม่พบบล็อกนี้ในสัปดาห์นี้")
    return {"slots": weeks.move_options(weeks.week_problem(S.problem, mine), eff, pl), "length": pl.length}


@app.get("/api/week/substitute-options")
async def week_substitute_options(week: str, course_id: str, index: int, _: dict = Depends(admin)):
    """Teachers the data allows to take this block this week, free ones first (lightest day, then lightest week)."""
    r = _need_run()
    items, _stale = _week_items_now(r)
    try:
        return weeks.substitute_options(S.problem, r.placements, items, week, course_id, index)
    except weeks.WeekError as e:
        raise HTTPException(422, str(e))


@app.get("/api/week/owed")
async def week_owed(_: dict = Depends(user)):
    """คาบค้างสอน: blocks cancelled in some week that have not been made up yet."""
    r = _need_run()
    items, _stale = _week_items_now(r)
    return {"owed": weeks.owed(S.problem, r.placements, items),
            "made_up": sum(1 for x in items if x.get("kind") == "makeup")}


@app.get("/api/week/makeup-options")
async def week_makeup_options(week: str, of: str, _: dict = Depends(admin)):
    """Where a cancelled block can be made up in `week` without a clash: [[day, start, room]]."""
    r = _need_run()
    items, _stale = _week_items_now(r)
    try:
        return {"slots": weeks.makeup_options(S.problem, r.placements, items, week, of)}
    except weeks.WeekError as e:
        raise HTTPException(422, str(e))


@app.post("/api/week/change")
async def week_change(request: Request, _: dict = Depends(admin)):
    """Move / swap / cancel a block for ONE week. It must fit the same hard rules as a manual edit; if it does not, nothing is stored."""
    _refuse_if_stopped("แก้ตารางรายสัปดาห์")
    body = await _json(request)
    with S.lock:
        r = _need_run()
        items, _stale = _week_items_now(r)
        try:
            item = weeks.clean_item(S.problem, body, r.placements, items)
            weeks.add_change(S.problem, r.placements, items, item)
        except weeks.WeekError as e:
            return JSONResponse({"ok": False, "errors": str(e).split("; ")}, status_code=200)
        if S.week_run != r.id:
            S.week_items, S.week_run = [], r.id   # the old ones described a timetable that is gone
        S.week_items.append(item)
        S.week_items[:] = S.week_items[-2000:]
    save_state()
    return {"ok": True, "id": item["id"], "text": weeks.describe(S.problem, item), "week": item["week"]}


@app.delete("/api/week/change/{change_id}")
async def week_change_delete(change_id: str, _: dict = Depends(admin)):
    _refuse_if_stopped("แก้ตารางรายสัปดาห์")
    with S.lock:
        _need_run()
        if any(x.get("kind") == "makeup" and x.get("of") == change_id for x in S.week_items):
            raise HTTPException(409, "คาบนี้ลงชดเชยไว้แล้ว ลบการชดเชยก่อน แล้วจึงลบการยกเลิกได้")
        before = len(S.week_items)
        S.week_items[:] = [x for x in S.week_items if x["id"] != change_id]
        if len(S.week_items) == before:
            raise HTTPException(404, "ไม่พบรายการนี้")
    save_state()
    return {"ok": True}


@app.get("/api/dashboard")
async def dashboard(view: str = "group", id: str = "", day: int = -1, _: dict = Depends(user)):
    """One teacher's or one group's week in numbers (the home page of a teacher / student, and the panel above the timetable)."""
    r = _need_run()
    if view not in ("group", "teacher"):
        raise HTTPException(400, "ภาพรวมมีเฉพาะกลุ่มเรียนและครู")
    if id not in {e["id"] for e in views.entities(S.problem, view)}:
        raise HTTPException(404, "ไม่พบรายการนี้")
    return views.dashboard(S.problem, r.placements, view, id, day)


@app.get("/api/dashboard/college")
async def dashboard_college(_: dict = Depends(user)):
    """The dashboard at the top of the summary page (the whole college, from the timetable that is on show)."""
    if not S.problem:
        raise HTTPException(404, "ยังไม่มีข้อมูลวิทยาลัย")
    r = S.current_run()
    if not r:   # data but no timetable yet: the dashboard shows what the data alone says (periods to place, each teacher's load against time)
        d = views.college_dash(S.problem, [], None)
        d["no_run"] = True
        return d
    rub = _rubric(r)
    return views.college_dash(S.problem, list(r.placements), (rub.get("summary") or None))


@app.get("/api/search")
async def search(q: str = "", _: dict = Depends(user)):
    r = _need_run()
    q = q.strip().lower()
    plain = re.sub(r"[\s\-_./]", "", q)
    plain = plain if len(plain) >= 4 and re.search(r"\d", plain) else ""   # "302892003" = 30289-2003
    out = []
    for row in views.flat_rows(S.problem, r.placements):
        code = S.problem.courses[row[4]].code   # the id of a course may be the code of its section: people search by the subject's code
        if not q or any(q in str(c).lower() for c in (*row, code)) or plain and plain in re.sub(r"[\s\-_./]", "", f"{code}".lower()):
            out.append({**dict(zip(views.FLAT_HEADERS, row)), "รหัสวิชา": code or row[4]})
        if len(out) >= 200:
            break
    return out


def _rubric(r) -> dict:
    """The competition score sheet checked on this timetable (never allowed to break the report)."""
    try:
        items = rubric.evaluate_for(S.problem, list(r.placements), r.verification, r.metrics, S.sources, S.conditions)
        return {"items": items, "summary": rubric.summary(items)}
    except Exception:
        return {"items": [], "summary": None}


def _shortfall(r) -> list:
    """Subjects that do not have all their periods in the timetable, whole-missing ones first: what the summary names in its first line."""
    got: dict = {}
    for pl in r.placements:
        got[pl.course_id] = got.get(pl.course_id, 0) + pl.length
    out = []
    for c in S.problem.courses.values():
        n = got.get(c.id, 0)
        if n < c.periods:
            g = S.problem.groups.get(c.group_id)
            out.append({"course_id": c.id, "subject": c.subject or c.code or c.id, "code": c.code, "group": g.name if g else c.group_id,
                        "periods": c.periods, "placed": n, "missing": c.periods - n})
    out.sort(key=lambda x: (x["placed"] > 0, -x["missing"], x["group"], x["subject"]))
    return out


# ---------------------------------------------------------------- options when the timetable is incomplete (drafts)
def _draft_sig() -> tuple:
    """What a draft was made from: the data object, the conditions and the timetable on show. A change to any of them makes the draft stale."""
    return (id(S.problem), tuple(c.get("id") for c in S.conditions), S.current)


@app.get("/api/shortfall/options")
async def shortfall_options(_: dict = Depends(admin)):
    """Why the timetable is incomplete, proved from the data only, and the choices the administrator has. Changes nothing."""
    r = _need_run()
    rep = sf.options_report(S.problem, r.placements)
    rep["conditions"] = len(S.conditions)
    return rep


@app.post("/api/shortfall/draft")
async def shortfall_draft(request: Request, _: dict = Depends(admin)):
    """Try one of the options on a COPY of the data (every condition kept) and keep the result as a draft beside the main timetable."""
    import copy
    body = await _json(request)
    if not S.problem:
        raise HTTPException(400, "ยังไม่ได้นำเข้าข้อมูล")
    _need_run()
    _refuse_if_stopped("จัดตาราง")
    if _job_running():
        raise HTTPException(409, "กำลังจัดตารางอยู่ รอให้เสร็จ (หรือกดยกเลิก) ก่อน")
    work = copy.deepcopy(S.problem)
    conds = copy.deepcopy(S.conditions)
    retry = bool(body.get("retry"))
    if retry:
        option = {"text": "จัดใหม่ด้วยข้อมูลเดิมและเวลาที่นานขึ้น (ไม่แก้ข้อมูล)", "retry": True}
    else:
        act = {"action": "course_teacher", "course_ids": body.get("course_ids") or [], "teacher": body.get("teacher"), "grant": bool(body.get("grant"))}
        clean, err = conditions_mod.validate(work, act)
        if not clean:
            raise HTTPException(422, err)
        if clean["grant"] and not body.get("confirm"):
            raise HTTPException(422, "ครูคนนี้ยังไม่มีสิทธิ์สอนวิชานี้ในข้อมูล ต้องยืนยันก่อนว่าจะมอบหมายให้ครูคนนี้สอน")
        recs, _skipped = conditions_mod.apply_conditions(work, [clean], conds)
        if not recs:
            raise HTTPException(422, "วิชานี้เป็นของครูคนนี้อยู่แล้ว")
        option = {"text": recs[0]["text"], "grant": clean["grant"], "course_ids": clean["course_ids"], "teacher": clean["teacher"]}
    draft_id = uuid.uuid4().hex[:8]
    draft = {"id": draft_id, "problem": work, "conditions": conds, "option": option, "base": S.problem, "sig": _draft_sig(), "run": None, "summary": None}
    tl = adm.clamp_limit(None, auto_time_limit(work, "normal") * (2 if retry else 1))
    with S.lock:
        S.drafts[draft_id] = draft
        while len(S.drafts) > 3:
            S.drafts.pop(next(iter(S.drafts)))
    try:
        # a fresh solve, not "keep the old blocks": with the old blocks held in place the solver did not use the room the change made
        job_id = _start_job("cpsat", 7 if retry else 42, tl, False, draft=draft)
    except HTTPException:
        S.drafts.pop(draft_id, None)
        raise
    return {"job_id": job_id, "draft_id": draft_id, "option": option}


@app.get("/api/shortfall/draft/{draft_id}")
async def shortfall_draft_get(draft_id: str, _: dict = Depends(admin)):
    d = S.drafts.get(draft_id)
    if not d:
        raise HTTPException(404, "ไม่พบฉบับร่างนี้ (อาจถูกทิ้งหรือข้อมูลเปลี่ยนไปแล้ว)")
    if d["run"] is None:
        return {"id": draft_id, "ready": False, "option": d["option"]}
    if d["sig"] != _draft_sig():
        return {"id": draft_id, "ready": True, "stale": True, "option": d["option"]}
    if d["summary"] is None:
        d["summary"] = sf.compare(S.problem, S.current_run(), d["problem"], d["run"], d["conditions"], list(S.sources), list(S.conditions))
    return {"id": draft_id, "ready": True, "stale": False, "option": d["option"], "summary": d["summary"]}


@app.post("/api/shortfall/apply")
async def shortfall_apply(request: Request, _: dict = Depends(admin)):
    """The only place a draft becomes the main timetable: the administrator pressed "use this one"."""
    body = await _json(request)
    with S.lock:
        d = S.drafts.get(str(body.get("draft_id", "")))
        if not d or d["run"] is None:
            raise HTTPException(404, "ไม่พบฉบับร่างนี้ หรือยังจัดไม่เสร็จ")
        if _job_running():
            raise HTTPException(409, "กำลังจัดตารางอยู่ รอให้เสร็จก่อน")
        if d["sig"] != _draft_sig():
            raise HTTPException(409, "ข้อมูลหรือตารางหลักเปลี่ยนไปหลังจากสร้างฉบับร่างนี้ กรุณาลองจัดใหม่")
        if d.get("live"):   # a what-if from the live chat: it may carry changed files, and it can be taken back like any chat order
            _live_remember(d["option"]["text"])
            _live_files(d["live"])
        else:
            S.chat_undo.clear()   # the states kept for the chat's undo describe another line of changes
        S.problem = d["problem"]
        S.conditions = d["conditions"]
        S.runs[d["run"].id] = d["run"]
        S.current = d["run"].id
        while len(S.runs) > 10:
            S.runs.pop(next(iter(S.runs)))
        S.undo.clear()
        S.drafts.clear()
    _refresh_findings()
    save_state()
    return {"ok": True, "run_id": S.current, "conditions": S.conditions}


@app.delete("/api/shortfall/draft/{draft_id}")
async def shortfall_draft_drop(draft_id: str, _: dict = Depends(admin)):
    S.drafts.pop(draft_id, None)
    return {"ok": True}


@app.get("/api/report")
async def report(_: dict = Depends(user)):
    r = _need_run()
    return {"run": {"id": r.id, "method": r.method, "seed": r.seed, "seconds": r.seconds, "params": r.params},
            "verification": r.verification, "metrics": r.metrics, "comparison": r.comparison,
            "unplaced": r.unplaced, "trace": r.trace, "shortfall": _shortfall(r),
            "rubric": _rubric(r),
            "perf": {"seconds": r.seconds, "blocks": len(r.placements), "runs": S.stats["runs"], "errors": S.stats["errors"],
                     "recent_seconds": S.stats["seconds"]}}


@app.get("/api/student/{student_id}")
async def student(student_id: str, u: dict = Depends(user)):
    r = _need_run()
    if u["role"] == "student" and student_id.strip() != privacy.own_student(S.problem, _account(u)):
        raise HTTPException(403, "บัญชีนักศึกษาดูได้เฉพาะตารางของตนเอง ถ้ารหัสนักศึกษาในบัญชีไม่ถูกต้อง ติดต่อผู้ดูแลระบบ")
    s = S.problem.students.get(student_id.strip())
    if not s:
        raise HTTPException(404, "ไม่พบรหัสนักเรียนนี้")
    mine, extra = S.problem.student_courses(s.id)
    g = views.grid(S.problem, r.placements, "group", s.group_id, only=mine if extra else None)
    return {"student": {"id": s.id, "name": s.name}, "group": S.problem.groups[s.group_id].name, "grid": g,
            "extra": [f"{S.problem.courses[c].subject} (เรียนกับ {S.problem.groups[S.problem.courses[c].group_id].name})" for c in extra]}


# ---------------------------------------------------------------- who am I (teacher / student accounts)
IDENT: dict = {}   # (username, login time, college id) -> the person this login chose; one choice per login, kept on the server (the session cookie is rewritten by concurrent responses)


def _ident_key(u: dict):
    return (u.get("username"), u.get("at"), S.college_id)


def _ident_get(u: dict):
    for k in [k for k in IDENT if adm.session_expired(k[1])]:   # logins that ran out
        IDENT.pop(k, None)
    return IDENT.get(_ident_key(u))


def _people(u: dict) -> tuple[str, list]:
    """What an account of this role picks itself from: a teacher picks a teacher; a student picks a student (or, when the files list
    no students, a learning group)."""
    p, role = S.problem, u["role"]
    if not p:
        return ("teacher" if role == "teacher" else "student"), []
    if role == "teacher":
        return "teacher", [{"id": t.id, "name": t.name, "note": t.dept or t.role or ""} for t in p.teachers.values()]
    own = privacy.own_student(p, _account(u))   # a student is offered their own record only; without one, a class (no names)
    if own:
        s = p.students[own]
        return "student", [{"id": s.id, "name": s.name, "note": p.groups[s.group_id].name if s.group_id in p.groups else "", "group_id": s.group_id}]
    return "group", [{"id": g.id, "name": g.name, "note": f"{g.size} คน" if g.size else "", "group_id": g.id} for g in p.groups.values()]


def _person(u: dict, pid: str):
    kind, items = _people(u)
    for it in items:
        if str(it["id"]) == str(pid):
            return {"kind": kind, **it}
    return None


@app.get("/api/identity")
async def identity_get(u: dict = Depends(user)):
    if u["role"] == "admin":
        return {"applies": False, "chosen": None}
    kind, items = _people(u)
    return {"applies": bool(S.problem), "kind": kind, "count": len(items), "chosen": _ident_get(u), "college": S.college_id}


@app.get("/api/people")
async def people_get(u: dict = Depends(user)):
    if u["role"] == "admin":
        raise HTTPException(403, "บัญชีผู้ดูแลไม่ต้องเลือกชื่อ")
    kind, items = _people(u)
    return {"kind": kind, "items": items, "chosen": _ident_get(u)}


@app.post("/api/identity")
async def identity_set(request: Request, u: dict = Depends(user)):
    if u["role"] == "admin":
        raise HTTPException(403, "บัญชีผู้ดูแลไม่ต้องเลือกชื่อ")
    if S.college_id is None or not S.problem:
        raise HTTPException(409, "ยังไม่ได้เปิดวิทยาลัยที่มีข้อมูล")
    cur = _ident_get(u)
    if cur:
        raise HTTPException(409, f"คุณเลือกเป็น {cur['name']} แล้ว ถ้าจะเปลี่ยน ต้องออกจากระบบแล้วเข้าใหม่")
    body = await _json(request)
    who = _person(u, str(body.get("id", "")))
    if not who:
        raise HTTPException(404, "ไม่พบชื่อนี้ในวิทยาลัย")
    IDENT[_ident_key(u)] = who
    return {"chosen": who}


@app.get("/api/profile")
async def profile_get(u: dict = Depends(user)):
    """The profile of the person this login chose: who they are and what their week looks like."""
    me_ = _ident_get(u) if u["role"] != "admin" else None
    if not me_ or not S.problem:
        raise HTTPException(404, "ยังไม่ได้เลือกชื่อ")
    p, r = S.problem, S.current_run()
    placed = list(r.placements) if r else []
    college = (store.get(S.college_id) or {}).get("name", "") if S.college_id is not None else ""
    out: dict = {"kind": me_["kind"], "id": me_["id"], "name": me_["name"], "college": college, "has_schedule": bool(r), "rows": [], "courses": []}
    if me_["kind"] == "teacher":
        t = p.teachers.get(me_["id"])
        if not t:
            raise HTTPException(404, "ไม่พบครูคนนี้แล้ว")
        mine = [c for c in p.courses.values() if c.teacher_id == t.id]
        slots = [(pl.day, pl.start + i) for pl in placed if p.courses[pl.course_id].teacher_id == t.id for i in range(pl.length)]
        out["rows"] = [("ตำแหน่ง", "ครู" + (f" ({t.role})" if t.role else "")), ("ภาควิชา/แผนก", t.dept or "–"), ("วุฒิ", t.qualification or "–"), ("หน้าที่พิเศษ", t.duty or "–"),
                       ("วิชาที่สอน", f"{len(mine)} วิชา"), ("กลุ่มเรียนที่สอน", f"{len({c.group_id for c in mine})} กลุ่ม"),
                       ("คาบสอนต่อสัปดาห์", f"{sum(c.periods for c in mine)} คาบ"), ("วันที่สอน", f"{len({d for d, _ in slots})} วัน" if slots else "ยังไม่มีตาราง")]
        adv = [g.name for g in p.groups.values() if t.id in g.advisors]
        if adv:
            out["rows"].append(("ครูที่ปรึกษา", ", ".join(adv)))
        out["courses"] = [{"code": c.code or c.id, "subject": c.subject, "group": p.groups[c.group_id].name if c.group_id in p.groups else "", "periods": c.periods} for c in mine]
    else:
        gid = me_["id"] if me_["kind"] == "group" else (p.students.get(me_["id"]).group_id if p.students.get(me_["id"]) else "")
        g = p.groups.get(gid)
        if not g:
            raise HTTPException(404, "ไม่พบกลุ่มเรียนแล้ว")
        mine = [c for c in p.courses.values() if c.group_id == g.id]
        extra = []
        if me_["kind"] == "student":
            attends, extra = p.student_courses(me_["id"])
            mine += [p.courses[c] for c in extra]
            if extra and r:
                out["grid"] = views.grid(p, placed, "group", g.id, only=attends)
        adv = [p.teachers[a].name for a in g.advisors if a in p.teachers] or ([g.advisor_text] if g.advisor_text else [])
        out["rows"] = ([("รหัสนักเรียน", me_["id"])] if me_["kind"] == "student" else []) + [("กลุ่มเรียน", g.name), ("จำนวนนักเรียนในกลุ่ม", f"{g.size} คน" if g.size else "–"),
                       ("ครูที่ปรึกษา", ", ".join(adv) or "–"), ("วิชาที่เรียน", f"{len(mine)} วิชา"), ("คาบเรียนต่อสัปดาห์", f"{sum(c.periods for c in mine)} คาบ")]
        out["group_id"] = g.id
        out["courses"] = [{"code": c.code or c.id, "subject": c.subject, "teacher": p.teachers[c.teacher_id].name if c.teacher_id in p.teachers else "", "periods": c.periods} for c in mine]
    out["rows"] = [list(x) for x in out["rows"]]
    return out


DEFAULT_LOGO = BASE / "assets" / "default_logo.png"   # used by a college that did not upload its own
LOGO_DIR = DATA_DIR / "logos"


def _logo_path() -> Optional[str]:
    """This college's own logo (kept in the database, written to a file for the drawing code), else the default one."""
    cid = S.college_id
    data = store.get_logo(cid) if cid is not None else None
    if data:
        LOGO_DIR.mkdir(parents=True, exist_ok=True)
        p = LOGO_DIR / f"{cid}-{hashlib.md5(data).hexdigest()[:10]}.png"
        if not p.exists():
            for old in LOGO_DIR.glob(f"{cid}-*.png"):
                old.unlink(missing_ok=True)
            p.write_bytes(data)
        return str(p)
    known = college_logos.find(S.college_name or "") if S.college_id is not None else None   # the logo the system holds for this college's name
    if known:
        return str(known)
    return str(DEFAULT_LOGO) if DEFAULT_LOGO.exists() else None


def _logo_kind() -> str:
    cid = S.college_id
    if cid is not None and store.get_logo(cid):
        return "custom"
    if cid is not None and college_logos.find(S.college_name or ""):
        return "matched"
    return "default" if DEFAULT_LOGO.exists() else "none"

META_FIELDS = ("college", "term", "year", "table_no", "date_from", "date_to",
               "sign1_name", "sign1_title", "sign2_name", "sign2_title", "sign3_name", "sign3_title", "sign4_name", "sign4_title")


FIXED_TERM = {"term": "2", "year": "2569"}   # until the files or the administrator say otherwise, the printed forms are for semester 2 of 2569


def _report_meta() -> dict:
    """Header of the printed form: what the files' settings table said, then what the admin typed."""
    named = {"college": S.college_name} if S.college_name and not store.is_auto_name(S.college_name) else {}   # the college's name is the form's default
    return {**FIXED_TERM, **named, **(S.problem.meta if S.problem else {}), **S.report_meta}


@app.get("/api/report/meta")
async def report_meta_get(_: dict = Depends(user)):
    return {"meta": _report_meta(), "fields": list(META_FIELDS), "logo": _logo_kind(), "font": fontsel.active().label, "env_college": os.environ.get("TT_COLLEGE_NAME", "")}


@app.put("/api/report/meta")
async def report_meta_put(request: Request, _: dict = Depends(admin)):
    body = await _json(request)
    if not isinstance(body, dict):
        raise HTTPException(400, "ข้อมูลไม่ถูกต้อง")
    with S.lock:
        for k in META_FIELDS:
            if k in body:
                v = str(body[k] or "").strip()[:120]
                if v:
                    S.report_meta[k] = v
                else:
                    S.report_meta.pop(k, None)
    save_state()
    return {"meta": _report_meta()}


@app.post("/api/report/logo")
async def report_logo(file: UploadFile = File(...), _: dict = Depends(admin)):
    data = await file.read()
    if len(data) > 1_000_000:
        raise HTTPException(413, "รูปใหญ่เกิน 1 MB")
    if not (data.startswith(b"\x89PNG\r\n\x1a\n") or data[:3] == b"\xff\xd8\xff"):
        raise HTTPException(422, "ใช้ได้เฉพาะไฟล์ภาพ PNG หรือ JPG")
    if S.college_id is None:
        raise HTTPException(409, "ยังไม่ได้เลือกวิทยาลัย")
    store.set_logo(S.college_id, data)
    return {"logo": "custom"}


@app.delete("/api/report/logo")
async def report_logo_delete(_: dict = Depends(admin)):
    if S.college_id is not None:
        store.set_logo(S.college_id, None)   # back to the default logo
    return {"logo": _logo_kind()}


@app.get("/api/export/official/preview")
async def export_official_preview(limit: int = 400, _: dict = Depends(user)):
    """What output.csv holds, to read on screen before downloading it, with the checks the organisers will make on it."""
    import csv as _csv
    r = _need_run()
    p = S.problem
    if p.source_format != "official":
        raise HTTPException(404, "output.csv มีเฉพาะข้อมูลที่นำเข้าเป็นชุด 7 ไฟล์ CSV มาตรฐาน")
    try:
        text = official.to_output_csv(p, r.placements).decode("utf-8")
    except ValueError as e:
        raise HTTPException(422, str(e))
    rows = list(_csv.reader(io.StringIO(text)))
    head, body = rows[0], rows[1:]
    demand = sum(c.periods for c in p.courses.values() if c.id not in p.joint_followers())   # a class one teacher gives to a pair together is one row
    # columns: group_id(0), day(1), period(2), subject_id(3), teacher_id(4), room_id(5) -- the organisers' 6, no timeslot_id
    keys = [(x[0], x[1], x[2]) for x in body]
    # one class taught to two groups together (a joint class) is two rows with the same time, teacher, room and subject: that is one class, not a clash
    teacher_slots = [(t, ts) for t, ts, _s, _r in {(x[4], (x[1], x[2]), x[3], x[5]) for x in body}]
    room_slots = [(rm, ts) for rm, ts, _s, _t in {(x[5], (x[1], x[2]), x[3], x[4]) for x in body}]
    shared = len(body) - len({(x[1], x[2], x[3], x[4], x[5]) for x in body})
    dup = lambda xs: len(xs) - len(set(xs))
    checks = [
        {"label": "อ่านข้อมูลนำเข้าได้ครบทุกแถว", "ok": not p.skipped,
         "detail": "ไม่มีแถวที่ถูกข้าม" if not p.skipped else f"ข้าม {len(p.skipped)} แถว ซึ่งไม่อยู่ในไฟล์นี้ เช่น {p.skipped[0]}"},
        {"label": "ครบทุกคาบตามที่ลงทะเบียน" if not p.skipped else "ครบทุกคาบของแถวที่อ่านได้", "ok": len(body) == demand, "detail": f"{len(body)} แถว จาก {demand} คาบที่ต้องมี" + ("" if len(body) == demand else f" · ขาด {demand - len(body)} คาบ ซึ่งไม่อยู่ในไฟล์")},
        {"label": "กลุ่มเรียนไม่ซ้อนคาบ", "ok": dup(keys) == 0, "detail": f"ซ้ำ {dup(keys)} แถว"},
        {"label": "ครูไม่ซ้อนคาบ", "ok": dup(teacher_slots) == 0, "detail": f"ซ้ำ {dup(teacher_slots)} แถว" + (f" (ไม่นับ {shared} แถวของวิชาเรียนรวมที่ครูสอนหลายกลุ่มพร้อมกัน)" if shared else "")},
        {"label": "ห้องไม่ซ้อนคาบ", "ok": dup(room_slots) == 0, "detail": f"ซ้ำ {dup(room_slots)} แถว"},
        {"label": "รหัสครูและห้องมีในไฟล์นำเข้า", "ok": all(x[4] in p.teachers and x[5] in p.rooms for x in body),
         "detail": "ทุกรหัสอ้างถึงข้อมูลที่มีอยู่" if all(x[4] in p.teachers and x[5] in p.rooms for x in body) else "พบรหัสที่ไม่มีในไฟล์นำเข้า"},
    ]
    return {"header": head, "rows": body[:max(1, min(2000, limit))], "total": len(body), "demand": demand, "checks": checks,
            "all_ok": all(c["ok"] for c in checks), "filename": "output.csv"}


@app.get("/api/export/{fmt}")
async def export(fmt: str, view: str = "group", id: str = "", style: str = "form", week: str = "", _: dict = Depends(user)):
    r = _need_run()
    p = S.problem
    placements, meta, tag = r.placements, None, ""
    if week:   # ONE week of its own: the base with that week's changes (same rules as the page), dates of that week in the header
        if fmt == "official":
            raise HTTPException(400, "ไฟล์ output.csv ส่งได้เฉพาะตารางหลัก (กลับไปที่ “ตารางหลัก” แล้วโหลดใหม่)")
        try:
            mon = weeks.monday_of(week)
        except weeks.WeekError as e:
            raise HTTPException(422, str(e))
        items, _stale = _week_items_now(r)
        mine = [x for x in items if x["week"] == mon]
        placements, _rep = weeks.effective(p, r.placements, mine)
        p = weeks.week_problem(p, mine)   # the printed week names the substitute teacher
        meta = {**_report_meta(), **dict(zip(("date_from", "date_to"), weeks.week_dates(mon)))}
        tag = "_week-" + mon
    if fmt == "csv":
        return Response(views.to_csv(p, placements), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="timetable{tag}.csv"'})
    if fmt == "xlsx" and style == "form":   # the college's own spreadsheet form: one sheet per teacher / class / room
        if view not in views.VIEWS:
            raise HTTPException(400)
        return Response(report_xlsx.build(p, placements, view, id or None, meta or _report_meta(), _logo_path()),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="timetable_{view}_form{tag}.xlsx"'})
    if fmt == "xlsx":
        return Response(views.to_xlsx(p, placements),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="timetable{tag}.xlsx"'})
    if fmt == "sections":  # the sections workbook's result file (one row per block)
        if p.source_format != "sections":
            raise HTTPException(404, "ไฟล์นี้มีเฉพาะข้อมูลแบบตอนเรียน")
        return Response(sections.rows_csv(p, r.placements), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="timetable_result.csv"'})
    if fmt == "official":  # the organisers' output.csv (one row per group per period)
        return Response(official.to_output_csv(p, r.placements), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="output.csv"'})
    if fmt == "pdf":
        if view not in views.VIEWS:
            raise HTTPException(400)
        if style == "simple":   # the plain grid; the default is the college's printed form
            data = views.to_pdf(p, placements, view, id or None)
        else:
            data = report_pdf.build(p, placements, view, id or None, meta or _report_meta(), _logo_path())
        return Response(data, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="timetable_{view}{tag}.pdf"'})
    raise HTTPException(404)


@app.get("/api/guide")
async def guide_images(_: dict = Depends(user)):
    """Picture guide slides: every image in app/static/guide, in natural file-name order (guide-1, guide-2, ... guide-10)."""
    import re
    d = STATIC / "guide"
    files = [p for p in d.glob("*") if p.suffix.lower() in (".webp", ".png", ".jpg", ".jpeg", ".gif", ".svg")] if d.is_dir() else []
    files.sort(key=lambda p: [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", p.name)])
    return [{"src": f"/static/guide/{p.name}?v={int(p.stat().st_mtime)}"} for p in files]


@app.get("/api/loginhint")
async def login_hint():
    """Public: which published default accounts the login page may show (none once real passwords are set)."""
    return {"accounts": security.default_accounts()}


# ---------------------------------------------------------------- administrator: what the system is doing, and its settings
def _running_jobs() -> list[dict]:
    now = time.time()
    out = []
    for ws in list(WORKSPACES.values()):
        for j in list(ws.jobs.values()):
            if j["status"] == "running":
                out.append({"id": j["id"], "college_id": ws.college_id, "college": ws.college_name, "method": j.get("method", ""),
                            "started": j["started"], "elapsed": round(now - j["started"], 1), "limit": j.get("limit"),
                            "cancelling": bool(j["cancel"].is_set())})
    return sorted(out, key=lambda x: x["started"])


@app.get("/api/admin/status")
async def admin_status(_: dict = Depends(admin)):
    info = adm.system_info(DATA_DIR)
    llm = assistant.llm_info() if assistant.llm_configured() else {}
    return {"system": {**info, "colleges": len(store.list_colleges(with_data_only=False)), "loaded": len(WORKSPACES)},
            "checks": adm.health_checks(info, INSECURE, llm), "running": _running_jobs(),
            "history": store.job_log_list(100), "last24h": store.job_log_counts(time.time() - 86400)}


@app.get("/api/admin/audit")
async def admin_audit(limit: int = 200, college: Optional[int] = None, _: dict = Depends(admin)):
    return {"rows": store.audit_list(max(1, min(int(limit), 1000)), college)}


@app.get("/api/admin/snapshots")
async def admin_snapshots(_: dict = Depends(admin)):
    return {"snapshots": store.snapshot_list()}


@app.post("/api/admin/snapshots")
async def admin_snapshot_now(u: dict = Depends(admin)):
    try:
        name = store.snapshot("manual")
    except store.StoreError as e:
        raise HTTPException(503, str(e))
    _audit(u, "snapshot_manual", detail=name)
    return {"name": name}


@app.get("/api/admin/snapshots/{name}/colleges")
async def admin_snapshot_colleges(name: str, _: dict = Depends(admin)):
    try:
        return {"colleges": store.snapshot_colleges(name)}
    except store.StoreError as e:
        raise HTTPException(404, str(e))


@app.post("/api/admin/snapshots/{name}/restore-college")
async def admin_snapshot_restore(name: str, request: Request, u: dict = Depends(admin)):
    """Bring one college back from a safety copy as a NEW college "<name> (กู้คืน)"; nothing existing is touched."""
    body = await _json(request)
    try:
        old_id = int(body.get("college_id"))
    except (TypeError, ValueError):
        raise HTTPException(422, "ต้องระบุวิทยาลัยที่จะกู้คืน")
    try:
        got = store.restore_college(name, old_id)
    except store.StoreError as e:
        raise HTTPException(404 if "ไม่พบ" in str(e) else 422, str(e))
    _audit(u, "college_restore", got["id"], got["name"], f"จากไฟล์ {name}")
    return got


@app.post("/api/admin/jobs/{job_id}/cancel")
async def admin_cancel_job(job_id: str, _: dict = Depends(admin)):
    ws = JOB_WS.get(job_id)
    job = ws.jobs.get(job_id) if ws else None
    if job is None or job["status"] != "running":
        raise HTTPException(404, "ไม่พบงานนี้ หรืองานนี้เสร็จไปแล้ว")
    job["cancel"].set()
    return {"ok": True, "college": ws.college_name}


@app.get("/api/admin/settings")
async def admin_settings(_: dict = Depends(admin)):
    cfg = assistant.llm_info() if assistant.llm_configured() else {}
    return {"settings": adm.listing(), "groups": [{"id": g, "label": l} for g, l in adm.GROUPS],
            "llm": {"configured": bool(cfg), "provider": cfg.get("provider", ""), "model": cfg.get("model", "")}}


@app.put("/api/admin/settings")
async def admin_settings_put(request: Request, u: dict = Depends(admin)):
    body = await _json(request)
    changes = body.get("settings") if isinstance(body.get("settings"), dict) else None
    if not changes:
        raise HTTPException(400, "ไม่มีค่าที่ต้องการเปลี่ยน")
    try:
        adm.save(changes, u.get("username", ""))
    except ValueError as e:
        raise HTTPException(422, str(e))
    return await admin_settings(u)


@app.get("/healthz")
async def healthz():
    return {"ok": True}


# ---------------------------------------------------------------- static UI
STATIC = BASE / "static"
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
async def index():
    """Serve the page with a version on app.css/app.js so a browser never mixes a new page with old cached scripts."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    for name in ("app.css", "app.js"):
        ver = int((STATIC / name).stat().st_mtime)
        html = html.replace(f'/static/{name}"', f'/static/{name}?v={ver}"')
    return Response(html, media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-cache"})


# ---------------------------------------------------------------- administrator: accounts
def _user_view(r: dict) -> dict:
    return {**{k: r[k] for k in ("id", "username", "display_name", "role", "active", "scope", "colleges", "created", "created_by", "last_login", "last_ip",
                                  "status", "ref_id", "requested", "must_change", "affiliation", "consent_at", "delete_requested")},
            "role_th": users.ROLE_TH.get(r["role"], r["role"])}


@app.get("/api/admin/users")
async def admin_users(u: dict = Depends(admin)):
    """Every account: the built-in ones (read-only, their passwords live in the environment) and the ones made here; plus the colleges that can be granted."""
    builtin = [{"username": n, "role": a["role"], "role_th": users.ROLE_TH[a["role"]],
                "off": bool(adm.get("builtin_off")) and a["role"] != "admin"} for n, a in USERS.items()]
    return {"users": [_user_view(r) for r in store.user_list()], "builtin": builtin, "me": u.get("uid"),
            "colleges": [{"id": c["id"], "name": c["name"]} for c in store.list_colleges(with_data_only=False)]}


@app.post("/api/admin/users")
async def admin_users_create(request: Request, u: dict = Depends(admin)):
    body = await _json(request)
    try:
        row, shown = users.create(body.get("username"), body.get("display_name"), body.get("role", "teacher"), body.get("password"),
                                  body.get("scope", "all"), body.get("colleges") or [], USERS.keys(), u["username"], body.get("ref_id") or "")
    except users.UserError as e:
        raise HTTPException(422, str(e))
    return {"user": _user_view(row), "temp_password": shown}


@app.put("/api/admin/users/{uid}")
async def admin_users_update(uid: int, request: Request, u: dict = Depends(admin)):
    body = await _json(request)
    try:
        row = users.update(uid, body, u.get("uid"), USERS.keys())
    except users.UserError as e:
        raise HTTPException(422, str(e))
    return {"user": _user_view(row)}


@app.post("/api/admin/users/{uid}/reset")
async def admin_users_reset(uid: int, request: Request, _: dict = Depends(admin)):
    body = await _json(request)
    try:
        return {"temp_password": users.reset_password(uid, body.get("password"))}
    except users.UserError as e:
        raise HTTPException(422, str(e))


@app.delete("/api/admin/users/{uid}")
async def admin_users_delete(uid: int, u: dict = Depends(admin)):
    try:
        row = users.delete(uid, u.get("uid"))
    except users.UserError as e:
        raise HTTPException(422, str(e))
    return {"deleted": row["id"], "username": row["username"]}


@app.post("/api/me/password")
async def me_password(request: Request, u: dict = Depends(user)):
    """An account made on the administrator's page changes its own password (the built-in ones change theirs in the environment)."""
    if u.get("uid") is None:
        raise HTTPException(400, "บัญชีเริ่มต้นเปลี่ยนรหัสผ่านที่หน้าจอไม่ได้ ให้ตั้งใน environment (ดู DEPLOY.md)")
    body = await _json(request)
    try:
        users.change_password(u["uid"], str(body.get("current", "")), str(body.get("new", "")))
    except users.UserError as e:
        raise HTTPException(422, str(e))
    return {"ok": True}


# ---------------------------------------------------------------- sign-up (asked for here, approved by the administrator)
@app.get("/api/signup/info")
async def signup_info():
    """Public: is sign-up open. (The list of colleges to pick from is the national list in /static/colleges_th.json; nothing about the colleges in the system is told.)"""
    return {"open": bool(adm.get("signup_open")) and not adm.get("maintenance")}


@app.get("/api/privacy")
async def privacy_notice():
    return {"version": privacy.NOTICE_VERSION, "sections": [{"title": t, "text": x} for t, x in privacy.NOTICE]}


@app.get("/api/me/data")
async def my_data(u: dict = Depends(user)):
    """Everything the system holds about this account, as a file the owner can keep."""
    row = _account(u)
    out = {"exported": time.strftime("%Y-%m-%d %H:%M:%S"), "username": u["username"], "role": u["role"],
           "account": {k: row.get(k) for k in ("display_name", "ref_id", "affiliation", "status", "created", "created_by", "requested",
                                               "requested_ip", "last_login", "last_ip", "consent_at", "consent_version", "delete_requested")} if row else
                      {"note": "บัญชีเริ่มต้นของระบบ ไม่มีข้อมูลส่วนบุคคลเก็บในฐานข้อมูล"},
           "activity": [a for a in store.audit_list(5000) if a.get("actor") == u["username"]] if row else []}
    own = privacy.own_student(S.problem, row) if u["role"] == "student" else ""
    if own:
        s = S.problem.students[own]
        out["student"] = {"id": s.id, "name": s.name, "group": S.problem.groups[s.group_id].name if s.group_id in S.problem.groups else ""}
    return Response(json.dumps(out, ensure_ascii=False, indent=2), media_type="application/json; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="my_data.json"'})


@app.post("/api/me/delete-request")
async def delete_request(u: dict = Depends(user)):
    row = _account(u)
    if not row:
        raise HTTPException(409, "บัญชีเริ่มต้นของระบบลบจากที่นี่ไม่ได้ ติดต่อผู้ดูแลระบบ")
    if row["role"] == "admin":
        raise HTTPException(409, "บัญชีผู้ดูแลให้ผู้ดูแลคนอื่นลบจากหน้าผู้ใช้")
    store.user_update(row["id"], {"delete_requested": time.time()})
    users.invalidate()
    return {"ok": True, "message": "ส่งคำขอลบบัญชีแล้ว ผู้ดูแลระบบจะดำเนินการ"}


@app.post("/api/signup")
async def signup(request: Request):
    if not adm.get("signup_open"):
        raise HTTPException(403, "ขณะนี้ไม่เปิดรับสมัครสมาชิก")
    if adm.get("maintenance"):
        raise HTTPException(503, adm.get("maintenance_message") or "ระบบปิดปรับปรุงชั่วคราว")
    body = await _json(request)
    if body.get("consent") is not True:
        raise HTTPException(422, "กรุณาอ่านประกาศความเป็นส่วนตัว และกดยินยอมก่อนสมัคร")
    ip = request.client.host if request.client else "-"
    try:
        row = users.signup(body.get("username"), body.get("display_name"), body.get("ref_id"), body.get("role"), body.get("affiliation"),
                           str(body.get("password", "")), USERS.keys(), ip, adm.get("signup_max_pending"))
    except users.UserError as e:
        raise HTTPException(422, str(e))
    store.user_update(row["id"], {"consent_at": time.time(), "consent_version": privacy.NOTICE_VERSION})
    return {"ok": True, "username": row["username"], "message": "ส่งคำขอสมัครแล้ว กรุณารอผู้ดูแลระบบอนุมัติ จึงจะเข้าระบบได้"}


@app.post("/api/admin/users/{uid}/approve")
async def admin_users_approve(uid: int, request: Request, _: dict = Depends(admin)):
    body = await _json(request)
    try:
        row = users.approve(uid, body, USERS.keys())
    except users.UserError as e:
        raise HTTPException(422, str(e))
    return {"user": _user_view(row)}


@app.post("/api/admin/users/{uid}/reject")
async def admin_users_reject(uid: int, _: dict = Depends(admin)):
    try:
        row = users.reject(uid)
    except users.UserError as e:
        raise HTTPException(422, str(e))
    return {"user": _user_view(row)}
