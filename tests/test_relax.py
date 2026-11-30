"""The "let the system fix it" choice for minimum hours that no timetable can meet."""
import os
import sys
import tempfile
import time

os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from fastapi.testclient import TestClient

from app import official
from app.main import app


def _client():
    c = TestClient(app, raise_server_exceptions=False)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    return c


def _setup(c):
    files = [("files", (n, d, "text/csv")) for n, d in official.sample_files()]
    r = c.post("/api/auto/import", files=files, data={"start": "false"}, headers={"X-College-New": "relax-" + os.urandom(3).hex()})
    assert r.status_code == 200, r.text
    return {"X-College": r.headers["x-college"]}


def _impossible(c, h):
    a = c.post("/api/assistant/apply", headers=h, json={"actions": [{"action": "teacher_hours", "who": {"all": True}, "min": 30}]})
    assert a.status_code == 200 and a.json()["applied"], a.text


def _infeasible(c, h):
    d = c.get("/api/prep", headers=h).json()
    return [f for f in d["findings"] if f.get("code") == "condition_infeasible"]


def test_relax_lowers_impossible_minimums_and_the_finding_goes_away():
    c = _client()
    h = _setup(c)
    _impossible(c, h)
    assert _infeasible(c, h), "setup: the minimum must be impossible"
    r = c.post("/api/conditions/relax", headers=h)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["changed"] and all(x["to"] < x["from"] for x in out["changed"])
    assert not _infeasible(c, h) and not out["left"]
    # the change is an ordinary condition: it shows in the list and can be removed again
    assert any("ขั้นต่ำ" in x["text"] or "สอน" in x["text"] for x in out["conditions"])


def test_relax_changes_nothing_when_the_conditions_are_fine():
    c = _client()
    h = _setup(c)
    r = c.post("/api/conditions/relax", headers=h)
    assert r.status_code == 200 and r.json()["changed"] == []


def test_relaxed_minimums_are_met_by_the_timetable():
    c = _client()
    h = _setup(c)
    _impossible(c, h)
    c.post("/api/conditions/relax", headers=h)
    g = c.post("/api/generate", headers=h, json={"method": "cpsat", "time_limit": 10, "ack": True})
    assert g.status_code == 200, g.text
    for _ in range(120):
        j = c.get(f"/api/jobs/{g.json()['job_id']}", headers=h).json()
        if j.get("status") in ("done", "cancelled", "error"):
            break
        time.sleep(1)
    rep = c.get("/api/report", headers=h)
    assert rep.status_code == 200, rep.text
    checks = {x["key"]: x for x in rep.json()["verification"]["checks"]}
    assert "min_hours" in checks and checks["min_hours"]["ok"], checks.get("min_hours")
