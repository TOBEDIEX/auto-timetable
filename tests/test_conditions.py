"""Conditions added from the chat: recorded, undoable, persisted, and a re-run reports what changed."""
import os, sys, tempfile, time
os.environ["TT_DATA_DIR"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from fastapi.testclient import TestClient
from app.main import app, S


def _wait(c, jid):
    for _ in range(120):
        j = c.get(f"/api/jobs/{jid}").json()
        if j["status"] != "running":
            return j
        time.sleep(0.5)
    raise AssertionError("job did not finish")


def test_apply_undo_rerun_and_changes():
    c = TestClient(app)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    first = c.get("/api/auto/sample/small").json()
    j0 = _wait(c, first["job_id"])
    assert j0["status"] == "done" and j0["changes"] is None  # nothing to compare with the first time

    st = c.get("/api/assistant/status").json()
    assert len(st["examples"]) == 6 and "ไม่ว่าง" in st["examples"][0] and "ห้อง ห้อง" not in " ".join(st["examples"])

    t = next(iter(S.problem.teachers.values()))
    before = set(t.unavailable)
    act = {"action": "teacher_unavailable", "teacher": t.id, "days": ["จันทร์", "พุธ"], "from": 2, "to": 2}
    r = c.post("/api/assistant/apply", json={"actions": [act]}).json()
    assert len(r["applied"]) == 1 and "จันทร์ คาบ 2" in r["applied"][0] and len(r["conditions"]) == 1
    assert {(0, 1), (2, 1)} <= set(S.problem.teachers[t.id].unavailable)

    again = c.post("/api/assistant/apply", json={"actions": [act]}).json()  # same thing twice: nothing new
    assert again["applied"] == [] and "มีอยู่แล้ว" in again["skipped"][0] and len(again["conditions"]) == 1

    mx = c.post("/api/assistant/apply", json={"actions": [{"action": "teacher_max_per_day", "teacher": t.id, "value": 2}]}).json()
    mx2 = c.post("/api/assistant/apply", json={"actions": [{"action": "teacher_max_per_day", "teacher": t.id, "value": 3}]}).json()
    assert len([x for x in mx2["conditions"] if x["action"] == "teacher_max_per_day"]) == 1  # newer limit replaces older
    assert c.post("/api/assistant/apply", json={"actions": [{"action": "set_weight", "key": "spread", "value": 3}]}).json()["applied"] == []

    j1 = _wait(c, c.post("/api/generate", json={"method": "cpsat", "seed": 42, "time_limit": 6, "quality": "normal", "stable": True}).json()["job_id"])
    assert j1["status"] == "done" and j1["changes"]["total"] > 0
    assert j1["changes"]["moved"] <= 0.3 * j1["changes"]["total"], j1["changes"]  # a changed condition must not reshuffle everything
    rep = c.get("/api/report").json()
    assert rep["verification"]["conflicts"] == 0
    assert next(x for x in rep["verification"]["checks"] if x["key"] == "unavailable")["ok"]
    assert not any(pl for pl in S.current_run().placements
                   if S.problem.courses[pl.course_id].teacher_id == t.id and pl.day in (0, 2) and pl.start <= 1 < pl.start + pl.length)

    for cond in list(c.get("/api/conditions").json()):  # undo everything: back to the original data
        assert c.delete(f"/api/conditions/{cond['id']}").status_code == 200
    assert c.get("/api/conditions").json() == []
    assert set(S.problem.teachers[t.id].unavailable) == before
    assert S.problem.teachers[t.id].max_per_day == next(x for x in [mx["conditions"][-1]] if x["action"] == "teacher_max_per_day")["prev"]
    assert c.delete("/api/conditions/nope").status_code == 404

    tch = TestClient(app)
    assert tch.post("/api/login", json={"username": "teacher", "password": "teacher1234"}).status_code == 200
    assert tch.delete("/api/conditions/x").status_code == 403 and tch.post("/api/assistant/apply", json={"actions": []}).status_code == 403


def test_conditions_can_be_set_before_the_first_timetable():
    c = TestClient(app)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    r = c.get("/api/auto/sample/small?start=false").json()
    assert r["job_id"] is None and r["summary"]["groups"] > 0
    assert c.get("/api/status").json() == {**c.get("/api/status").json(), "has_problem": True, "has_schedule": False}
    t = next(iter(S.problem.teachers.values()))
    act = {"action": "teacher_unavailable", "teacher": t.id, "days": ["พฤหัสบดี"], "from": 4, "to": 4}
    ap = c.post("/api/assistant/apply", json={"actions": [act]}).json()
    assert len(ap["applied"]) == 1 and c.get("/api/conditions").json()[0]["teacher"] == t.id
    j = _wait(c, c.post("/api/generate", json={"method": "cpsat", "seed": 1, "time_limit": 6, "quality": "normal"}).json()["job_id"])
    assert j["status"] == "done" and j["changes"] is None  # first timetable, nothing to compare with
    rep = c.get("/api/report").json()
    assert next(x for x in rep["verification"]["checks"] if x["key"] == "unavailable")["ok"] and rep["verification"]["conflicts"] == 0
    assert not any(pl for pl in S.current_run().placements if S.problem.courses[pl.course_id].teacher_id == t.id and pl.day == 3 and pl.start <= 3 < pl.start + pl.length)


def test_prep_reports_each_file_and_the_merge():
    c = TestClient(app)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    r = c.get("/api/auto/sample/small?start=false").json()
    assert len(r["files"]) == 5 and all(f["status"] == "ok" for f in r["files"])
    kinds = {f["file"]: f["kind"] for f in r["files"]}
    assert kinds["students.csv"] == "รายชื่อนักเรียน" and kinds["teachers.csv"] == "ข้อมูลครู"
    prep = c.get("/api/prep").json()
    assert prep["merge"]["counts"]["groups"] == 6 and prep["merge"]["counts"]["courses"] == 48
    tch = TestClient(app)
    assert tch.post("/api/login", json={"username": "teacher", "password": "teacher1234"}).status_code == 200
    assert tch.get("/api/prep").status_code == 403


def test_filecheck_flags_bad_files():
    from app import filecheck
    out = filecheck.check_files([("notes.pdf", b"x"), ("empty.csv", b""), ("t.csv", "teacher_id,teacher_name\nT1,A\nT1,B\n".encode())])
    by = {e["file"]: e for e in out}
    assert by["notes.pdf"]["status"] == "error" and by["empty.csv"]["status"] == "error"
    assert by["t.csv"]["rows"] == 2


def test_practice_limit_can_name_a_kind_of_subject_and_it_is_undone_cleanly():
    import glob, os
    from app import conditions, loader, rules_th
    from app.model import counts_as_practice
    D = os.path.join(os.path.dirname(__file__), "fixtures", "judges_ds")
    prob, _ = loader.auto_load([(os.path.basename(f), open(f, "rb").read()) for f in sorted(glob.glob(D + "/*.csv"))])
    cfg = prob.config
    plain, err = conditions.validate(prob, {"action": "group_practice_limit", "day": "จันทร์", "limit": 1})
    assert plain and plain["practice_kind"] is None, err
    clean, err = conditions.validate(prob, {"action": "group_practice_limit", "day": "จันทร์", "limit": 1, "practice_kind": "1-4"})
    assert clean and clean["practice_kind"] == [1, 4] and "1-4" in clean["text"], err
    for bad in ("x", "9-9", "0-0"):
        assert conditions.validate(prob, {"action": "group_practice_limit", "day": "จันทร์", "limit": 1, "practice_kind": bad})[0] is None
    conds = []
    conditions.apply_conditions(prob, [clean], conds)
    assert cfg.practice_kind == (1, 4) and cfg.practice_cap == {0: 1}
    a_4 = next(c for c in prob.courses.values() if (c.theory, c.practice) == (1, 4))
    other = next(c for c in prob.courses.values() if (c.practice or 0) > 0 and (c.theory, c.practice) != (1, 4))
    assert counts_as_practice(cfg, a_4) and not counts_as_practice(cfg, other)       # only the named kind counts against the limit
    conditions.revert_condition(prob, conds[0])
    assert cfg.practice_kind is None and cfg.practice_cap == {} and counts_as_practice(cfg, other)
    acts, need = rules_th.parse(prob, "วิชาปฏิบัติ 1-4 วันจันทร์ไม่เกิน 1 วิชาต่อกลุ่ม")
    assert need is None and acts and acts[0]["action"] == "group_practice_limit" and acts[0]["practice_kind"] == [1, 4], (acts, need)
    acts, _ = rules_th.parse(prob, "วิชาปฏิบัติ วันจันทร์ไม่เกิน 1 วิชา")
    assert acts and "practice_kind" not in acts[0]
