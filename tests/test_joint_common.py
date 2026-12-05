"""Judges: groups สทส.1/1 and สทส.1/2 take the common subjects (codes 20000/20001/30000/30001, practice hours only) together, one teacher."""
import glob
import os
import tempfile

os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())

from app import conditions, loader, rules_th
from app.agent import run_agent
from app.assign import assign_teachers
from app.verify import verify

D = os.path.join(os.path.dirname(__file__), "fixtures", "judges_ds")


def _prob():
    files = [(os.path.basename(f), open(f, "rb").read()) for f in sorted(glob.glob(D + "/*.csv"))]
    prob, _ = loader.auto_load(files)
    return prob


def _apply(prob, text):
    acts, _ = rules_th.parse(prob, text)
    assert acts and acts[0]["action"] == "groups_joint_common", acts
    clean, err = conditions.validate(prob, acts[0])
    assert clean, err
    recs, _ = conditions.apply_conditions(prob, [clean], [])
    return clean, recs


def test_common_subjects_become_joint_by_code_and_practice_only():
    prob = _prob()
    clean, _ = _apply(prob, "สทส.1/1 กับ สทส.1/2 เรียนวิชาสามัญที่มีแต่คาบปฏิบัติรวมกัน")
    codes = sorted({prob.courses[i].code for i in clean["course_ids"]})
    assert codes == ["30000-1202", "30000-1221", "30000-1604", "30000-2002"]     # only the practice-only ones; 30000-1501 has theory
    assert all(prob.courses[i].joint.startswith("JS:" + prob.courses[i].code) for i in clean["course_ids"])
    assert not any(c.joint for c in prob.courses.values() if c.code.startswith("319") or c.code.startswith("31"))


def test_all_common_subjects_by_default_and_every_pair_when_no_group_is_named():
    prob = _prob()
    clean, _ = _apply(prob, "สทส.1/1 กับ สทส.1/2 เรียนวิชาสามัญรวมกัน")
    assert "30000-1501" in {prob.courses[i].code for i in clean["course_ids"]}          # the judges' / the user's example: สังคมไทยในยุคดิจิทัล
    assert not any(prob.courses[i].code.startswith("31") for i in clean["course_ids"])   # department subjects stay separate
    prob = _prob()
    clean, _ = _apply(prob, "กลุ่มเรียนที่เป็นคู่ (1/1 กับ 1/2, 1/3 กับ 1/4) เรียนวิชาสามัญรวมกัน")
    assert clean["pairs"] == [["G02", "G03"], ["G04", "G05"]]                            # G01 (ชทส.1, no section) stays alone


def test_revert_restores_and_one_teacher_counts_once_with_no_clash():
    prob = _prob()
    _, recs = _apply(prob, "สทส.1/1 กับ สทส.1/2 เรียนวิชาสามัญรวมกัน")
    assign_teachers(prob, seed=1, time_limit=10)
    for tag in {c.joint for c in prob.courses.values() if c.joint}:
        assert len({c.teacher_id for c in prob.courses.values() if c.joint == tag}) == 1
    assert len(prob.joint_followers()) == 5          # the five common subjects of G02+G03 (30000-1501 included)
    t = next(c.teacher_id for c in prob.courses.values() if c.code == "30000-1202")
    assert prob.teacher_periods(t) < sum(c.periods for c in prob.courses.values() if c.teacher_id == t)
    run = run_agent(prob, "cpsat", 1, 20)
    v = verify(prob, run.placements)
    assert v["conflicts"] == 0
    by = {}
    for p in run.placements:
        c = prob.courses[p.course_id]
        if c.joint:
            by.setdefault((c.joint, p.index), set()).add((p.day, p.start, p.room_id))
    assert by and all(len(s) == 1 for s in by.values())                          # same time, same room for both groups
    conditions.revert_condition(prob, recs[0])
    assert not any(c.joint for c in prob.courses.values())


