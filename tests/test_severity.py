"""Every problem in the files has a weight. Light ones pass, serious ones need a go-ahead, fatal ones stop everything
(generate, adding / removing conditions, moving blocks) until the files are fixed."""
import os
import sys
import tempfile
import time

os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import official, severity  # noqa: E402
from app.main import S, app  # noqa: E402


def _client():
    c = TestClient(app)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    return c


def _upload(c, files, **data):
    return c.post("/api/auto/import", files=[("files", (n, d, "text/csv")) for n, d in files], data={"start": "false", **data})


def _wait_idle(limit=90):
    for _ in range(limit * 2):
        if not any(j["status"] == "running" for j in S.jobs.values()):
            return
        time.sleep(0.5)
    raise AssertionError("jobs did not stop")


# ---------------------------------------------------------------- the weights themselves
def test_weight_grows_with_the_share_of_data_touched_and_maps_to_three_tiers():
    w = lambda share: severity.weight_of("register_unknown_subject", share)
    assert w(0.0) < w(0.1) < w(0.5) < w(1.0) == 100
    assert severity.tier_of(w(0.0)) == "serious"        # a dropped registration is never "nothing": it needs a go-ahead
    assert severity.tier_of(w(0.7)) == "fatal"
    assert severity.tier_of(severity.weight_of("dup_rows")) == "minor"
    assert severity.tier_of(severity.weight_of("idle_teachers")) == "minor"
    assert severity.weight_of("never-heard-of-it", level="error") == severity.LEVEL_DEFAULT["error"]   # an old saved finding still gets a weight


def _f(code, share=0.0, level="error", source="file"):
    return severity.mark({"level": level, "stage": 2, "file": "x.csv", "message": code, "fix": ""}, code, share, source)


def test_minor_problems_pass_serious_ask_fatal_stops():
    assert severity.assess([_f("dup_rows", level="warn")])["tier"] == "minor"
    g = severity.assess([_f("dup_rows", level="warn")])
    assert not g["stop"] and not g["needs_ack"]
    g = severity.assess([_f("subject_no_teacher", 0.1)])
    assert g["tier"] == "serious" and g["needs_ack"] and not g["stop"]
    g = severity.assess([_f("subject_no_teacher", 0.9)])
    assert g["tier"] == "fatal" and g["stop"] and not g["needs_ack"] and "ร้ายแรง" in g["why"]


def test_many_serious_problems_together_stop():
    many = [_f("subject_no_teacher", 0.05), _f("capacity_group", 0.05), _f("capacity_teacher", 0.05), _f("register_unknown_group", 0.05), _f("subject_zero_hours", 0.5)]
    assert all(f["tier"] == "serious" for f in many)
    g = severity.assess(many)
    assert g["stop"] and "สะสม" in g["why"] and g["total"] >= severity.TOTAL_STOP


def test_even_one_dropped_registered_subject_asks_and_almost_all_dropped_stops():
    assert severity.assess([_f("subject_zero_hours", 0.01)])["tier"] == "serious"
    assert severity.assess([_f("subject_zero_hours", 0.9)])["stop"]


def test_a_fatal_problem_caused_by_a_condition_can_be_undone_by_removing_it():
    g = severity.assess([_f("condition_infeasible", 0, source="condition"), _f("core_missing", source="condition")])
    assert g["stop"] and g["can_remove_conditions"]
    g = severity.assess([_f("core_missing", source="file")])
    assert g["stop"] and not g["can_remove_conditions"]


def test_a_file_the_reader_could_not_use_is_weighed_too():
    g = severity.assess([], [{"file": "a.csv", "kind": "อ่านไม่ได้", "rows": 0, "status": "error", "notes": ["อ่านไฟล์ไม่ได้"]}])
    assert g["tier"] == "serious" and g["items"][0]["code"] == "file_unreadable"
    g = severity.assess([], [{"file": "a.xyz", "kind": "ชนิดไฟล์ไม่รองรับ", "rows": 0, "status": "error", "notes": ["x"]}])
    assert g["items"][0]["code"] == "file_unsupported" and g["tier"] == "minor"


