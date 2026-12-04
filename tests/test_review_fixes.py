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
    assert rows and "timeslot_id" not in rows[0]   # the organisers' output.csv has no timeslot_id column at all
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


# ---------------------------------------------------------------- #4 room capacity: read it, never fake a pass
def _with_room_capacity(files, cap):
    out = []
    for name, data in files:
        if name == "room.csv":
            lines = data.decode("utf-8-sig").splitlines()
            data = ("\n".join([lines[0] + ",capacity"] + [l + f",{cap}" for l in lines[1:] if l.strip()]) + "\n").encode()
        out.append((name, data))
    return out


def _room_check(run):
    return next(c for c in run.verification["checks"] if c["key"] == "room_fit")


def test_room_capacity_in_the_file_is_enforced_not_ignored():
    from app.agent import run_agent
    from app.loader import auto_load
    prob, _ = auto_load(_with_room_capacity(official.sample_files(), 1))     # every room seats 1, groups have 14+
    assert all(r.capacity == 1 for r in prob.rooms.values())
    assert all(g.relax_to is None for g in prob.groups.values())           # no silent "pretend the group is smaller"
    run = run_agent(prob, "cpsat", 1, 3)
    assert run.metrics["placed_periods"] == 0 and run.unplaced               # nothing fits, and it says so
    assert not run.verification["ok"]


def test_big_enough_rooms_pass_and_unknown_capacity_is_not_reported_as_a_pass():
    from app.agent import run_agent
    from app.loader import auto_load
    prob, _ = auto_load(_with_room_capacity(official.sample_files(), 60))
    run = run_agent(prob, "cpsat", 1, 3)
    chk = _room_check(run)
    assert chk["ok"] and not chk.get("na") and run.verification["ok"]
    prob2, _ = auto_load(official.sample_files())                           # room.csv has no capacity column
    run2 = run_agent(prob2, "cpsat", 1, 3)
    assert _room_check(run2).get("na") is True and "ตรวจไม่ได้" in _room_check(run2)["label"]


def test_verifier_uses_the_real_group_size_even_after_autofix_relaxed_it():
    from app.agent import run_agent
    from app.loader import auto_load
    prob = auto_load(sample.sample_files("small"))[0]
    for r in prob.rooms.values():
        r.capacity = 5                                                       # smaller than every group
    from app.autofix import autofix
    autofix(prob, [])
    assert any(g.relax_to for g in prob.groups.values())                     # the generic importer relaxes (kept: lenient mode)
    run = run_agent(prob, "cpsat", 1, 4)
    chk = _room_check(run)
    assert chk["ok"] is False and chk["count"] > 0 and not run.verification["ok"]


# ---------------------------------------------------------------- #2 missing files and dangling references must not look like a pass
def _upload(c, files, **data):
    return c.post("/api/auto/import", files=[("files", (n, d, "text/csv")) for n, d in files], data={"start": "false", **data})


def test_official_set_with_a_missing_file_is_refused_by_name():
    c = _client()
    files = [(n, d) for n, d in official.sample_files() if n != "timeslot.csv"]
    r = _upload(c, files)
    assert r.status_code == 422 and "timeslot.csv" in r.json()["detail"]
    files = [(n, d) for n, d in official.sample_files() if n != "register.csv"]
    r = _upload(c, files)
    assert r.status_code == 422 and "register.csv" in r.json()["detail"]
    # a general (non-official) upload is still accepted as before
    assert _upload(c, sample.sample_files("small")).status_code == 200


def test_registration_with_an_unknown_subject_is_reported_and_makes_the_result_incomplete():
    from app.agent import run_agent
    from app.loader import auto_load
    files = dict(official.sample_files())
    files["register.csv"] = files["register.csv"].rstrip(b"\n") + b"\nG1,NOPE-1\n"
    prob, _ = auto_load(list(files.items()))
    assert any("NOPE-1" in s for s in prob.skipped)
    run = run_agent(prob, "cpsat", 1, 3)
    cov = next(c for c in run.verification["checks"] if c["key"] == "coverage")
    assert cov["ok"] is False and any("NOPE-1" in d for d in cov["details"]) and not run.verification["ok"]


