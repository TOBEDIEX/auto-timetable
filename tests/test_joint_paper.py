"""The competition's paper input: 3 groups, computer-department teachers with positions and hour ranges, typed rooms and
subjects, and a scouts class where ALL groups meet together at the field on Wednesday 15:00-17:00."""
import csv
import io
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app import conditions, filecheck, official  # noqa: E402
from app.agent import run_agent  # noqa: E402
from app.loader import auto_load  # noqa: E402


def _csv(rows):
    b = io.StringIO()
    csv.writer(b, lineterminator="\n").writerows(rows)
    return b.getvalue().encode("utf-8")


def paper_files(with_columns=True):
    base = dict(official.sample_files())
    subs = [("S1", "วิชาการเขียนโปรแกรมคอมพิวเตอร์", 4, "ห้องคอมพิวเตอร์"), ("S2", "วิชาการพัฒนาโปรแกรมบนอุปกรณ์พกพา", 4, "ห้องคอมพิวเตอร์"),
            ("S3", "วิชาไมโครคอนโทรลเลอร์", 4, "ห้องคอมพิวเตอร์"), ("S4", "วิชาวงจรพัลส์และดิจิทัล", 4, "ห้องทฤษฎี"),
            ("S5", "วิชาอุปกรณ์อิเล็กทรอนิกส์และวงจร", 4, "ห้องทฤษฎี"), ("S6", "วิชาการใช้โปรแกรมคอมพิวเตอร์กราฟฟิก", 4, "ห้องคอมพิวเตอร์"),
            ("S7", "วิชาคณิตศาสตร์คอมพิวเตอร์", 2, "ห้องทฤษฎี"), ("S8", "วิชาภาษาไทย", 2, "ห้องทฤษฎี"), ("S9", "วิชาภาษาอังกฤษ", 2, "ห้องทฤษฎี"),
            ("S10", "วิชาวิทยาศาสตร์", 2, "ห้องทฤษฎี"), ("S11", "วิชาลูกเสือ", 2, "สนาม")]
    th = [["teacher_id", "teacher_name"] + (["ตำแหน่ง", "แผนก", "ชั่วโมงสอน", "เวลาไม่สะดวก"] if with_columns else []),
          ["T01", "ครูอภิชาต"] + (["หัวหน้าแผนก", "คอมพิวเตอร์", "18 – 24", ""] if with_columns else []),
          ["T02", "ครูเมธา"] + (["ครูประจำ", "คอมพิวเตอร์", "18 – 35", "จ.1-4;ศ.6-9"] if with_columns else []),
          ["T03", "ครูวิไล"] + (["ครูประจำ", "คอมพิวเตอร์", "18 – 35", ""] if with_columns else []),
          ["T04", "ครูอรยา"] + (["", "สามัญ", "", ""] if with_columns else []), ["T05", "ครูธนา"] + (["", "สามัญ", "", ""] if with_columns else []),
          ["T06", "ครูนฤมล"] + (["", "สามัญ", "", ""] if with_columns else [])]
    base["teacher.csv"] = _csv(th)
    base["student_group.csv"] = _csv([["group_id", "group_name", "student_count", "advisor"], ["G1", "ปวช.1/1", 18, "ครูอภิชาต"], ["G2", "ปวช.1/2", 17, "ครูเมธา"], ["G3", "ปวช.1/3", 15, "ครูวิไล"]])
    base["subject.csv"] = _csv([["subject_id", "subject_name", "theory", "practice", "credit"] + (["ห้องเรียน", "เรียนรวม", "เวลาเรียน"] if with_columns else [])] +
                               [[a, b, 0, c, c] + ([d, "ใช่" if a == "S11" else "", "วันพุธ 15.00 - 17.00" if a == "S11" else ""] if with_columns else []) for a, b, c, d in subs])
    teach = [["teacher_id", "subject_id"]] + [[t, v] for v in ("S1", "S2", "S3", "S4", "S5", "S6", "S7") for t in ("T01", "T02", "T03")]
    teach += [["T04", "S8"], ["T06", "S9"], ["T05", "S10"], ["T01", "S11"], ["T02", "S11"], ["T03", "S11"]]
    base["teach.csv"] = _csv(teach)
    base["register.csv"] = _csv([["group_id", "subject_id"]] + [[g, s[0]] for g in ("G1", "G2", "G3") for s in subs])
    base["room.csv"] = _csv([["room_id", "room_name"] + (["ประเภท", "capacity"] if with_columns else ["capacity"]),
                             *[[r, n] + ([t, c] if with_columns else [c]) for r, n, t, c in [("R1", "ห้องคอมพิวเตอร์ 1", "ห้องคอมพิวเตอร์", 20), ("R2", "ห้องคอมพิวเตอร์ 2", "ห้องคอมพิวเตอร์", 20),
                                                                                            ("R3", "ห้องทฤษฎี 1", "ห้องทฤษฎี", 20), ("R4", "ห้องทฤษฎี 2", "ห้องทฤษฎี", 20), ("F1", "สนามหญ้าหน้าเสาธง", "สนาม", 60)]]])
    return list(base.items())


