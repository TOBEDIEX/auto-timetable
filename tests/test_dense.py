"""The dense model (sessions of free length, teacher chosen with the time) on the teacher's hard set H1:
40 groups, 1,904 periods, 37 rooms (94% of the room-periods needed). The ordinary model cannot place everything here."""
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from app.loader import auto_load
from app.solvers import dense
from app.solvers.common import build_options
from app.solvers.cpsat import Fixed

D = os.path.join(os.path.dirname(__file__), "fixtures", "h1_tight")


def _load():
    prob, _ = auto_load([(n, open(os.path.join(D, n), "rb").read()) for n in sorted(os.listdir(D))])
    return prob


def test_tight_set_is_detected_and_every_course_is_free():
    prob = _load()
    assert dense.room_pressure(prob) > 0.9
    assert len(dense.free_courses(prob)) == len(prob.courses)


def test_dense_places_every_period_with_valid_sessions():
    prob = _load()
    units = prob.units()
    r = dense.solve_dense(prob, units, build_options(prob, units), Fixed(), 60, 4, 42)
    assert r is not None and r.placed == r.demand == sum(c.periods for c in prob.courses.values()), r and r.notes
    cfg = prob.config
    t_at, g_at, per_slot = defaultdict(int), defaultdict(int), defaultdict(int)
    sessions = defaultdict(list)
    for u, d, s in r.timed:
        c = prob.courses[u.course_id]
        tid = r.teachers.get(c.id, c.teacher_id)
        assert tid in (c.candidates or [tid])
        sessions[(c.id, d)].append(u.length)
        assert u.length <= (c.block or c.periods)
        assert not any(cfg.is_break(p) for p in range(s, s + u.length)), "a session may not cross the break"
        for p in range(s, s + u.length):
            t_at[(tid, d, p)] += 1
            g_at[(c.group_id, d, p)] += 1
            per_slot[(d, p)] += 1
    assert all(n == 1 for n in t_at.values()), "a teacher in two places"
    assert all(n == 1 for n in g_at.values()), "a group in two places"
    assert all(len(v) == 1 for v in sessions.values()), "a subject meets once a day"
    assert max(per_slot.values()) <= len(prob.rooms)
    for c in prob.courses.values():
        assert sum(u.length for u, _d, _s in r.timed if u.course_id == c.id) == c.periods


def test_dense_proves_when_no_complete_timetable_exists():
    prob = _load()
    gid = next(iter(prob.groups))
    first = next(c for c in prob.courses.values() if c.group_id == gid)
    first.periods += 60          # one subject asks for more periods than the week has
    units = prob.units()
    r = dense.solve_dense(prob, units, build_options(prob, units), Fixed(), 30, 4, 1)
    assert r is None or r.status == "INFEASIBLE" or not r.timed


def test_greedy_fallback_keeps_the_group_day_cap():
    from app.solvers import cpsat
    prob = _load()
    units = prob.units()
    timed, _unp = cpsat._greedy_subset(prob, units, build_options(prob, units), Fixed(), 3)
    per = defaultdict(int)
    for u, d, _s in timed:
        per[(prob.courses[u.course_id].group_id, d)] += u.length
    assert max(per.values()) <= prob.config.group_max_per_day


def test_uncovered_blocks_follow_the_periods_that_are_missing():
    from app.model import Placement
    from app.solvers import cpsat
    prob = _load()
    units = prob.units()
    c = next(c for c in prob.courses.values() if c.periods >= 5)
    mine = [u for u in units if u.course_id == c.id]
    got = [Placement(c.id, 0, 0, 1, c.periods - mine[-1].length, "R1")]
    assert cpsat._uncovered(prob, mine, got) == [mine[-1].uid]
    assert cpsat._uncovered(prob, mine, []) == [u.uid for u in reversed(mine)]


def test_whole_run_on_the_tight_set_places_everything_without_a_clash():
    from app import agent
    prob = _load()
    r = agent.run_agent(prob, method="cpsat", seed=42, time_limit=40)
    assert r.verification["conflicts"] == 0 and r.verification["unplaced_courses"] == 0, r.verification["checks"]
    assert sum(p.length for p in r.placements) == sum(c.periods for c in prob.courses.values())
    assert r.seconds < 48