def test_first_run_with_blocking_problems_needs_an_explicit_ack():
    c = _client()
    files = dict(official.sample_files())
    files["register.csv"] = files["register.csv"].rstrip(b"\n") + b"\nG1,NOPE-1\n"
    r = _upload(c, list(files.items()))
    assert r.status_code == 200
    assert any(f["level"] == "error" for f in r.json()["findings"])
    body = {"method": "cpsat", "seed": 1, "time_limit": 3, "quality": "fast"}
    g = c.post("/api/generate", json=body)
    assert g.status_code == 409 and g.json()["detail"].startswith("พบปัญหา")
    g2 = c.post("/api/generate", json={**body, "ack": True})
    assert g2.status_code == 200
    _wait_idle(c)
    # clean data never asks
    c.get("/api/auto/sample/small?start=false")
    assert c.post("/api/generate", json=body).status_code == 200
    _wait_idle(c)


# ================================================================ second review round
def _register_with(files, extra):
    d = dict(files)
    d["register.csv"] = d["register.csv"].rstrip(b"\n") + b"\n" + extra + b"\n"
    return list(d.items())


# ---- A. the summary must not say "complete" when rows were skipped (the verifier already says so)
def test_report_exposes_incompleteness_for_the_ui():
    c = _client()
    r = _upload(c, _register_with(official.sample_files(), b"G1,UNKNOWN1"))
    assert r.status_code == 200
    c.post("/api/generate", json={"method": "cpsat", "seed": 1, "time_limit": 3, "quality": "fast", "ack": True})
    _wait_idle(c)
    rep = c.get("/api/report").json()
    cov = next(x for x in rep["verification"]["checks"] if x["key"] == "coverage")
    assert cov["ok"] is False and any("UNKNOWN1" in d for d in cov["details"])
    assert rep["metrics"]["skipped_rows"] >= 1    # the page reads this instead of comparing placed >= demand


# ---- B. the "go on anyway" gate survives a restart and also guards an import that starts straight away
def test_blocking_findings_survive_a_restart():
    from app import main as M
    c = _client()
    _upload(c, _register_with(official.sample_files(), b"G1,UNKNOWN1"))
    M.save_state()
    cid = M._ws().college_id
    M.WORKSPACES.clear()            # a restart: nothing in memory, everything comes back from the database
    M._LAST[0] = M._load_workspace(cid)
    assert any(f["level"] == "error" for f in S.findings) and S.file_report
    g = c.post("/api/generate", json={"method": "cpsat", "seed": 1, "time_limit": 3, "quality": "fast"})
    assert g.status_code == 409


def test_import_that_starts_immediately_also_needs_the_ack_when_blocked():
    c = _client()
    bad = _register_with(official.sample_files(), b"G1,UNKNOWN1")
    r = c.post("/api/auto/import", files=[("files", (n, d, "text/csv")) for n, d in bad])      # start defaults to true
    assert r.status_code == 200 and r.json()["job_id"] is None and r.json().get("needs_ack") is True
    r2 = c.post("/api/auto/import", files=[("files", (n, d, "text/csv")) for n, d in bad], data={"ack": "true"})
    assert r2.json()["job_id"]
    _wait_idle(c)
    ok = c.get("/api/auto/sample/small")                                                      # clean data starts at once
    assert ok.json()["job_id"]
    _wait_idle(c)


# ---- C. a flat general set must not be mistaken for an incomplete competition set; a missing room.csv is said out loud
def _flat_set_with_official_looking_headers():
    return [
        ("teachers.csv", b"teacher_id,teacher_name\nT1,Anan\nT2,Bee\n"),
        ("rooms.csv", b"room_id,room_name\nR1,201\nR2,202\n"),
        ("groups.csv", b"group_id,group_name,student_count\nG1,A1,20\nG2,A2,20\n"),
        ("courses.csv", b"id,subject,teacher,group,periods\nC1,Math,T1,G1,3\nC2,Thai,T2,G2,3\n"),
    ]


def test_flat_general_set_is_not_rejected_as_an_incomplete_official_set():
    c = _client()
    r = _upload(c, _flat_set_with_official_looking_headers())
    assert r.status_code == 200, r.text
    assert r.json()["summary"]["courses"] == 2


