"""The administrator's side: system status, the log of timetable jobs, and the settings that change how the system behaves."""
import os
import sys
import tempfile
import time

os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import pytest
from fastapi.testclient import TestClient

from app import admin as adm, assistant, official, store
from app.main import app


@pytest.fixture(autouse=True)
def clean_settings():
    store.settings_forget(list(adm.SPEC))
    adm.invalidate()
    adm.reset_login_failures()
    yield
    store.settings_forget(list(adm.SPEC))
    adm.invalidate()
    adm.reset_login_failures()


def _login(user="admin", pw="admin1234"):
    c = TestClient(app, raise_server_exceptions=False)
    r = c.post("/api/login", json={"username": user, "password": pw})
    return c, r


def _admin():
    c, r = _login()
    assert r.status_code == 200, r.text
    return c


def _college(c):
    files = [("files", (n, d, "text/csv")) for n, d in official.sample_files()]
    r = c.post("/api/auto/import", files=files, data={"start": "false"}, headers={"X-College-New": "adm-" + os.urandom(3).hex()})
    assert r.status_code == 200, r.text
    return {"X-College": r.headers["x-college"]}


def _wait(c, h, job, seconds=90):
    for _ in range(seconds):
        j = c.get(f"/api/jobs/{job}", headers=h).json()
        if j["status"] in ("done", "cancelled", "error"):
            return j
        time.sleep(1)
    raise AssertionError("job did not end")


def test_only_the_administrator_sees_the_admin_pages():
    t, r = _login("teacher", "teacher1234")
    assert r.status_code == 200
    for method, path in (("get", "/api/admin/status"), ("get", "/api/admin/settings"), ("put", "/api/admin/settings")):
        assert getattr(t, method)(path).status_code == 403, path
    anon = TestClient(app, raise_server_exceptions=False)
    assert anon.get("/api/admin/status").status_code == 401


def test_status_says_what_the_system_is_and_does():
    c = _admin()
    s = c.get("/api/admin/status").json()
    sysi = s["system"]
    assert sysi["db_mb"] >= 0 and sysi["uptime_s"] >= 0 and sysi["cpus"] >= 1 and "version" in sysi and sysi["python"]
    assert isinstance(s["checks"], list) and all({"ok", "text", "hint"} <= set(x) for x in s["checks"])
    assert any("พื้นที่ว่าง" in x["text"] for x in s["checks"]) and any("รหัสผ่าน" in x["text"] for x in s["checks"])
    assert isinstance(s["running"], list) and isinstance(s["history"], list) and isinstance(s["last24h"], dict)


def test_every_job_leaves_a_line_in_the_log_with_the_numbers():
    c = _admin()
    h = _college(c)
    g = c.post("/api/generate", headers=h, json={"method": "cpsat", "time_limit": 10, "ack": True})
    assert _wait(c, h, g.json()["job_id"])["status"] == "done"
    time.sleep(0.5)                                          # the log line is written when the thread ends
    row = next(x for x in c.get("/api/admin/status").json()["history"] if x["job"] == g.json()["job_id"])
    assert row["status"] == "done" and row["method"] == "cpsat" and row["college"].startswith("adm-")
    assert row["placed"] == row["demand"] and row["seconds"] > 0 and row["time_limit"] == 10


def test_the_administrator_can_stop_a_job_of_any_college():
    c = _admin()
    r = c.get("/api/auto/sample/large", params={"start": "false"}, headers={"X-College-New": "adm-big-" + os.urandom(3).hex()})
    assert r.status_code == 200, r.text
    h = {"X-College": r.headers["x-college"]}
    g = c.post("/api/generate", headers=h, json={"method": "cpsat", "time_limit": 120, "ack": True})
    job = g.json()["job_id"]
    time.sleep(1.5)
    running = c.get("/api/admin/status").json()["running"]
    assert any(x["id"] == job for x in running)
    assert c.post(f"/api/admin/jobs/{job}/cancel").status_code == 200
    j = _wait(c, h, job, 30)
    assert j["status"] == "cancelled"
    assert c.post("/api/admin/jobs/nothere/cancel").status_code == 404
    time.sleep(0.5)
    assert any(x["job"] == job and x["status"] == "cancelled" for x in c.get("/api/admin/status").json()["history"])


# ---------------------------------------------------------------- settings
def _set(c, **kw):
    return c.put("/api/admin/settings", json={"settings": kw})


def test_settings_list_has_defaults_and_changes_are_remembered_with_who_and_when():
    c = _admin()
    s = {x["key"]: x for x in c.get("/api/admin/settings").json()["settings"]}
    assert s["upload_max_mb"]["value"] == 25 and s["upload_max_mb"]["is_default"] and s["maintenance"]["value"] is False
    r = _set(c, upload_max_mb=40, login_max_failures="7")
    assert r.status_code == 200, r.text
    s = {x["key"]: x for x in r.json()["settings"]}
    assert s["upload_max_mb"]["value"] == 40 and not s["upload_max_mb"]["is_default"] and s["upload_max_mb"]["updated_by"] == "admin"
    assert s["login_max_failures"]["value"] == 7 and adm.get("upload_max_mb") == 40
    r = _set(c, upload_max_mb=None)                                                # back to the default
    assert {x["key"]: x for x in r.json()["settings"]}["upload_max_mb"]["is_default"]


