"""When the timetable cannot hold every period: the proved cause, the options, the draft that never touches the main timetable,
and the one button that makes it the main timetable."""
import os
import tempfile
import time

os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())

from fastapi.testclient import TestClient

from app import conditions, loader, shortfall
from app.agent import run_agent
from app.main import S, app
from tests.test_room_kinds import _files


def _capped():
    """T1 teaches S2 (5 periods) and S4 (3): 8 periods. Capped at 6 a week, so at least 2 cannot be taught, whatever the timetable."""
    prob, _ = loader.auto_load(_files())
    conds: list = []
    recs, _skip = conditions.apply_conditions(prob, [{"action": "teacher_max_per_week", "teacher": "T1", "value": 6}], conds)
    assert recs
    return prob, conds


def test_proved_shortage_names_the_teacher_the_numbers_and_the_subject_to_hand_over():
    prob, _ = _capped()
    run = run_agent(prob, "cpsat", 1, 6)
    d = shortfall.options_report(prob, run.placements)
    cause = next(c for c in d["causes"] if c["kind"] == "teacher_capacity")
    assert (cause["teacher_id"], cause["load"], cause["capacity"], cause["excess"]) == ("T1", 8, 6, 2)
    assert d["proved_min"] == 2 and d["missing"] >= 2
    first = d["options"]["T1"][0]
    assert first["codes"] == ["S4"] and first["periods"] == 3          # the smallest whole subject that covers the 2 missing periods
    assert (first["from_before"], first["from_after"]) == (8, 5)
    # teach.csv lets nobody else teach S4: no substitute is offered as ready, the ones that could be GIVEN the right are listed with their load
    assert first["no_eligible"] and first["eligible"] == []
    g = {x["teacher_id"]: x for x in first["grantable"]}
    assert {"T2", "T3"} <= set(g) and g["T2"]["after"] == g["T2"]["before"] + 3 and g["T2"]["fits"]


def test_the_default_recommendation_is_never_a_teacher_outside_teach_csv():
    prob, _ = _capped()
    run = run_agent(prob, "cpsat", 1, 6)
    d = shortfall.options_report(prob, run.placements)
    first = d["options"]["T1"][0]
    assert first["no_eligible"] and any(x["fits"] for x in first["grantable"])   # a grant IS possible, and listed as an explicit choice
    assert d["recommended"] is None                                              # but it is not the one-click default
    d["options"]["T1"][0]["eligible"] = [{**first["grantable"][0], "rights": True}]   # once somebody inside teach.csv has the time, that one is recommended
    d["options"]["T1"][0]["no_eligible"] = False
    rec = shortfall.recommended(d)
    assert rec and rec["grant"] is False and rec["teacher"] == first["grantable"][0]["teacher_id"]


def test_what_is_not_proved_is_said_so():
    prob, _ = loader.auto_load(_files())
    run = run_agent(prob, "cpsat", 1, 6)
    run.placements = run.placements[:-1]                               # something is missing, and nothing in the data explains it
    d = shortfall.options_report(prob, run.placements)
    assert d["missing"] > 0 and d["causes"] == [] and d["unproved"] == d["missing"]
    assert "ยังจัดได้ไม่ครบ" in d["note"] and "ยังพิสูจน์สาเหตุ" in d["note"]


def test_handing_over_needs_the_right_or_an_explicit_grant_and_can_be_undone():
    prob, _ = loader.auto_load(_files())
    ids = [c.id for c in prob.courses.values() if c.code == "S4"]
    before = {i: (list(prob.courses[i].candidates), prob.courses[i].teacher_id, prob.courses[i].auto_teacher) for i in ids}
    clean, err = conditions.validate(prob, {"action": "course_teacher", "course_ids": ids, "teacher": "T2"})
    assert clean is None and "teach.csv" in err
    clean, err = conditions.validate(prob, {"action": "course_teacher", "course_ids": ids, "teacher": "T2", "grant": True})
    assert clean and clean["grant"] and "นอก teach.csv" in clean["text"]
    existing: list = []
    recs, _s = conditions.apply_conditions(prob, [clean], existing)
    assert all(prob.courses[i].teacher_id == "T2" and "T2" in prob.courses[i].candidates and not prob.courses[i].auto_teacher for i in ids)
    conditions.revert_condition(prob, recs[0])
    assert {i: (list(prob.courses[i].candidates), prob.courses[i].teacher_id, prob.courses[i].auto_teacher) for i in ids} == before


