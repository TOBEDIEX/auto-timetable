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
    clean, _ = _apply(prob, "สทส.1/1 กับ สทส.1/2 เรียนวิชาสามัญรวมกัน")
    codes = sorted({prob.courses[i].code for i in clean["course_ids"]})
    assert codes == ["30000-1202", "30000-1221", "30000-1604", "30000-2002"]     # 30000-1501 has theory; 319xx are department subjects
    assert all(prob.courses[i].joint == "JS:" + prob.courses[i].code for i in clean["course_ids"])
    assert not any(c.joint for c in prob.courses.values() if c.code.startswith("319") or c.code.startswith("31"))


def test_all_common_subjects_when_asked():
    prob = _prob()
    clean, _ = _apply(prob, "สทส.1/1 กับ สทส.1/2 เรียนวิชาสามัญทั้งหมดรวมกัน")
    assert "30000-1501" in {prob.courses[i].code for i in clean["course_ids"]}


def test_revert_restores_and_one_teacher_counts_once_with_no_clash():
    prob = _prob()
    _, recs = _apply(prob, "สทส.1/1 กับ สทส.1/2 เรียนวิชาสามัญรวมกัน")
    assign_teachers(prob, seed=1, time_limit=10)
    for tag in {c.joint for c in prob.courses.values() if c.joint}:
        assert len({c.teacher_id for c in prob.courses.values() if c.joint == tag}) == 1
    assert len(prob.joint_followers()) == 4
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