def test_the_way_people_actually_say_it():
    prob = _prob()
    for t in ["สทส.1/1 กับ สทส.1/2 เรียนวิชาสามัญรวมกัน", "สทส 1/1 1/2 เรียนสามัญรวมกัน", "กลุ่ม สทส.1/1 และ 1/2 ให้เรียนวิชาสามัญร่วมกัน",
              "สทส 1/1 1/2 ให้ทำสามัญเรียนรวมกันไปเลย", "1/1 กับ 1/2 เรียนสามัญรวมกัน"]:
        acts, need = rules_th.parse(prob, t)
        assert [(a["action"], a["groups"]) for a in acts] == [("groups_joint_common", ["G02", "G03"])], t
    acts, need = rules_th.parse(prob, "ให้เรียนวิชาสามัญรวมกัน")
    assert [a["action"] for a in acts] == ["groups_joint_common"] and "groups" not in acts[0]   # no group named: every pair
    acts, need = rules_th.parse(prob, "สทส 1/1 เรียนสามัญรวมกัน")
    assert not acts and "กลุ่มไหน" in need                                          # one group only: it asks, it does not guess
    clean, _ = conditions.validate(prob, rules_th.parse(prob, "สทส 1/1 1/2 เรียนสามัญรวมกัน")[0][0])
    assert "{" not in clean["text"] and "สทส.1/1" in clean["text"]


def test_output_csv_preview_does_not_call_a_joint_class_a_clash():
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    files = [("files", (os.path.basename(f), open(f, "rb").read())) for f in sorted(glob.glob(D + "/*.csv"))]
    assert c.post("/api/auto/import", files=files, data={"start": "false"}).status_code == 200
    r = c.post("/api/assistant/chat", json={"messages": [{"role": "user", "content": "สทส 1/1 1/2 เรียนสามัญรวมกัน"}]}).json()
    assert c.post("/api/assistant/apply", json={"actions": r["actions"]}).status_code == 200
    j = c.post("/api/generate", json={"method": "cpsat", "seed": 1, "time_limit": 20}).json()["job_id"]
    import time
    while c.get(f"/api/jobs/{j}").json()["status"] == "running":
        time.sleep(0.5)
    d = c.get("/api/export/official/preview").json()
    ck = {x["label"]: x for x in d["checks"]}
    assert ck["ครูไม่ซ้อนคาบ"]["ok"] and ck["ห้องไม่ซ้อนคาบ"]["ok"] and ck["กลุ่มเรียนไม่ซ้อนคาบ"]["ok"]
    rows = [r for r in d["rows"] if r[0] in ("G02", "G03")]
    for sid in ("30000-1202", "30000-1221", "30000-1604", "30000-2002"):
        mine = [r for r in rows if r[3] == sid]
        assert mine and all(r[0] == "G02" for r in mine), mine         # a joint class is ONE row, under the pair's first group (the validator counts it once)
    assert len({(r[1], r[2]) for r in rows}) == len(rows)               # no period holds two rows of the pair


def test_it_is_the_default_for_an_official_data_set_and_can_be_removed():
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    files = [("files", (os.path.basename(f), open(f, "rb").read())) for f in sorted(glob.glob(D + "/*.csv"))]
    assert c.post("/api/auto/import", files=files, data={"start": "false"}).status_code == 200      # no condition typed by anybody
    conds = c.get("/api/conditions").json()
    mine = [x for x in conds if x["action"] == "groups_joint_common"]
    assert len(mine) == 2 and all("เรียนรวมเป็นคู่" in x["text"] for x in mine)      # the common subjects, then every other subject the pair registered identically
    from app.main import S
    assert sum(1 for x in S.problem.courses.values() if x.joint.startswith("JS:")) == 38          # 19 subjects x 2 groups: what the judges' validator counts once
    for x in mine:
        r = c.delete(f"/api/conditions/{x['id']}")
        assert r.status_code == 200, r.text
    assert not any(x.joint for x in S.problem.courses.values())


