"""Facts the admin tells the chat (role, advisor, room type) and the rules built on them (hours, every day, advisor-only)."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app import archives, assistant, conditions, sample  # noqa: E402
from app.loader import auto_load  # noqa: E402

FIX = os.path.join(os.path.dirname(__file__), "fixtures", "official_dataset.rar")


def _small():
    return auto_load(sample.sample_files("small"))[0]


def _apply(prob, acts, rec=None):
    rec = [] if rec is None else rec
    recs, skipped = conditions.apply_conditions(prob, acts, rec)
    return recs, rec


def test_advisor_column_of_the_real_data_is_matched_to_teachers():
    try:
        files, _ = archives.expand([("x.rar", open(FIX, "rb").read())])
    except archives.ArchiveError:
        pytest.skip("libarchive not available")
    prob, issues = auto_load(files)
    g = prob.groups["G1"]
    assert g.advisors == ["T07", "T01"] and "บังอร" in g.advisor_text
    assert any(i.kind == "advisors_read" for i in issues)


def test_match_teachers_drops_titles_and_surnames_and_reports_unknown_names():
    prob = _small()
    ids, bad = conditions.match_teachers(prob, "นางสมศรี ใจดี / นายวิชัย รักเรียน / นายไม่มี คนนี้")
    assert ids == ["T001", "T002"] and bad == ["นายไม่มี คนนี้"]


def test_role_fact_then_hours_for_that_role_and_undo():
    prob = _small()
    recs, rec = _apply(prob, [{"action": "teacher_role", "teachers": ["ครูสมศรี", "ครูวิชัย"], "role": "หัวหน้า", "dept": "คอมพิวเตอร์"}])
    assert recs and prob.teachers["T001"].role == "หัวหน้า" and prob.teachers["T002"].dept == "คอมพิวเตอร์"
    clean, err = conditions.validate(prob, {"action": "teacher_hours", "who": {"role": "หัวหน้า"}, "min": 18, "max": 24})
    assert clean and clean["teachers"] == ["T001", "T002"] and "18–24" in clean["text"], err
    recs2, rec = _apply(prob, [clean], rec)
    assert prob.teachers["T001"].min_per_week == 18 and prob.teachers["T001"].max_per_week == 24
    conditions.revert_condition(prob, recs2[0])
    assert prob.teachers["T001"].min_per_week is None and prob.teachers["T001"].max_per_week is None
    conditions.revert_condition(prob, recs[0])
    assert prob.teachers["T001"].role == "" and prob.teachers["T001"].dept == ""


def test_hours_for_a_role_nobody_has_says_who_to_name():
    prob = _small()
    clean, err = conditions.validate(prob, {"action": "teacher_hours", "who": {"role": "หัวหน้า"}, "min": 18})
    assert clean is None and "หัวหน้า" in err and "บอกก่อน" in err


def test_a_fact_and_a_rule_in_one_message_validate_together(monkeypatch):
    prob = _small()
    acts = [{"action": "teacher_role", "teachers": ["ครูสมศรี"], "role": "หัวหน้า"}, {"action": "teacher_hours", "who": {"role": "หัวหน้า"}, "max": 6}]
    ok, rej = assistant._validate_all(prob, acts)
    assert [a["action"] for a in ok] == ["teacher_role", "teacher_hours"] and not rej, rej
    assert prob.teachers["T001"].role == ""            # the real data is untouched until the user confirms


def test_every_day_group_advisor_room_type_and_subject_type():
    prob = _small()
    recs, rec = _apply(prob, [
        {"action": "group_advisor", "group": "ปวส.1/1", "teachers": ["ครูสมศรี", "ครูมานะ"]},
        {"action": "room_type", "rooms": ["LAB1"], "type": "คอมพิวเตอร์"},
        {"action": "teacher_every_day", "who": {"teacher": "ครูวิชัย"}}])
    assert prob.groups["G01"].advisors == ["T001", "T003"] and prob.rooms["L01"].type == "คอมพิวเตอร์" and prob.teachers["T002"].every_day
    clean, err = conditions.validate(prob, {"action": "subject_type", "subject": "การพัฒนาเว็บ", "room_type": "คอมพิวเตอร์"})
    assert clean and "ชนิด คอมพิวเตอร์" in clean["text"], err


def test_advisor_only_intersects_with_teach_rights_and_never_overrides_them():
    prob = _small()
    c = next(c for c in prob.courses.values() if c.group_id == "G01")
    c.candidates = ["T001", "T002"]
    _apply(prob, [{"action": "group_advisor", "group": "G01", "teachers": ["T002", "T005"]}])
    clean, err = conditions.validate(prob, {"action": "subject_advisor_only", "course_ids": [c.id]})
    assert clean and clean["plan"][c.id] == ["T002"], err
    recs, _ = _apply(prob, [clean])
    assert c.candidates == ["T002"] and c.teacher_id == "T002" and c.advisor_only
    conditions.revert_condition(prob, recs[0])
    assert c.candidates == ["T001", "T002"] and not c.advisor_only
    _apply(prob, [{"action": "group_advisor", "group": "G01", "teachers": ["T005"]}])
    clean, err = conditions.validate(prob, {"action": "subject_advisor_only", "course_ids": [c.id]})
    assert clean is None and "ขัดกัน" in err and "teach.csv" in err                     # names both sides, does not override
    g2 = _small()
    clean, err = conditions.validate(g2, {"action": "subject_advisor_only", "subject": "การพัฒนาเว็บ"})
    assert clean is None and "ครูที่ปรึกษา" in err                                      # no advisor known yet


def test_new_kinds_survive_save_and_load():
    from app.model import Problem
    prob = _small()
    _apply(prob, [{"action": "teacher_role", "teachers": ["ครูสมศรี"], "role": "หัวหน้า"}, {"action": "teacher_every_day", "who": {"teacher": "ครูสมศรี"}},
                  {"action": "teacher_hours", "who": {"teacher": "ครูสมศรี"}, "min": 5, "max": 9}, {"action": "group_advisor", "group": "G01", "teachers": ["T001"]}])
    q = Problem.from_dict(prob.to_dict())
    t = q.teachers["T001"]
    assert (t.role, t.every_day, t.min_per_week, t.max_per_week) == ("หัวหน้า", True, 5, 9) and q.groups["G01"].advisors == ["T001"]


# ---------------------------------------------------------------- the rules change real timetables (real competition example data)
@pytest.fixture
def real():
    try:
        files, _ = archives.expand([("x.rar", open(FIX, "rb").read())])
    except archives.ArchiveError:
        pytest.skip("libarchive not available")
    return auto_load(files)[0]


def _solve(prob, seconds=8):
    from app.agent import run_agent
    return run_agent(prob, "cpsat", 1, seconds)


def _load(prob, run):
    out = {}
    for pl in run.placements:
        t = prob.courses[pl.course_id].teacher_id
        out[t] = out.get(t, 0) + pl.length
    return out


def test_minimum_hours_changes_who_teaches(real):
    t = conditions.find_teacher(real, "ครูกรรัก")
    base = _load(real, _solve(real)).get(t.id, 0)
    _apply(real, [{"action": "teacher_hours", "who": {"teacher": "ครูกรรัก"}, "min": 7}])
    run = _solve(real)
    assert run.verification["ok"], run.verification
    assert _load(real, run).get(t.id, 0) >= 7, (base, _load(real, run))


def test_teacher_who_must_teach_every_day_does():
    prob = _small()
    t = conditions.find_teacher(prob, "ครูสมศรี")
    base = {pl.day for pl in _solve(prob, 6).placements if prob.courses[pl.course_id].teacher_id == t.id}
    _apply(prob, [{"action": "teacher_every_day", "who": {"teacher": "ครูสมศรี"}}])
    run = _solve(prob, 8)
    days = {pl.day for pl in run.placements if prob.courses[pl.course_id].teacher_id == t.id}
    assert len(days) == prob.config.days and run.verification["ok"], (base, days)
    assert any(c["key"] == "every_day" and c["ok"] for c in run.verification["checks"])


def test_every_day_is_proved_impossible_when_the_teacher_has_too_few_blocks(real):
    from app import filecheck
    _apply(real, [{"action": "teacher_every_day", "who": {"teacher": "ครูบังอร"}}])
    errs = [f["message"] for f in filecheck.feasibility(real) if f["level"] == "error"]
    assert any("บังอร" in e and "ช่วงเรียน" in e and "5 วัน" in e for e in errs), errs


def test_advisor_only_subject_is_taught_by_an_advisor(real):
    clean, err = conditions.validate(real, {"action": "subject_advisor_only", "subject": "กิจกรรมองค์การวิชาชีพ"})
    assert clean, err                                                 # advisors T07/T01; the subject's teachers are T07/T08 -> T07 only
    _apply(real, [clean])
    run = _solve(real)
    c = next(c for c in real.courses.values() if "กิจกรรม" in c.subject)
    assert c.teacher_id == "T07" and run.verification["ok"]
    assert any(x["key"] == "advisor" and x["ok"] for x in run.verification["checks"])


def test_room_type_fact_and_subject_type_send_the_subject_to_that_room(real):
    _apply(real, [{"action": "room_type", "rooms": ["6204"], "type": "คอมพิวเตอร์"},
                  {"action": "subject_type", "subject": "การพัฒนาไฮบริดแอปพลิเคชัน", "room_type": "คอมพิวเตอร์"}])
    run = _solve(real)
    c = next(c for c in real.courses.values() if "ไฮบริด" in c.subject)
    assert run.verification["ok"] and {pl.room_id for pl in run.placements if pl.course_id == c.id} == {"R6204"}


def test_impossible_minimums_are_proved_before_solving(real):
    from app import filecheck
    _apply(real, [{"action": "teacher_hours", "who": {"all": True}, "min": 18}])
    errs = [f["message"] for f in filecheck.feasibility(real) if f["level"] == "error"]
    assert any("162" in e and "42" in e for e in errs), errs
    # a teacher who can never reach the minimum, and one who cannot teach every day
    prob2 = real.__class__.from_dict(real.to_dict())
    prob2.teachers["T09"].min_per_week = 9
    prob2.teachers["T09"].every_day = True
    errs2 = " | ".join(f["message"] for f in filecheck.feasibility(prob2) if f["level"] == "error")
    assert "ปรารถนา" in errs2 and "ได้สูงสุด" in errs2 and "ทุกวัน" in errs2, errs2
    # a room type that no room has
    prob3 = real.__class__.from_dict(real.to_dict())
    next(iter(prob3.courses.values())).room_type = "สนาม"
    assert any("สนาม" in f["message"] for f in filecheck.feasibility(prob3) if f["level"] == "error")


def test_an_impossible_rule_is_flagged_in_the_proposal_before_confirming(monkeypatch, real):
    monkeypatch.setattr(assistant, "llm_available", lambda: True)
    monkeypatch.setattr(assistant, "call_llm_chat", lambda *a, **k: '{"type":"propose","text":"x","actions":[{"action":"teacher_hours","who":{"all":true},"min":18}]}')
    out = assistant.chat(real, [{"role": "user", "content": "ครูทุกคนต้องสอนอย่างน้อย 18 ชั่วโมง"}])
    w = out["actions"][0].get("warn", "")
    assert "ทำไม่ได้แน่นอน" in w and "162" in w, w
    assert all(t.min_per_week is None for t in real.teachers.values())          # the real data is untouched


def test_rule_parser_reads_facts_hours_and_every_day(real):
    from app import rules_th
    acts, _ = rules_th.parse(real, "ครูประจิตร์ เป็นหัวหน้าแผนก ให้แกสอนได้ไม่เกิน 6 ช.ม ต่อสัปดาห์")
    kinds = [a["action"] for a in acts]
    assert kinds[0] == "teacher_role" and acts[0]["role"] == "หัวหน้า" and "teacher_max_per_week" in kinds and acts[kinds.index("teacher_max_per_week")]["value"] == 6, acts
    acts, _ = rules_th.parse(real, "ครูทุกคนต้องสอนอย่างน้อย 18 ชั่วโมง")
    assert acts == [{"action": "teacher_hours", "who": {"all": True}, "min": 18}]
    acts, _ = rules_th.parse(real, "หัวหน้าต้องมีชั่วโมงสอน 18 – 24 ชั่วโมงต่อสัปดาห์")
    assert acts == [{"action": "teacher_hours", "who": {"role": "หัวหน้า"}, "min": 18, "max": 24}]
    acts, _ = rules_th.parse(real, "ครูแผนกคอมพิวเตอร์ทุกคนต้องมีชั่วโมงสอนทุกวัน")
    assert acts == [{"action": "teacher_every_day", "who": {"dept": "คอมพิวเตอร์"}}], acts


def test_explanation_of_a_minimum_shows_the_arithmetic(real):
    from app import explain
    out = assistant._rule_chat(real, [{"role": "user", "content": "ครูทุกคนต้องสอนอย่างน้อย 18 ชั่วโมง"}])
    ex = explain.build(real, ["ครูทุกคนต้องสอนอย่างน้อย 18 ชั่วโมง"], out)
    assert any("162" in k and "ทำไม่ได้แน่นอน" in k for k in ex["known"]), ex["known"]
    assert any(s["kind"] == "verb" and "ขั้นต่ำ" in s["means"] for s in ex["spans"])
