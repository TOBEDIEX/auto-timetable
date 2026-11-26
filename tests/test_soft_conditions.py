"""Wishes ("ถ้าเป็นไปได้"): honoured when possible, never at the price of an unplaced class, and a regenerate that keeps the old
timetable (stable) must still move blocks for them."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app import conditions  # noqa: E402
from app.agent import run_agent  # noqa: E402
from app.loader import auto_load  # noqa: E402
from test_joint_paper import paper_files  # noqa: E402


@pytest.fixture
def prob():
    return auto_load(paper_files())[0]


def _hits(prob, run, tid):
    t = prob.teachers[tid]
    return sum(1 for p in run.placements if prob.courses[p.course_id].teacher_id == tid
               for i in range(p.length) if (p.day, p.start + i) in t.avoid)


def _apply(prob, action):
    recs, skipped = conditions.apply_conditions(prob, [action], [])
    assert recs, skipped
    return recs[0]


def test_avoid_validates_and_reverts(prob):
    a, err = conditions.validate(prob, {"action": "teacher_avoid", "teacher": "ครูเมธา", "days": ["จันทร์"], "from": 1, "to": 4})
    assert a and a["soft"] and "ถ้าเป็นไปได้" in a["text"], err
    rec = _apply(prob, a)
    assert len(prob.teachers["T02"].avoid) == 4
    conditions.revert_condition(prob, rec)
    assert not prob.teachers["T02"].avoid


def test_avoid_survives_a_save_and_load(prob):
    _apply(prob, {"action": "teacher_avoid", "teacher": "T02", "days": ["จันทร์"], "from": 1, "to": 4})
    from app.model import Problem
    assert Problem.from_dict(prob.to_dict()).teachers["T02"].avoid == prob.teachers["T02"].avoid


def test_wish_moves_blocks_through_the_stable_path_and_places_everything(prob):
    first = run_agent(prob, "cpsat", 7, 8, deterministic=True)
    # ask to avoid exactly the times where T03 teaches now: a wish that needs real moves
    mine = [(p.day, p.start + i) for p in first.placements if prob.courses[p.course_id].teacher_id == "T03" for i in range(p.length)]
    assert mine
    prob.teachers["T03"].avoid |= set(mine[: len(mine) // 2])
    before = _hits(prob, first, "T03")
    assert before > 0
    second = run_agent(prob, "cpsat", 7, 10, deterministic=True, keep=list(first.placements))
    assert second.verification["ok"] and second.metrics["placed_periods"] == first.metrics["placed_periods"] == 102
    assert _hits(prob, second, "T03") < before            # stable path moved blocks for the wish
    moved = sum(1 for p in second.placements if (p.course_id, p.index, p.day, p.start) not in {(q.course_id, q.index, q.day, q.start) for q in first.placements})
    assert 0 < moved < 40                                  # ...but only some of them (the rest stayed)


def test_wish_never_beats_a_hard_rule(prob):
    """Avoiding EVERY slot of a teacher is only a wish: everything is still placed and verified."""
    every = {(d, p) for d in range(prob.config.days) for p in range(prob.config.periods) if not prob.config.is_break(p)}
    prob.teachers["T05"].avoid |= every
    r = run_agent(prob, "cpsat", 7, 8, deterministic=True)
    assert r.verification["ok"] and r.metrics["placed_periods"] == 102
    assert not any("avoid" in str(c.get("id", c.get("key", ""))) for c in r.verification["checks"])   # soft results are not hard checks


def test_no_wish_no_new_terms(prob):
    """With no wish set the model gets no extra variables or terms (small/medium/fixture hashes were identical before and after)."""
    from app.solvers import cpsat
    from app.solvers.common import build_options
    units = prob.units()
    base = cpsat._build(prob, units, build_options(prob, units), cpsat.DEFAULT_WEIGHTS, True)
    n0 = len(base.penalties)
    prob.teachers["T02"].avoid |= {(1, 1), (1, 2), (2, 1)}
    assert len(cpsat._build(prob, units, build_options(prob, units), cpsat.DEFAULT_WEIGHTS, True).penalties) > n0


# ---------------------------------------------------------------- soft_end ("ไม่เกิน 17:00 ถ้าเป็นไปได้")
def _fixture_problem():
    from app import archives
    path = os.path.join(os.path.dirname(__file__), "fixtures", "official_dataset.rar")
    return auto_load(archives.expand([("x.rar", open(path, "rb").read())])[0])[0]


def _late_days(prob, run, end=9):
    return len({(prob.courses[p.course_id].group_id, p.day) for p in run.placements if p.start + p.length > end})


def test_soft_end_validates_reverts_and_roundtrips(prob):
    a, err = conditions.validate(prob, {"action": "soft_end", "time": "17.00 น."})
    assert a and a["period"] == 10 and a["soft"], err
    rec = _apply(prob, a)
    assert prob.config.soft_end == 9
    from app.model import Problem
    assert Problem.from_dict(prob.to_dict()).config.soft_end == 9
    conditions.revert_condition(prob, rec)
    assert prob.config.soft_end is None
    assert conditions.validate(prob, {"action": "soft_end", "time": "ตอนเย็น"})[0] is None


def test_soft_end_gathers_the_unavoidable_late_classes_into_the_fewest_days_also_when_stable():
    prob = _fixture_problem()
    first = run_agent(prob, "cpsat", 7, 8, deterministic=True)
    assert _late_days(prob, first) == 2                       # nothing asked yet: the late tails are spread over 2 days
    _apply(prob, {"action": "soft_end", "time": "17:00"})
    direct = run_agent(prob, "cpsat", 7, 8, deterministic=True)
    stable = run_agent(prob, "cpsat", 7, 10, deterministic=True, keep=list(first.placements))
    for r in (direct, stable):
        assert r.verification["ok"] and r.metrics["placed_periods"] == 42
        assert _late_days(prob, r) == 1                       # the proven minimum (rubric #9 says "ขั้นต่ำที่เลี่ยงไม่ได้")
