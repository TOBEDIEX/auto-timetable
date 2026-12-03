"""output.csv: offered on the results page, readable on screen before it is downloaded, with the checks the organisers make on it."""
import csv
import io
import os
import tempfile
import time

os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())

from fastapi.testclient import TestClient

from app.main import app
from tests.test_room_kinds import _files


def test_output_csv_preview_matches_the_download():
    c = TestClient(app)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    r = c.post("/api/auto/import", files=[("files", (n, d)) for n, d in _files()], data={"start": "false"})
    assert r.status_code == 200, r.text
    jid = c.post("/api/generate", json={"method": "cpsat", "seed": 1, "time_limit": 6}).json()["job_id"]
    for _ in range(80):
        if c.get(f"/api/jobs/{jid}").json()["status"] != "running":
            break
        time.sleep(0.5)
    pv = c.get("/api/export/official/preview").json()
    dl = c.get("/api/export/official")
    assert dl.headers["content-disposition"].endswith('"output.csv"')
    rows = list(csv.reader(io.StringIO(dl.content.decode("utf-8"))))
    assert rows[0] == pv["header"] == ["group_id", "timeslot_id", "day", "period", "subject_id", "teacher_id", "room_id"]
    assert pv["total"] == len(rows) - 1 == pv["demand"] and pv["rows"] == rows[1:len(pv["rows"]) + 1]
    assert pv["all_ok"] and {x["label"] for x in pv["checks"]} >= {"ครบทุกคาบตามที่ลงทะเบียน", "ห้องไม่ซ้อนคาบ"}
    assert c.get("/api/export/official/preview?limit=3").json()["rows"] == pv["rows"][:3]


def test_preview_is_only_for_the_competition_format():
    c = TestClient(app)
    c.post("/api/login", json={"username": "admin", "password": "admin1234"})
    c.get("/api/sample/small")
    c.post("/api/import/commit")
    jid = c.post("/api/generate", json={"method": "cpsat", "seed": 1, "time_limit": 4}).json()["job_id"]
    for _ in range(60):
        if c.get(f"/api/jobs/{jid}").json()["status"] != "running":
            break
        time.sleep(0.5)
    assert c.get("/api/export/official/preview").status_code == 404
