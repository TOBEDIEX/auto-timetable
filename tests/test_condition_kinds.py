"""Every kind of condition: validate, apply, the solver honours it (checked by the independent verifier), undo restores the data."""
import copy
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from app import conditions, sample
from app.agent import run_agent
from app.loader import auto_load
from app.verify import verify


def _prob():
    return auto_load(sample.sample_files("small"))[0]


def _pick_pin(prob, course):
    for d in range(prob.config.days):
        for p in range(1, 5):
            c, err = conditions.validate(prob, {"action": "subject_pin", "course_ids": [course.id], "day": d, "period": p + 1})
            if c:
                return c
    raise AssertionError("no pinnable slot")


def test_validation_messages():
    prob = _prob()
    t = next(iter(prob.teachers.values()))
    bad = [
        ({"action": "room_unavailable", "room": "ไม่มีห้องนี้", "days": ["จันทร์"]}, "ไม่พบห้อง"),
        ({"action": "group_unavailable", "group": "ghost", "days": ["จันทร์"]}, "ไม่พบกลุ่ม"),
        ({"action": "block_time", "days": ["วันพรุ่งนี้"]}, "ไม่รู้จักวัน"),
        ({"action": "block_time", "days": ["ศุกร์"], "from": 9, "to": 3}, "คาบ"),
        ({"action": "subject_periods", "subject": "วิชาที่ไม่มี", "value": 2}, "ไม่พบวิชา"),
        ({"action": "teacher_replace", "from_teacher": t.id, "to_teacher": t.id}, "คนเดียวกัน"),
        ({"action": "teacher_max_per_week", "teacher": t.id, "value": -1}, "ระหว่าง"),
        ({"action": "drop_database"}, "ไม่รู้จัก"),
    ]
    for a, word in bad:
        c, err = conditions.validate(prob, a)
        assert c is None and word in err, (a, err)


def test_all_kinds_are_honoured_and_undoable():
    prob = _prob()
    original = copy.deepcopy(prob.to_dict())
    base = run_agent(prob, "cpsat", 42, 6)
    assert base.verification["conflicts"] == 0

    courses = list(prob.courses.values())
    c_cancel, c_pin, c_forbid, c_hours = courses[0], courses[1], courses[2], courses[3]
    g = prob.groups[courses[4].group_id]
    room = next(iter(prob.rooms.values()))
    t_week = prob.teachers[courses[5].teacher_id]
    t_rep = prob.teachers[courses[6].teacher_id]
    others = [t for t in prob.teachers.values() if t.id != t_rep.id and (not courses[6].candidates or t.id in courses[6].candidates)]
    pin = _pick_pin(prob, c_pin)

    actions = [
        {"action": "block_time", "days": ["ศุกร์"], "from": 11, "to": 12},
        {"action": "group_unavailable", "group": g.id, "days": ["พุธ"], "from": 1, "to": 4},
        {"action": "room_unavailable", "room": room.id, "days": ["จันทร์"]},
        {"action": "subject_periods", "course_ids": [c_cancel.id], "value": 0},
        {"action": "subject_periods", "course_ids": [c_hours.id], "value": max(1, c_hours.periods - 1)},
        pin,
        {"action": "subject_forbid", "course_ids": [c_forbid.id], "days": ["อังคาร"]},
        {"action": "teacher_max_per_week", "teacher": t_week.id, "value": 40},
    ]
    if others:
        actions.append({"action": "teacher_replace", "from_teacher": t_rep.id, "to_teacher": others[0].id,
                        "course_ids": [courses[6].id]})
    existing: list = []
    recs, skipped = conditions.apply_conditions(prob, actions, existing)
    assert len(recs) >= len(actions) - 1, skipped
    assert (4, 10) in prob.config.blocked and c_cancel.periods == 0 and prob.courses[c_pin.id].pin is not None

    # the same request again changes nothing
    again, sk = conditions.apply_conditions(prob, actions, existing)
    assert all(r["action"] in conditions.REPLACE_KINDS for r in again)  # adding slots twice is skipped; replaced limits are not stacked
    assert len(existing) == len(recs)

    imp = conditions.impact(prob, base.placements, actions[:4])
    assert imp is not None and imp["blocks"] >= 1 and imp["lines"]

    r = run_agent(prob, "cpsat", 42, 8)
    v = r.verification
    assert v["conflicts"] == 0, [c for c in v["checks"] if not c["ok"]]
    assert verify(prob, r.placements)["conflicts"] == 0
    for pl in r.placements:
        c = prob.courses[pl.course_id]
        slots = pl.slots()
        assert not any(s in prob.config.blocked for s in slots)
        assert not (c.group_id == g.id and any(d == 2 and p < 4 for d, p in slots))
        assert not (pl.room_id == room.id and pl.day == 0)
        assert c.id != c_cancel.id
        assert not (c.id == c_forbid.id and pl.day == 1)
        if c.id == c_pin.id and pl.index == 0:
            assert (pl.day, pl.start) == tuple(prob.courses[c_pin.id].pin)

    for rec in reversed(existing):  # undo everything
        conditions.revert_condition(prob, rec)
    assert prob.to_dict() == original