def test_official_set_without_room_csv_is_allowed_but_stated():
    c = _client()
    files = [(n, d) for n, d in official.sample_files() if n != "room.csv"]
    r = _upload(c, files)
    assert r.status_code == 200
    msgs = " ".join(f["message"] for f in r.json()["findings"])
    assert "room.csv" in msgs and "ห้อง" in msgs


# ---- D. a room whose capacity is unknown is "cannot check", even when other rooms have a capacity
def test_mixed_known_and_unknown_room_capacity_is_not_a_clean_pass():
    from app.agent import run_agent
    from app.loader import auto_load
    files = []
    for name, data in official.sample_files():
        if name == "room.csv":
            lines = data.decode("utf-8-sig").splitlines()
            data = ("\n".join([lines[0] + ",capacity", lines[1] + ",1"] + [l + "," for l in lines[2:] if l.strip()]) + "\n").encode()
        files.append((name, data))
    prob, _ = auto_load(files)
    assert sum(1 for r in prob.rooms.values() if r.capacity == 1) == 1 and sum(1 for r in prob.rooms.values() if r.capacity >= 10 ** 5) >= 2
    run = run_agent(prob, "cpsat", 1, 3)
    chk = next(x for x in run.verification["checks"] if x["key"] == "room_fit")
    assert chk.get("na") or chk.get("partial"), chk       # never a plain "passed"
    assert "ตรวจไม่ได้" in chk["label"] or "ตรวจได้" in chk["label"]


# ---- E. the older commit endpoint must also stop old jobs and drop old per-data state
def test_commit_stops_a_running_job_and_clears_old_state():
    c = _client()
    c.get("/api/auto/sample/medium")                 # a long job is running
    time.sleep(1.0)
    pend = c.get("/api/sample/small")
    assert pend.status_code == 200
    assert c.post("/api/import/commit").status_code == 200
    assert not any(j["status"] == "running" for j in S.jobs.values())
    _wait_idle(c)
    assert S.current_run() is None and S.conditions == [] and S.problem.summary()["groups"] == 6


# ================================================================ block-packing proof (found by the second review)
def test_packing_bound_proves_what_the_period_sum_cannot():
    """Two free days, 6 periods a day: 12 periods 'fit' by sum, but three 4-period blocks cannot (one 4-block per day)."""
    from app import filecheck
    from app.loader import auto_load
    prob = auto_load(sample.sample_files("small"))[0]
    cfg = prob.config
    t = next(iter(prob.teachers.values()))
    for c in prob.courses.values():
        if c.teacher_id == t.id:
            c.periods = 0
    mine = [c for c in prob.courses.values() if c.teacher_id == t.id][:3]
    for c in mine:
        c.periods, c.block = 4, 4
    t.max_per_day = 6
    t.unavailable = {(d, p) for d in (2, 3, 4) for p in range(cfg.periods)}
    errs = [f for f in filecheck.feasibility(prob) if f["level"] == "error" and "ครู" in f["message"]]
    assert errs and "สูงสุด 8" in errs[0]["message"] and "12" in errs[0]["message"], errs
    mine[2].periods = 0
    assert not [f for f in filecheck.feasibility(prob) if f["level"] == "error" and "ครู" in f["message"]]   # two 4-blocks do fit


def test_friday_cases_from_the_rehearsal_are_now_proven():
    from app import conditions, filecheck, rules_th
    from app.loader import auto_load
    from app.model import Problem
    prob0 = auto_load(sample.sample_files("medium"))[0]
    prob = Problem.from_dict(prob0.to_dict())
    acts, _ = rules_th.parse(prob, "ครูวิชัยไม่ว่างวันศุกร์")
    conditions.apply_conditions(prob, [conditions.validate(prob, a)[0] for a in acts], [])
    errs = [f for f in filecheck.feasibility(prob) if f["level"] == "error"]
    assert errs and "ครูวิชัย" in errs[0]["message"] and "13" in errs[0]["message"] and "15" in errs[0]["message"], errs
    assert not [f for f in filecheck.feasibility(prob0) if f["level"] == "error"]    # the untouched data is fine


