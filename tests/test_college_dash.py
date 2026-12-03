"""The numbers behind the dashboard at the top of the summary page are counted from the timetable on show."""
import os
import tempfile
import time

os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())

from fastapi.testclient import TestClient

from app.main import app


def test_college_dashboard_numbers_match_the_timetable():
    c = TestClient(app)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    c.get("/api/sample/small")
    c.post("/api/import/commit")
    jid = c.post("/api/generate", json={"method": "cpsat", "seed": 1, "time_limit": 4}).json()["job_id"]
    for _ in range(60):
        if c.get(f"/api/jobs/{jid}").json()["status"] != "running":
            break
        time.sleep(0.5)
    d = c.get("/api/dashboard/college").json()
    rep = c.get("/api/report").json()
    assert (d["placed"], d["demand"]) == (rep["metrics"]["placed_periods"], rep["metrics"]["demand_periods"])
    assert len(d["days"]) == len(d["heat"]["groups"]) and len(d["times"]) == len(d["heat"]["groups"][0])
    # a group is in one class at a time, so no slot holds more groups than exist; the busy slots add up to the periods placed
    assert max(max(row) for row in d["heat"]["groups"]) <= d["groups"]
    assert sum(sum(row) for row in d["heat"]["groups"]) == d["placed"]
    assert all(t["capacity"] >= 0 and t["periods"] <= t["capacity"] for t in d["teachers"])
    assert d["rubric"] is None or d["rubric"]["total"] >= 1
    assert c.get("/api/dashboard/college").status_code == 200
    t = TestClient(app)
    t.post("/api/login", json={"username": "teacher", "password": "teacher1234"})
    assert t.get("/api/dashboard/college").status_code == 200   # the numbers are the same for everyone who may see the timetable
