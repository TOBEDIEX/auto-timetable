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


# ---------------------------------------------------------------- #5 feasibility check must never call possible data impossible
@pytest.mark.parametrize("size", ["small", "medium", "large"])
def test_feasibility_finds_no_error_on_data_that_was_scheduled_fine(size):
    from app import filecheck
    from app.loader import auto_load
    prob = auto_load(sample.sample_files(size))[0]
    errs = [f for f in filecheck.feasibility(prob) if f["level"] == "error"]
    assert errs == [], errs  # the base timetables for these sets place every period


def test_feasibility_on_the_official_sample():
    from app import filecheck
    from app.loader import auto_load
    prob = auto_load(official.sample_files())[0]
    assert not [f for f in filecheck.feasibility(prob) if f["level"] == "error"]


def test_teacher_capacity_is_summed_per_day_not_subtracted_from_the_week():
    from app import filecheck
    from app.loader import auto_load
    prob = auto_load(sample.sample_files("small"))[0]
    t = next(iter(prob.teachers.values()))
    cfg = prob.config
    for c in prob.courses.values():          # make this teacher the only one with a known load
        if c.teacher_id == t.id:
            c.periods = 1
    mine = [c for c in prob.courses.values() if c.teacher_id == t.id]
    t.max_per_day = 6
    t.unavailable = {(d, p) for d in range(3) for p in range(cfg.periods)}   # Monday-Wednesday gone entirely
    # two days remain, 6 periods each: 12 periods fit. 12 must be fine, 13 must be flagged.
    mine[0].periods = 12
    for c in mine[1:]:
        c.periods = 0
    assert not [f for f in filecheck.feasibility(prob) if "ครู" in f["message"] and f["level"] == "error"]
    mine[0].periods = 13
    assert [f for f in filecheck.feasibility(prob) if "ครู" in f["message"] and f["level"] == "error"]


def test_blocked_time_reduces_capacity_and_group_unavailability_too():
    from app import filecheck
    from app.loader import auto_load
    prob = auto_load(sample.sample_files("small"))[0]
    cfg = prob.config
    g = next(iter(prob.groups.values()))
    mine = [c for c in prob.courses.values() if c.group_id == g.id]
    per_day = cfg.group_max_per_day or cfg.usable_periods
    for c in mine:
        c.periods = 0
    mine[0].periods = 3 * min(per_day, cfg.usable_periods)   # exactly three full days
    g.unavailable = {(d, p) for d in range(2) for p in range(cfg.periods)}   # two days gone: three days remain
    assert not [f for f in filecheck.feasibility(prob) if "กลุ่ม" in f["message"] and f["level"] == "error"]
    cfg.blocked = {(2, p) for p in range(cfg.periods)}                     # and the school is closed on day three
    assert [f for f in filecheck.feasibility(prob) if "กลุ่ม" in f["message"] and f["level"] == "error"]


# ---------------------------------------------------------------- #1 slots missing from timeslot.csv must never be used
def _trim_timeslots(files, drop):
    out = []
    for name, data in files:
        if name == "timeslot.csv":
            lines = data.decode("utf-8-sig").splitlines()
            keep = [lines[0]] + [l for l in lines[1:] if l.strip() and not drop(l.split(","))]
            data = ("\n".join(keep) + "\n").encode()
        out.append((name, data))
    return out


def test_output_only_uses_timeslots_present_in_the_file():
    import csv
    import io
    from app.agent import run_agent
    from app.loader import auto_load
    files = _trim_timeslots(official.sample_files(), lambda r: (r[1] == "Mon" and int(r[2]) >= 7) or (r[1] == "Wed" and r[2] == "2"))
    have = {l.split(",")[0] for l in dict(files)["timeslot.csv"].decode().splitlines()[1:] if l.strip()}
    assert len(have) == 60 - 6 - 1
    prob, _ = auto_load(files)
    run = run_agent(prob, "cpsat", 1, 4)
    assert run.verification["conflicts"] == 0
    rows = list(csv.DictReader(io.StringIO(official.to_output_csv(prob, run.placements).decode())))
    assert rows and {r["timeslot_id"] for r in rows} <= have
    used_days = {(r["day"], r["period"]) for r in rows}
    assert ("Wed", "2") not in used_days and not any(d == "Mon" and int(p) >= 7 for d, p in used_days)


def test_verifier_reports_a_class_in_a_closed_slot():
    from app.agent import run_agent
    from app.loader import auto_load
    from app.verify import verify
    prob, _ = auto_load(official.sample_files())
    run = run_agent(prob, "cpsat", 1, 3)
    pl = run.placements[0]
    prob.config.blocked = {(pl.day, pl.start)}   # that slot "does not exist" in the source file
    out = verify(prob, run.placements)
    assert out["conflicts"] >= 1 and next(c for c in out["checks"] if c["key"] == "unavailable")["ok"] is False