# ================================================================ third review round: feasibility follows the conditions
def _busiest_teacher_name():
    from collections import Counter
    n = Counter(c.teacher_id for c in S.problem.courses.values() if c.teacher_id)
    return S.problem.teachers[n.most_common(1)[0][0]].name


def _add_condition(c, text):
    from app import rules_th
    acts, _ = rules_th.parse(S.problem, text)
    assert acts, text
    r = c.post("/api/assistant/apply", json={"actions": acts})
    assert r.status_code == 200 and r.json()["applied"], r.text
    return r.json()["conditions"][-1]["id"]


def _prep_errors(c):
    return [f["message"] for f in c.get("/api/prep").json()["findings"] if f["level"] == "error"]


def test_feasibility_is_recomputed_when_a_condition_is_added_or_removed_before_the_first_run():
    c = _client()
    c.get("/api/auto/sample/small?start=false")
    body = {"method": "cpsat", "seed": 1, "time_limit": 3, "quality": "fast"}
    assert not _prep_errors(c)
    cid = _add_condition(c, f"ครู{_busiest_teacher_name()}ไม่ว่างวันจันทร์ถึงศุกร์")
    assert _prep_errors(c), "preview must show the problem the new condition created"
    g = c.post("/api/generate", json=body)
    assert g.status_code == 409 and g.json()["detail"].startswith("พบปัญหา")
    assert c.delete(f"/api/conditions/{cid}").status_code == 200
    assert not _prep_errors(c), "the warning must go away once the condition is removed"
    assert c.post("/api/generate", json=body).status_code == 200
    _wait_idle(c)


def test_reducing_periods_clears_an_old_warning_and_the_gate():
    c = _client()
    files = dict(sample.sample_files("small"))
    c.get("/api/auto/sample/small?start=false")
    from app import conditions
    # make one group overloaded by raising a subject far above what the week can hold, then cancel it with a condition
    with S.lock:
        g0 = next(iter(S.problem.groups))
        cs = [x for x in S.problem.courses.values() if x.group_id == g0]
        cs[0].periods += 60
    from app import filecheck
    S.findings = [f for f in S.findings if f["stage"] != 3] + filecheck.feasibility(S.problem)
    assert _prep_errors(c)
    acts = [{"action": "subject_periods", "course_ids": [cs[0].id], "value": 1}]
    assert c.post("/api/assistant/apply", json={"actions": acts}).status_code == 200
    assert not _prep_errors(c)


# ================================================================ official upload with only one distinctive file
@pytest.mark.parametrize("keep", [["subject.csv"], ["timeslot.csv"], ["subject.csv", "room.csv"], ["timeslot.csv", "teacher.csv"]])
def test_official_upload_with_a_single_distinctive_file_names_what_is_missing(keep):
    c = _client()
    files = [(n, d) for n, d in official.sample_files() if n in keep]
    r = _upload(c, files)
    assert r.status_code == 422, r.text
    d = r.json()["detail"]
    assert "register.csv" in d and "teach.csv" in d, d
    for k in keep:
        assert k not in d.split("ขาด")[-1] or k == "room.csv", d     # never name a file that was uploaded as missing


def test_missing_file_message_for_three_of_four_missing():
    from app import official as o
    miss = o.missing_files([(n, d) for n, d in o.sample_files() if n == "subject.csv"])
    assert set(miss) >= {"teach.csv", "register.csv", "timeslot.csv", "teacher.csv", "student_group.csv"} and "subject.csv" not in miss


# ================================================================ example sentences come from the uploaded data
def test_example_sentences_use_the_uploaded_names_and_times():
    c = _client()
    c.get("/api/auto/sample/small?start=false")
    ex1 = c.get("/api/assistant/status").json()["examples"]
    t0 = next(iter(S.problem.teachers.values())).name
    assert ex1[0].startswith(t0)
    cfg = S.problem.config
    last = [q for q in range(cfg.periods) if not cfg.is_break(q)][-1]
    assert any(f"หลัง {cfg.time_of(last)}" in e for e in ex1)
    _upload(c, official.sample_files())
    ex2 = c.get("/api/assistant/status").json()["examples"]
    assert ex2[0].startswith(next(iter(S.problem.teachers.values())).name) and ex2[0] != ex1[0]
