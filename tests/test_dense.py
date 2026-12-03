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
        sessions[(c.id, d)].append((s, u.length))
        assert u.length <= max(c.block or c.periods, dense.FLEX_DAY_MAX)   # a long subject may take up to 6 periods in a day (e.g. a 12-period project as 6+6)
        assert not any(cfg.is_break(p) for p in range(s, s + u.length)), "a session may not cross the break"
        for p in range(s, s + u.length):
            t_at[(tid, d, p)] += 1
            g_at[(c.group_id, d, p)] += 1
            per_slot[(d, p)] += 1
    assert all(n == 1 for n in t_at.values()), "a teacher in two places"
    assert all(n == 1 for n in g_at.values()), "a group in two places"
    for v in sessions.values():   # once a day, or (lunch_join, a long subject) the end of the morning plus the start of the afternoon
        a = sorted(v)[0]
        assert len(v) == 1 or (len(v) == 2 and cfg.is_break(a[0] + a[1])), "a subject meets once a day"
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


def test_split_same_day_is_off_by_default_and_opens_two_runs_a_day_when_asked():
    from app.solvers import dense as dn
    prob = _load()
    assert prob.config.split_same_day is False
    units = prob.units()

    def sessions_per_day(r):
        per = defaultdict(int)
        for u, d, _s in r.timed:
            per[(u.course_id, d)] += 1
        return max(per.values())
    r1 = dn.solve_dense(prob, units, build_options(prob, units), Fixed(), 40, 4, 7)
    assert sessions_per_day(r1) <= 2      # two only around the lunch break (lunch_join is on by default and holds a long subject to one day)
    per = defaultdict(list)
    for u, d, st in r1.timed:
        per[(u.course_id, d)].append((st, u.length))
    for v in per.values():
        if len(v) == 2:
            a, b = sorted(v)
            assert prob.config.is_break(a[0] + a[1]) and b[0] == a[0] + a[1] + 1, "split runs must meet at the lunch break"
    prob.config.split_same_day = True
    r2 = dn.solve_dense(prob, units, build_options(prob, units), Fixed(), 40, 4, 7)
    assert r2 is not None and r2.placed == r2.demand
    assert sessions_per_day(r2) <= 2          # at most one run on each side of the break


def _one_day_problem(split: bool):
    """One group, one day, a 4-period subject, but the group can only attend periods 1-2 and 6-7: it fits only as 2 + 2."""
    from app.model import Config, Course, Group, Problem, Room, Teacher
    cfg = Config(days=1, periods=8, break_after=[5], group_max_per_day=10)
    cfg.max_block = 4
    cfg.split_same_day = split
    prob = Problem(config=cfg)
    prob.teachers["T"] = Teacher("T", "ครู")
    prob.rooms["R"] = Room("R", "ห้อง", 40)
    g = Group("G", "กลุ่ม", 20)
    g.unavailable = {(0, 2), (0, 3), (0, 7)}      # periods 3, 4 and 8 (0-based 2, 3, 7)
    prob.groups["G"] = g
    c = Course("G|S", "วิชา", "G", "T", 4, block=4)
    c.block_free = True
    prob.courses[c.id] = c
    return prob


def test_two_parts_in_one_day_make_an_otherwise_impossible_day_possible():
    from app.solvers import dense as dn
    for split, expect in ((False, False), (True, True)):
        prob = _one_day_problem(split)
        units = prob.units()
        r = dn.solve_dense(prob, units, build_options(prob, units), Fixed(), 10, 1, 1)
        done = r is not None and r.placed == r.demand
        assert done is expect, (split, r and r.notes)


def test_whole_run_uses_the_two_parts_only_when_the_setting_is_on():
    from app import agent
    for split in (False, True):
        prob = _one_day_problem(split)
        r = agent.run_agent(prob, method="cpsat", seed=1, time_limit=10)
        placed = sum(p.length for p in r.placements)
        assert (placed == 4) is split, (split, placed, r.verification["checks"])
        if split:
            assert r.verification["conflicts"] == 0 and len(r.placements) == 2


def test_rubric_11_says_when_the_split_was_allowed_by_the_setting():
    from app import agent, rubric
    for split in (False, True):
        prob = _one_day_problem(split)
        r = agent.run_agent(prob, method="cpsat", seed=1, time_limit=10)
        if not split:
            continue
        it = next(x for x in rubric.evaluate(prob, r.placements, r.verification, r.metrics) if x["n"] == 11)
        assert it["status"] == "ok" and "ตามตั้งค่า" in it["detail"], it