# ---------------------------------------------------------------- the gates on the real routes
def _mostly_wrong_registrations():
    """8 of the 10 subjects the class registers do not exist: the timetable would hold 2 subjects of 10."""
    files = dict(official.sample_files())
    rows = files["register.csv"].decode("utf-8-sig").splitlines()
    out = [rows[0]]
    for i, r in enumerate(rows[1:]):
        g, s = r.split(",")[:2]
        out.append(f"{g},BAD-{i}" if i >= 2 else r)
    files["register.csv"] = ("\n".join(out) + "\n").encode("utf-8")
    return list(files.items())


def test_fatal_files_stop_every_way_forward_but_not_the_way_out():
    c = _client()
    r = _upload(c, _mostly_wrong_registrations(), start="true")
    assert r.status_code == 200
    j = r.json()
    assert j["stopped"] and j["gate"]["tier"] == "fatal" and j["job_id"] is None and not j["needs_ack"]
    assert any(i["tier"] == "fatal" and i["weight"] >= severity.FATAL_AT for i in j["gate"]["items"])
    body = {"method": "cpsat", "seed": 1, "time_limit": 3, "quality": "fast"}
    for ack in (False, True):                               # "go on anyway" does not exist for a fatal problem
        g = c.post("/api/generate", json={**body, "ack": ack})
        assert g.status_code == 423 and "ร้ายแรง" in g.json()["detail"]
    t = next(iter(S.problem.teachers.values()))
    act = {"action": "teacher_max_per_day", "teacher": t.id, "value": 2}
    assert c.post("/api/assistant/apply", json={"actions": [act]}).status_code == 423
    assert c.put("/api/rules", json={"spread": 3}).status_code == 423
    assert c.delete("/api/conditions/anything").status_code == 423
    assert S.conditions == []                               # nothing was added
    for path in ("/api/overview", "/api/status", "/api/prep"):
        assert c.get(path).json()["gate"]["stop"] is True   # the page can show it and lock the buttons


def test_fixing_the_files_unlocks_by_itself():
    c = _client()
    _upload(c, _mostly_wrong_registrations())
    assert c.get("/api/status").json()["gate"]["stop"]
    r = _upload(c, official.sample_files())                 # the way out: upload the right files again
    assert r.status_code == 200 and r.json()["stopped"] is False and not r.json()["gate"]["stop"]
    g = c.post("/api/generate", json={"method": "cpsat", "seed": 1, "time_limit": 3, "quality": "fast"})
    assert g.status_code == 200
    _wait_idle()


def test_editing_the_file_is_still_possible_while_stopped_and_clears_the_stop():
    c = _client()
    _upload(c, _mostly_wrong_registrations())
    prep = c.get("/api/prep").json()
    i = next(e["idx"] for e in prep["files"] if e["file"] == "register.csv")
    page = c.get(f"/api/files/{i}/table", params={"limit": 100}).json()
    bad = [n for n, row in enumerate(page["rows"]) if row[1].startswith("BAD-")]
    assert bad
    r = c.put(f"/api/files/{i}/table", json={"version": page["version"], "delete": bad})   # drop the wrong rows
    assert r.status_code == 200, r.text
    assert not c.get("/api/status").json()["gate"]["stop"]


def test_a_serious_problem_still_asks_once_and_a_light_one_never_does():
    c = _client()
    files = dict(official.sample_files())
    files["register.csv"] = files["register.csv"].rstrip(b"\n") + b"\nG1,NOPE-1\n"
    assert _upload(c, list(files.items())).status_code == 200
    gate = c.get("/api/status").json()["gate"]
    assert gate["tier"] == "serious" and gate["needs_ack"] and not gate["stop"]
    body = {"method": "cpsat", "seed": 1, "time_limit": 3, "quality": "fast"}
    assert c.post("/api/generate", json=body).status_code == 409
    assert c.post("/api/generate", json={**body, "ack": True}).status_code == 200
    _wait_idle()
    c.get("/api/auto/sample/small?start=false")
    assert c.get("/api/status").json()["gate"]["tier"] in ("ok", "minor")
    assert c.post("/api/generate", json=body).status_code == 200
    _wait_idle()
