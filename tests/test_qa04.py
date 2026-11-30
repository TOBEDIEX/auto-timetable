"""The teacher's QA-04 file (12 groups, joint scouts, locked times): the JSON importer keeps joint / locked time / every-day,
and the Thai converter understands "คาบ 3 และ 4" / "คาบ 3–4", says the real result, and asks which group when it is unclear."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from app import assistant, loader, rules_th

F = os.path.join(os.path.dirname(__file__), "fixtures", "qa04_realistic_timetable.json")


def _prob():
    return loader.auto_load([("qa04.json", open(F, "rb").read())])


def test_json_import_keeps_joint_locked_time_and_every_day():
    prob, issues = _prob()
    scouts = [c for c in prob.courses.values() if c.subject == "ลูกเสือ"]
    assert len(scouts) == 9 and {c.joint for c in scouts} == {"J:ลูกเสือ"}           # nine groups, ONE activity
    assert {c.pin for c in scouts} == {(2, 7)}                                       # Wednesday, from period 8 (15:00)
    assert {t.id for t in prob.teachers.values() if t.every_day} == {"T01", "T02", "T03", "T05", "T06", "T07", "T08"}
    kinds = {i.kind for i in issues}
    assert {"joint_read", "fixed_time_read", "every_day_read"} <= kinds
    assert "ลูกเสือ 9 กลุ่ม" in next(i.message for i in issues if i.kind == "joint_read")


def test_the_data_keeps_what_the_scheduler_uses():
    prob, _ = _prob()
    again = type(prob).from_dict(prob.to_dict())                                      # what is saved and loaded back
    c = again.courses["G05-ACT01"]
    assert c.joint == "J:ลูกเสือ" and c.pin == (2, 7) and again.teachers["T01"].every_day


def _chat(prob, *texts):
    return assistant.chat(prob, [{"role": "user", "content": t} for t in texts])


def test_period_range_forms_all_mean_periods_3_to_4_and_the_confirmation_says_so():
    prob, _ = _prob()
    for text in ("ลูกเสือ เรียนวันพุธ คาบ 3 และ 4", "ลูกเสือ เรียนวันพุธ คาบ 3–4", "ลูกเสือ เรียนวันพุธ คาบ 3-4", "ลูกเสือ เรียนได้เฉพาะวันพุธ คาบ 3 ถึง 4"):
        r = _chat(prob, text)
        assert r["type"] == "propose" and [a["text"] for a in r["actions"]] == ["ย้ายลูกเสือทั้ง 9 กลุ่มไปวันพุธ คาบ 3–4 (10:00–12:00)"], (text, r)


def test_two_periods_that_are_not_a_run_are_not_read_as_one():
    prob, _ = _prob()
    assert rules_th.parse_periods("คาบ 1 และ 3", prob.config) == {"from": 1, "to": 1}
    assert rules_th.parse_periods("คาบ 3 และ 4", prob.config) == {"from": 3, "to": 4}


def test_a_longer_window_than_the_block_is_said_before_confirming():
    prob, _ = _prob()
    a = _chat(prob, "ลูกเสือ เรียนวันพุธ คาบ 3-5")["actions"][0]
    assert a["text"].endswith("คาบ 3–4 (10:00–12:00)") and "3–5" in a["warn"] and "2 คาบ" in a["warn"]


def test_a_subject_taught_to_separate_groups_asks_which_group_and_the_answer_completes_it():
    prob, _ = _prob()
    r = _chat(prob, "วิชาภาษาไทยเพื่อการสื่อสาร เรียนวันอังคาร คาบ 3-4")
    assert r["type"] == "ask" and r["choices"] == ["ปวช.1/1", "ปวช.1/2", "ปวช.1/3"] and "3 กลุ่ม" in r["text"]
    msgs = [{"role": "user", "content": "วิชาภาษาไทยเพื่อการสื่อสาร เรียนวันอังคาร คาบ 3-4"}, {"role": "assistant", "content": r["text"], "kind": "ask"},
            {"role": "user", "content": "ปวช.1/2"}]
    done = assistant.chat(prob, msgs)
    assert done["type"] == "propose" and "ปวช.1/2" in done["actions"][0]["text"] and "คาบ 3–4 (10:00–12:00)" in done["actions"][0]["text"]


def test_a_group_is_found_by_its_short_name_or_not_at_all():
    prob, _ = _prob()
    assert [g for g, _ in rules_th.find_groups(prob, "ภาษาไทย ปวช.1/1 เรียนวันอังคาร")] == ["G01"]
    assert rules_th.find_groups(prob, "ภาษาไทย เรียนวันอังคาร") == []


def test_whole_run_on_qa04_places_everything_and_keeps_every_day_and_the_scouts_together():
    import tempfile
    import time
    os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app, raise_server_exceptions=False)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    r = c.post("/api/auto/import", files=[("files", ("qa04.json", open(F, "rb").read(), "application/json"))], data={"start": "false"},
               headers={"X-College-New": "qa04-" + os.urandom(3).hex()})
    h = {"X-College": r.headers["x-college"]}
    g = c.post("/api/generate", headers=h, json={"method": "cpsat", "time_limit": 20, "ack": True})
    for _ in range(90):
        if c.get(f"/api/jobs/{g.json()['job_id']}", headers=h).json()["status"] in ("done", "cancelled", "error"):
            break
        time.sleep(1)
    rep = c.get("/api/report", headers=h).json()
    assert rep["verification"]["ok"] and rep["verification"]["unplaced_courses"] == 0
    bad = [(i["n"], i["status"]) for i in rep["rubric"]["items"] if i["status"] != "ok"]
    assert bad == [], bad           # item 13 (every day) and 7 (scouts Wednesday 15:00-17:00, all groups together) included