def test_a_wrong_value_is_refused_with_a_sentence_and_nothing_is_saved():
    c = _admin()
    for kw, word in (({"upload_max_mb": 0}, "ระหว่าง"), ({"upload_max_mb": "abc"}, "จำนวนเต็ม"), ({"nonsense": 1}, "ไม่รู้จัก"), ({"maintenance": "maybe"}, "เปิด หรือ ปิด")):
        r = _set(c, **kw)
        assert r.status_code == 422 and word in r.json()["detail"], (kw, r.text)
    r = _set(c, upload_max_mb=30, session_hours=9999)                                # one bad value: none of them is saved
    assert r.status_code == 422 and adm.get("upload_max_mb") == 25
    assert c.put("/api/admin/settings", json={}).status_code == 400


def test_the_time_limit_follows_the_settings():
    c = _admin()
    h = _college(c)
    _set(c, time_limit_max=10)
    g = c.post("/api/generate", headers=h, json={"method": "greedy", "time_limit": 500, "ack": True})
    assert c.get(f"/api/jobs/{g.json()['job_id']}", headers=h).json()["limit"] == 10        # asked 500 s, the maximum is 10 s
    _wait(c, h, g.json()["job_id"])
    _set(c, time_limit_default=7)
    g = c.post("/api/generate", headers=h, json={"method": "greedy", "ack": True})
    assert c.get(f"/api/jobs/{g.json()['job_id']}", headers=h).json()["limit"] == 7         # nothing asked: the default
    _wait(c, h, g.json()["job_id"])
    assert adm.clamp_limit(None, 33) == 7 and adm.clamp_limit(4, 33) == 4 and adm.clamp_limit(None, 0) == 7


def test_an_upload_over_the_limit_is_refused_with_the_reason():
    c = _admin()
    _set(c, upload_max_mb=1)
    big = b"a,b\n" + (b"x" * 100 + b"\n") * 12000                                            # about 1.2 MB
    r = c.post("/api/auto/import", files=[("files", ("big.csv", big, "text/csv"))], data={"start": "false"}, headers={"X-College-New": "adm-big"})
    assert r.status_code == 413 and "1 MB" in r.json()["detail"]
    _set(c, upload_max_mb=None)
    assert c.post("/api/auto/import", files=[("files", ("big.csv", big, "text/csv"))], data={"start": "false"}, headers={"X-College-New": "adm-big2"}).status_code != 413


def test_too_many_wrong_passwords_lock_the_login_for_a_while():
    c = _admin()
    _set(c, login_max_failures=3, login_lock_minutes=5)
    for _ in range(3):
        assert _login("admin", "wrong")[1].status_code == 401
    r = _login("admin", "admin1234")[1]                                                       # even the right password waits
    assert r.status_code == 429 and "นาที" in r.json()["detail"]
    assert _login("teacher", "teacher1234")[1].status_code == 200                              # another user is not affected
    adm.reset_login_failures()
    assert _login("admin", "admin1234")[1].status_code == 200
    _set(c, login_max_failures=0)
    for _ in range(8):
        _login("admin", "wrong")
    assert _login("admin", "admin1234")[1].status_code == 200                                  # 0 = never lock


def test_the_session_ends_after_the_hours_set(monkeypatch):
    assert not adm.session_expired(time.time() - 3600) and adm.session_expired(time.time() - 13 * 3600)
    assert not adm.session_expired(None)                                                       # a session from before this setting existed
    c = _admin()
    assert c.get("/api/me").status_code == 200
    monkeypatch.setattr(adm, "session_expired", lambda at, now=None: True)
    r = c.get("/api/me")
    assert r.status_code == 401 and "หมดเวลา" in r.json()["detail"]


def test_maintenance_mode_keeps_everybody_but_the_administrator_out():
    c = _admin()
    t, tr = _login("teacher", "teacher1234")
    assert tr.status_code == 200 and t.get("/api/colleges").status_code == 200
    assert _set(c, maintenance=True, maintenance_message="กำลังสำรองข้อมูล").status_code == 200
    r = t.get("/api/colleges")
    assert r.status_code == 503 and r.json()["detail"] == "กำลังสำรองข้อมูล" and r.json()["code"] == "maintenance"
    assert t.get("/api/me").json()["maintenance"] == "กำลังสำรองข้อมูล"                        # the page can say it
    assert _login("teacher", "teacher1234")[1].status_code == 503
    assert c.get("/api/colleges").status_code == 200 and c.get("/api/admin/status").status_code == 200   # the administrator works as usual
    assert c.get("/api/me").json()["maintenance"] == ""
    assert _login("admin", "admin1234")[1].status_code == 200
    _set(c, maintenance=False)
    assert t.get("/api/colleges").status_code == 200 and _login("teacher", "teacher1234")[1].status_code == 200


def test_the_assistant_llm_can_be_switched_off_even_when_a_key_is_set(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x-not-a-real-key")
    monkeypatch.delenv("TT_LLM_BASE_URL", raising=False)
    assert assistant.llm_configured() and not assistant.llm_available()   # a key alone does not turn it on: the default is OFF
    c = _admin()
    _set(c, llm_enabled=True)
    assert assistant.llm_available()
    st = c.get("/api/admin/settings").json()["llm"]
    assert st["configured"] and "x-not-a-real-key" not in str(c.get("/api/admin/settings").json())      # the key itself is never shown
    _set(c, llm_enabled=False)
    assert assistant.llm_configured() and not assistant.llm_available()
    assert any("ปิดใช้" in x["text"] for x in c.get("/api/admin/status").json()["checks"])
