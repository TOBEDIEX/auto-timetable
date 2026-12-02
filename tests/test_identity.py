"""A teacher / student login picks who it is once; the choice belongs to that login only."""
import os
import sys
import tempfile
from urllib.parse import quote

os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from fastapi.testclient import TestClient

from app import official
from app.main import app


def _login(user, pw):
    c = TestClient(app, raise_server_exceptions=False)
    assert c.post("/api/login", json={"username": user, "password": pw}).status_code == 200
    return c


_H: dict = {}


def _college():
    if _H:
        return dict(_H)
    a = _login("admin", "admin1234")
    files = [("files", (n, d, "text/csv")) for n, d in official.sample_files()]
    r = a.post("/api/auto/import", files=files, data={"start": "true"}, headers={"X-College-New": quote("วิทยาลัยเลือกชื่อ")})
    assert r.status_code == 200, r.text
    _H["X-College"] = r.headers["x-college"]
    import time
    for _ in range(120):   # the first timetable is made in the background
        if a.get("/api/status", headers=_H).json().get("has_schedule"):
            break
        time.sleep(0.5)
    return dict(_H)


def test_teacher_picks_once_and_profile_follows():
    h = _college()
    t = _login("teacher", "teacher1234")
    assert t.get("/api/identity", headers=h).json()["chosen"] is None
    ppl = t.get("/api/people", headers=h).json()
    assert ppl["kind"] == "teacher" and len(ppl["items"]) > 1
    assert t.get("/api/profile", headers=h).status_code == 404            # nothing chosen yet
    first = ppl["items"][0]
    assert t.post("/api/identity", json={"id": "no-such"}, headers=h).status_code == 404
    r = t.post("/api/identity", json={"id": first["id"]}, headers=h)
    assert r.status_code == 200 and r.json()["chosen"]["name"] == first["name"]
    again = t.post("/api/identity", json={"id": ppl["items"][1]["id"]}, headers=h)
    assert again.status_code == 409                                        # one choice per login
    assert t.get("/api/identity", headers=h).json()["chosen"]["id"] == first["id"]
    p = t.get("/api/profile", headers=h).json()
    assert p["kind"] == "teacher" and p["name"] == first["name"] and p["rows"]
    t.post("/api/logout")
    t2 = _login("teacher", "teacher1234")                                  # a new login starts with nothing chosen
    assert t2.get("/api/identity", headers=h).json()["chosen"] is None


def test_student_picks_and_admin_does_not():
    h = _college()
    s = _login("student", "student1234")
    ppl = s.get("/api/people", headers=h).json()
    assert ppl["kind"] in ("student", "group") and ppl["items"]
    assert s.post("/api/identity", json={"id": ppl["items"][0]["id"]}, headers=h).status_code == 200
    p = s.get("/api/profile", headers=h).json()
    assert p["group_id"] and any(k == "กลุ่มเรียน" for k, _v in p["rows"])
    a = _login("admin", "admin1234")
    assert a.get("/api/people", headers=h).status_code == 403
    assert a.post("/api/identity", json={"id": "x"}, headers=h).status_code == 403
    assert a.get("/api/identity", headers=h).json()["applies"] is False


def test_dashboard_numbers_match_the_timetable():
    h = _college()
    t = _login("teacher", "teacher1234")
    ppl = t.get("/api/people", headers=h).json()["items"]
    for who in ppl[:3]:
        d = t.get("/api/dashboard", params={"view": "teacher", "id": who["id"], "day": 1}, headers=h).json()
        grid = t.get("/api/timetable", params={"view": "teacher", "id": who["id"]}, headers=h).json()
        cells = sum(c["length"] for row in grid["cells"] for c in row if c)
        assert d["periods_week"] == cells == sum(d["per_day"])
        assert d["days_used"] == sum(1 for n in d["per_day"] if n) and d["demand"] >= d["periods_week"]
        assert all(x["subject"] for x in d["subjects"]) and d["groups"] >= 1
    g = t.get("/api/dashboard", params={"view": "group", "id": t.get("/api/entities?view=group", headers=h).json()[0]["id"]}, headers=h).json()
    assert g["teachers"] >= 1 and g["periods_week"] > 0 and g["today"] == []
    assert t.get("/api/dashboard", params={"view": "room", "id": "x"}, headers=h).status_code == 400
    assert t.get("/api/dashboard", params={"view": "teacher", "id": "nope"}, headers=h).status_code == 404