def test_newer_limit_replaces_older_and_undo_restores_original():
    prob = _prob()
    t = next(iter(prob.teachers.values()))
    original = t.max_per_day
    ex: list = []
    conditions.apply_conditions(prob, [{"action": "teacher_max_per_day", "teacher": t.id, "value": 2}], ex)
    conditions.apply_conditions(prob, [{"action": "teacher_max_per_day", "teacher": t.id, "value": 3}], ex)
    assert len(ex) == 1 and t.max_per_day == 3
    conditions.revert_condition(prob, ex[0])
    assert t.max_per_day == original


def test_save_and_load_keep_the_new_fields():
    from app.model import Problem
    prob = _prob()
    ex: list = []
    g = next(iter(prob.groups.values()))
    c = next(iter(prob.courses.values()))
    conditions.apply_conditions(prob, [{"action": "block_time", "days": ["ศุกร์"], "from": 12, "to": 12},
                                       {"action": "group_unavailable", "group": g.id, "days": ["จันทร์"], "from": 1, "to": 2},
                                       {"action": "subject_forbid", "course_ids": [c.id], "days": ["พุธ"]}], ex)
    back = Problem.from_dict(prob.to_dict())
    assert back.config.blocked == prob.config.blocked and back.groups[g.id].unavailable == prob.groups[g.id].unavailable
    assert back.courses[c.id].forbid == prob.courses[c.id].forbid


def test_room_assignment_fallback_with_closed_rooms_does_not_crash():
    """Regression: when best-fit fails and the exact assignment runs, rooms closed at that time have no variable."""
    from app.solvers.cpsat import assign_rooms
    prob = _prob()
    u = prob.units()[0]
    busy0 = {(r.id, 0, 0) for r in prob.rooms.values()}  # every room closed Monday period 1
    assign, failed = assign_rooms(prob, [(u, 0, 0)], busy0=busy0)
    assert assign == {} and failed == [u.uid]


def test_guide_slides_are_listed_in_natural_order(tmp_path, monkeypatch):
    import os, tempfile
    os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())
    from fastapi.testclient import TestClient
    from app import main
    d = tmp_path / "guide"
    d.mkdir()
    for n in ("guide-10.png", "guide-2.png", "guide-1.webp", "notes.txt"):
        (d / n).write_bytes(b"x")
    monkeypatch.setattr(main, "STATIC", tmp_path)
    c = TestClient(main.app)
    assert c.get("/api/guide").status_code == 401
    assert c.post("/api/login", json={"username": "student", "password": "student1234"}).status_code == 200
    names = [x["src"].split("/")[-1].split("?")[0] for x in c.get("/api/guide").json()]
    assert names == ["guide-1.webp", "guide-2.png", "guide-10.png"]


def test_defaults_keep_main_soft_terms_and_switch_long_run_off_for_big_data():
    from app.solvers import cpsat
    from app.solvers.common import DEFAULT_WEIGHTS
    assert DEFAULT_WEIGHTS["group_balance"] == 0 and DEFAULT_WEIGHTS["teacher_balance"] == 0 and DEFAULT_WEIGHTS["long_run"] == 1
    assert DEFAULT_WEIGHTS["group_gaps"] > 0 and DEFAULT_WEIGHTS["late"] > 0
    assert cpsat.LONG_RUN_MAX_UNITS == 400
