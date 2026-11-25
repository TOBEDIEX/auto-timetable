"""Regression tests for the problems an outside review found (each one reproduced first, then fixed)."""
import os
import sys
import tempfile
import time

os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import pytest
from fastapi.testclient import TestClient

from app import official, sample
from app.main import S, app


def _client():
    c = TestClient(app)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    return c


def _wait_idle(c, limit=90):
    for _ in range(limit * 2):
        if not any(j["status"] == "running" for j in S.jobs.values()):
            return
        time.sleep(0.5)
    raise AssertionError("jobs did not stop")


# ---------------------------------------------------------------- #3 a new upload must not be overwritten by an old job
def test_old_job_cannot_overwrite_a_newer_upload():
    c = _client()
    r = c.get("/api/auto/sample/medium")  # starts a long job
    assert r.status_code == 200 and r.json()["job_id"]
    time.sleep(1.5)
    small = c.get("/api/auto/sample/small?start=false").json()  # a new data set arrives while the old job runs
    assert small["job_id"] is None
    _wait_idle(c)
    assert S.problem.summary()["groups"] == 6          # the new data is still the current one
    assert S.current_run() is None                     # and the old result was not written into it
    assert c.get("/api/status").json()["has_schedule"] is False
    assert c.get("/api/export/csv").status_code in (400, 404, 409)  # a clear refusal, not a 500


def test_conditions_cannot_change_the_data_while_a_job_runs():
    c = _client()
    c.get("/api/auto/sample/medium")
    time.sleep(1.0)
    t = next(iter(S.problem.teachers.values()))
    act = {"action": "teacher_max_per_day", "teacher": t.id, "value": 2}
    assert c.post("/api/assistant/apply", json={"actions": [act]}).status_code == 409
    c.get("/api/auto/sample/small?start=false")
    _wait_idle(c)