def test_data_imported_without_the_default_gets_it_when_generating_and_removal_sticks():
    from fastapi.testclient import TestClient
    from app.main import app, S
    import time
    c = TestClient(app)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    files = [("files", (os.path.basename(f), open(f, "rb").read())) for f in sorted(glob.glob(D + "/*.csv"))]
    assert c.post("/api/auto/import", files=files, data={"start": "false"}).status_code == 200
    for mine in [x for x in c.get("/api/conditions").json() if x["action"] == "groups_joint_common"]:
        assert c.delete(f"/api/conditions/{mine['id']}").status_code == 200
    j = c.post("/api/generate", json={"method": "cpsat", "seed": 1, "time_limit": 5}).json()["job_id"]
    while c.get(f"/api/jobs/{j}").json()["status"] == "running":
        time.sleep(0.5)
    assert not any(x["action"] == "groups_joint_common" for x in c.get("/api/conditions").json())     # removed on purpose: not put back
    # an older data set (imported before the default existed): the first generate adds it
    S.problem.defaults_off.clear()
    assert not S.conditions
    j = c.post("/api/generate", json={"method": "cpsat", "seed": 1, "time_limit": 5}).json()["job_id"]
    assert any(x["action"] == "groups_joint_common" for x in c.get("/api/conditions").json())
    while c.get(f"/api/jobs/{j}").json()["status"] == "running":
        time.sleep(0.5)
    assert sum(1 for x in S.problem.courses.values() if x.joint.startswith("JS:")) == 38


def test_moving_a_common_subject_by_hand_moves_both_groups_together():
    from app import editing
    prob = _prob()
    conds: list = []
    conditions.default_conditions(prob, conds)
    run = run_agent(prob, "cpsat", 1, 15)
    pl = next(p for p in run.placements if prob.courses[p.course_id].code == "30000-1202" and prob.courses[p.course_id].group_id == "G02")
    opts = editing.options_for(prob, run.placements, pl)
    assert opts, "a joint class should be movable to at least one free slot"
    day, start, room = opts[0]
    new, errs = editing.move(prob, run.placements, pl.course_id, pl.index, day, start, room)
    assert not errs, errs
    same = [p for p in new if prob.courses[p.course_id].code == "30000-1202" and p.index == pl.index]
    assert len(same) == 2 and {(p.day, p.start, p.room_id) for p in same} == {(day, start, room)}
    v = verify(prob, new)
    assert v["conflicts"] == 0
    assert all(c["ok"] for c in v["checks"] if "เรียนรวม" in c["label"])


def test_the_two_ways_of_joint_pairs_are_one_switch_over_ordinary_conditions():
    from fastapi.testclient import TestClient
    from app.main import app, S
    c = TestClient(app)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    files = [("files", (os.path.basename(f), open(f, "rb").read())) for f in sorted(glob.glob(D + "/*.csv"))]
    assert c.post("/api/auto/import", files=files, data={"start": "false"}).status_code == 200
    assert c.get("/api/joint-mode").json() == {"available": True, "mode": "all"}              # the default: what the judges' validator demands
    r = c.put("/api/joint-mode", json={"mode": "common"}).json()
    assert r["mode"] == "common" and sum(1 for x in S.problem.courses.values() if x.joint.startswith("JS:")) == 18   # only the 9 common subjects x 2 groups
    assert [x["action"] for x in r["conditions"]].count("groups_joint_common") == 1
    r = c.put("/api/joint-mode", json={"mode": "common"}).json()                              # asking again changes nothing
    assert r["mode"] == "common" and sum(1 for x in S.problem.courses.values() if x.joint.startswith("JS:")) == 18
    r = c.put("/api/joint-mode", json={"mode": "all"}).json()
    assert r["mode"] == "all" and sum(1 for x in S.problem.courses.values() if x.joint.startswith("JS:")) == 38
    assert c.put("/api/joint-mode", json={"mode": "bogus"}).status_code == 422
    assert TestClient(app).put("/api/joint-mode", json={"mode": "all"}).status_code in (401, 403)
    for x in [x for x in c.get("/api/conditions").json() if x["action"] == "groups_joint_common"]:
        c.delete(f"/api/conditions/{x['id']}")
    assert c.get("/api/joint-mode").json()["mode"] == "off"
    assert c.put("/api/joint-mode", json={"mode": "all"}).json()["mode"] == "all"             # back from off, removed defaults included