def _login(c):
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200


def _wait(c, job_id, rounds=120):
    for _ in range(rounds):
        j = c.get(f"/api/jobs/{job_id}").json()
        if j["status"] != "running":
            return j
        time.sleep(0.5)
    raise AssertionError("job did not finish")


def test_draft_beside_the_main_timetable_until_the_administrator_uses_it():
    c = TestClient(app)
    _login(c)
    files = [("files", (n, d)) for n, d in _files()]
    r = c.post("/api/auto/import", files=files, data={"start": "false"})
    assert r.status_code == 200, r.text
    assert c.post("/api/assistant/apply", json={"actions": [{"action": "teacher_max_per_week", "teacher": "T1", "value": 6}]}).status_code == 200
    assert _wait(c, c.post("/api/generate", json={"method": "cpsat", "seed": 1, "time_limit": 6}).json()["job_id"])["status"] == "done"
    main_run = c.get("/api/report").json()["run"]["id"]
    placed_main = c.get("/api/report").json()["metrics"]["placed_periods"]

    o = c.get("/api/shortfall/options").json()
    opt = o["options"]["T1"][0]
    body = {"course_ids": opt["course_ids"], "teacher": "T2"}
    assert c.post("/api/shortfall/draft", json=body).status_code == 422                    # T2 may not teach it yet (teach.csv)
    assert c.post("/api/shortfall/draft", json={**body, "grant": True}).status_code == 422  # a grant must be confirmed
    r = c.post("/api/shortfall/draft", json={**body, "grant": True, "confirm": True})
    assert r.status_code == 200, r.text
    did = r.json()["draft_id"]
    assert _wait(c, r.json()["job_id"])["status"] == "done"
    # while it is only a draft the main timetable and the data have not moved
    assert c.get("/api/report").json()["run"]["id"] == main_run
    assert len(S.conditions) == 1 and all(x["action"] != "course_teacher" for x in S.conditions)
    d = c.get(f"/api/shortfall/draft/{did}").json()
    assert d["ready"] and not d["stale"]
    s = d["summary"]
    assert s["placed_before"] == placed_main and s["placed_after"] > placed_main and s["missing_after"] == 0
    assert s["conditions_kept"] and any("6 คาบ/สัปดาห์" in t for t in s["conditions_kept"])   # the conditions given earlier are kept
    assert s["outside_teach_csv"] and s["rubric"] and s["checks"]
    assert c.post("/api/shortfall/apply", json={"draft_id": "nope"}).status_code == 404
    assert c.post("/api/shortfall/apply", json={"draft_id": did}).status_code == 200
    rep = c.get("/api/report").json()
    assert rep["run"]["id"] != main_run and rep["metrics"]["placed_periods"] == s["placed_after"]
    assert any(x["action"] == "course_teacher" and x["grant"] for x in c.get("/api/conditions").json())
    # a draft made from older data cannot be used
    r2 = c.post("/api/shortfall/draft", json={"retry": True})
    assert r2.status_code == 200
    _wait(c, r2.json()["job_id"])
    c.post("/api/assistant/apply", json={"actions": [{"action": "teacher_max_per_week", "teacher": "T3", "value": 5}]})
    assert c.post("/api/shortfall/apply", json={"draft_id": r2.json()["draft_id"]}).status_code == 409