@pytest.fixture
def prob():
    return auto_load(paper_files())[0]


def test_extra_columns_of_the_files_are_read(prob):
    t = prob.teachers["T02"]
    assert (t.role, t.dept, t.min_per_week, t.max_per_week) == ("ครูประจำ", "คอมพิวเตอร์", 18, 35) and len(t.avoid) == 8 and not t.unavailable   # เวลาไม่สะดวก = a wish
    assert prob.teachers["T01"].role == "หัวหน้าแผนก" and (prob.teachers["T01"].min_per_week, prob.teachers["T01"].max_per_week) == (18, 24)
    assert {r.name: r.type for r in prob.rooms.values()}["สนามหญ้าหน้าเสาธง"] == "สนาม"
    c = prob.courses["G1|S11"]
    assert c.joint == "J:S11" and c.room_type == "สนาม" and c.pin == (2, 7)
    assert prob.courses["G1|S1"].room_type == "ห้องคอมพิวเตอร์" and not prob.courses["G1|S1"].joint
    assert prob.groups["G2"].advisors == ["T02"]


def test_joint_scouts_meet_together_at_the_field_and_everything_is_placed(prob):
    conditions.apply_conditions(prob, [{"action": "subject_advisor_only", "subject": "วิชาลูกเสือ"}], [])
    run = run_agent(prob, "cpsat", 1, 15)
    assert run.verification["ok"] and run.metrics["placed_periods"] == run.metrics["demand_periods"] == 102, run.verification
    sc = [p for p in run.placements if prob.courses[p.course_id].joint]
    assert len(sc) == 3 and {(p.day, p.start, p.room_id) for p in sc} == {(2, 7, "F1")}      # one time, one room, Wednesday 15:00
    assert {prob.courses[p.course_id].teacher_id for p in sc} == {"T01", "T02", "T03"}        # each group's advisor
    assert any(c["key"] == "joint" and c["ok"] for c in run.verification["checks"])
    load = {}
    for p in run.placements:
        load[prob.courses[p.course_id].teacher_id] = load.get(prob.courses[p.course_id].teacher_id, 0) + p.length
    assert 18 <= load["T01"] <= 24 and 18 <= load["T02"] <= 35 and 18 <= load["T03"] <= 35, load
    mon_am = {(0, i) for i in range(4)} | {(4, i) for i in range(5, 9)}
    assert not any(p for p in run.placements if prob.courses[p.course_id].teacher_id == "T02" and set(p.slots()) & mon_am)   # her inconvenient times


def test_a_teacher_cap_added_after_the_upload_is_respected_by_the_next_run(prob):
    prob.teachers["T01"].max_per_week = None          # keep the department's total capacity roomy so only the new cap decides
    conditions.apply_conditions(prob, [{"action": "teacher_hours", "who": {"teacher": "ครูวิไล"}, "max": 28}], [])
    assert not any("ถูกกำหนดสอนมากกว่า" in f["message"] for f in filecheck.feasibility(prob) if f["level"] == "error")   # no false proof from auto-assigned teachers
    run = run_agent(prob, "cpsat", 1, 10)
    load = sum(c.periods for c in prob.courses.values() if c.teacher_id == "T03")
    assert load <= 28 and run.metrics["placed_periods"] == 102, load


def test_joint_condition_through_the_chat_kinds_and_its_checks(prob):
    p2 = auto_load(paper_files(with_columns=False))[0]
    clean, err = conditions.validate(p2, {"action": "subject_joint", "subject": "วิชาลูกเสือ"})
    assert clean and "เรียนรวม 3 กลุ่ม" in clean["text"] and "ยังไม่มีห้องชนิด" not in clean["text"], err
    recs, _ = conditions.apply_conditions(p2, [clean], [])
    assert {c.joint for c in p2.courses.values() if "ลูกเสือ" in c.subject} == {"J:S11"}
    conditions.revert_condition(p2, recs[0])
    assert not any(c.joint for c in p2.courses.values())
    p2.courses["G1|S11"].periods = 3
    clean, err = conditions.validate(p2, {"action": "subject_joint", "subject": "วิชาลูกเสือ"})
    assert clean is None and "ไม่เท่ากัน" in err
    clean, err = conditions.validate(p2, {"action": "subject_joint", "subject": "วิชาภาษาไทย", "groups": ["ปวช.1/1"]})
    assert clean is None and "อย่างน้อย 2" in err


def test_verifier_catches_a_joint_class_split_over_two_times(prob):
    from app.model import Placement
    from app.verify import verify
    pls = [Placement("G1|S11", 0, 2, 7, 2, "F1"), Placement("G2|S11", 0, 2, 7, 2, "F1"), Placement("G3|S11", 0, 3, 7, 2, "F1")]
    v = verify(prob, pls)
    j = next(c for c in v["checks"] if c["key"] == "joint")
    assert not j["ok"] and "พร้อมกัน" in j["details"][0]
    pls[2] = Placement("G3|S11", 0, 2, 7, 2, "F1")
    assert next(c for c in verify(prob, pls)["checks"] if c["key"] == "joint")["ok"]
    assert next(c for c in verify(prob, pls)["checks"] if c["key"] == "room")["ok"]           # three groups in one room: allowed for a joint class
    prob.rooms["F1"].capacity = 40
    assert not next(c for c in verify(prob, pls)["checks"] if c["key"] == "room_fit")["ok"]   # 50 students do not fit in 40


def test_subject_mentioned_without_the_word_subject_is_not_flagged(monkeypatch, prob):
    from app import assistant
    monkeypatch.setattr(assistant, "llm_available", lambda: True)
    monkeypatch.setattr(assistant, "call_llm_chat", lambda *a, **k: '{"type":"propose","text":"x","actions":[{"action":"subject_type","subject":"วิชาภาษาอังกฤษ","room_type":"ห้องทฤษฎี"}]}')
    out = assistant.chat(prob, [{"role": "user", "content": "ภาษาไทย ภาษาอังกฤษ ใช้ห้องทฤษฎี"}])
    assert out["actions"] and not out["actions"][0].get("warn"), out["actions"][0].get("warn")


def test_a_joint_class_with_too_few_teachers_is_proved_impossible(prob):
    for c in prob.courses.values():
        if c.joint:
            c.candidates = ["T01"]
            c.teacher_id = "T01"
            c.auto_teacher = False
    errs = [f["message"] for f in filecheck.feasibility(prob) if f["level"] == "error"]
    assert any("เรียนรวม" in e and "ครูคนเดียวกัน" in e for e in errs), errs
    for c in prob.courses.values():
        if c.joint:
            c.auto_teacher, c.teacher_id = True, ""
    errs = [f["message"] for f in filecheck.feasibility(prob) if f["level"] == "error"]
    assert any("เรียนรวม" in e and "มีครูที่สอนได้แค่ 1 คน" in e for e in errs), errs


def test_progress_lines_are_plain_words_and_describe_each_stage(prob):
    lines = []
    run = run_agent(prob, "cpsat", 1, 8, log=lambda k, t: lines.append((k, t)))
    text = " ".join(t for _k, t in lines)
    import re
    assert not re.search(r"CP-SAT|greedy|Genetic|seed|conflict|บล็อก|\bGA\b|preflight|workers", text, re.I), text
    for must in ("อ่านข้อมูลครบแล้ว", "กำลังหาที่ลงให้ครบ", "ตอนนี้วางได้" if "ตอนนี้วางได้" in text else "วางได้ครบทุกคาบแล้ว", "จัดห้อง", "ตรวจทุกคาบอีกรอบ"):
        assert must in text, (must, text)
    assert {k for k, _t in lines} >= {"plan", "act", "check"} and run.verification["ok"]


def test_a_joint_class_made_after_the_first_timetable_does_not_crash_when_the_groups_have_different_free_times():
    """Joining two groups whose teachers are free at different times used to stop the solver (a solver variable was used as a truth value)."""
    from app import conditions, sample
    from app.agent import run_agent
    from app.loader import auto_load
    prob = auto_load(sample.sample_files("small"))[0]
    by = {}
    for c in prob.courses.values():
        by.setdefault(c.subject, []).append(c)
    biggest = max(r.capacity for r in prob.rooms.values())
    s, a, b = next((s, cs[0], cs[1]) for s, cs in by.items() if len(cs) >= 2 and cs[0].periods == cs[1].periods and cs[0].block == cs[1].block
                   and prob.groups[cs[0].group_id].size + prob.groups[cs[1].group_id].size <= biggest)
    base = run_agent(prob, "cpsat", 1, 4)
    acts = [{"action": "teacher_unavailable", "teacher": a.teacher_id, "days": ["จันทร์"], "from": 1, "to": 12},
            {"action": "subject_joint", "subject": s, "groups": [a.group_id, b.group_id]}]
    good = [conditions.validate(prob, x)[0] for x in acts]
    assert all(good)
    conditions.apply_conditions(prob, good, [])
    r = run_agent(prob, "cpsat", 7, 6, keep=base.placements)
    assert r.verification["conflicts"] == 0
    seen = {}
    for p in r.placements:
        if p.course_id in (a.id, b.id):
            seen.setdefault(p.index, set()).add((p.day, p.start, p.room_id))
    assert seen and all(len(v) == 1 for v in seen.values()), seen      # both groups meet at the same time in the same room
