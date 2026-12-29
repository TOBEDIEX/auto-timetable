"""Teacher assignment: when the data lets the engine choose among eligible teachers.

A small CP-SAT model picks one teacher per course so that nobody exceeds their weekly cap
or the number of blocks they can physically fit into their free time, and the load is as even
as possible (the evener the load, the more room the timetable solver has). Courses whose
teacher is given in the data are never changed.
"""
from __future__ import annotations

import time
from collections import defaultdict

from ortools.sat.python import cp_model

from .model import Problem, piece_lengths


# Wishes at the assignment level. Above 400 x (courses that must change teacher) so the wish can win over staying put, below
# `under` (20000 per missing period) and `over` (100000 per extra period) so a minimum or a cap always comes first.
EVEN_W = 15000   # per hour between the busiest and the least busy teacher of the group
SAME_W = 3000    # per extra teacher a subject needs beyond one


def _free_runs(prob: Problem, t) -> list[list[int]]:
    """Per day, the lengths of maximal runs of consecutive periods the teacher could teach in."""
    cfg = prob.config
    runs = []
    for d in range(cfg.days):
        cur, out = 0, []
        for p in range(cfg.periods):
            if cfg.is_break(p) or (d, p) in t.unavailable:
                if cur:
                    out.append(cur)
                cur = 0
            else:
                cur += 1
        if cur:
            out.append(cur)
        runs.append(out)
    return runs


def _caps(prob: Problem, t):
    """(weekly period cap, {block length: max number of such blocks that physically fit})."""
    runs = _free_runs(prob, t)
    cfg = prob.config
    slots = sum(sum(r) for r in runs)
    day_caps = [min(t.max_per_day, sum(r)) for r in runs]
    cap = min(slots, sum(day_caps))
    if t.max_per_week:
        cap = min(cap, t.max_per_week)
    blocks = {}
    for L in range(1, cfg.periods + 1):
        n = 0
        for d, r in enumerate(runs):
            n += min(sum(x // L for x in r), t.max_per_day // L)
        blocks[L] = n
    return cap, blocks


def _lengths(c) -> dict:
    out = defaultdict(int)
    for ln in piece_lengths(c.periods, c.block):
        out[ln] += 1
    return out


def assign_teachers(prob: Problem, seed: int = 0, time_limit: float = 20.0, deterministic: bool = False) -> dict:
    free = [c for c in prob.courses.values() if c.candidates and (not c.teacher_id or c.auto_teacher)]
    stats = {"free": len(free), "assigned": 0, "overloaded": 0, "max_util": 0, "status": "NONE", "seconds": 0.0}
    if not free:
        return stats
    t0 = time.time()
    fixed_courses = [c for c in prob.courses.values() if c.teacher_id and not (c.candidates and c.auto_teacher)]
    # "JS:" joint classes: one teacher for all the groups, whose time counts once. `lead` is the course that carries the load.
    one_t = defaultdict(list)
    for c in prob.courses.values():
        if prob.joint_one_teacher(c.joint):
            one_t[c.joint].append(c)
    fixed_in_tag = {tag: [c for c in cs if c in fixed_courses] for tag, cs in one_t.items()}
    followers = set()
    for tag, cs in one_t.items():
        cs.sort(key=lambda c: c.id)
        fx = fixed_in_tag[tag]
        lead = fx[0] if fx else next((c for c in cs), None)
        followers |= {c.id for c in cs if c is not lead}
    skip_fixed = prob.joint_followers() | {c.id for c in fixed_courses if c.id in followers}
    caps = {tid: _caps(prob, t) for tid, t in prob.teachers.items()}
    fixed_load = defaultdict(int)
    fixed_blocks = defaultdict(lambda: defaultdict(int))
    for c in fixed_courses:
        if c.id in skip_fixed:
            continue
        fixed_load[c.teacher_id] += c.periods
        for L, n in _lengths(c).items():
            fixed_blocks[c.teacher_id][L] += n

    m = cp_model.CpModel()
    w = {}
    per_teacher = defaultdict(list)
    for c in free:
        lens = _lengths(c)
        opts = []
        for tid in c.candidates:
            if tid not in prob.teachers:
                continue
            cap, blocks = caps[tid]
            if all(blocks.get(L, 0) >= n for L, n in lens.items()):  # can this teacher ever fit this course?
                opts.append(tid)
        if not opts:  # nobody fits on paper: keep everyone, the overload penalty will sort it out
            opts = [t for t in c.candidates if t in prob.teachers]
        if not opts:
            continue
        vs = []
        for tid in opts:
            v = m.new_bool_var(f"w_{c.id}_{tid}")
            w[(c.id, tid)] = v
            vs.append(v)
            if c.id not in followers:
                per_teacher[tid].append((c, v, lens))
        m.add_exactly_one(vs)

    # a joint class meets all its groups at the same moment: two of its courses can never share a teacher
    by_joint = defaultdict(list)
    for c in prob.courses.values():
        if c.joint:
            by_joint[c.joint].append(c)
    free_ids = {c.id for c in free}
    for tag, cs in by_joint.items():
        if prob.joint_one_teacher(tag):
            continue
        for tid in prob.teachers:
            terms = [w[(c.id, tid)] if c.id in free_ids and (c.id, tid) in w else 1 for c in cs
                     if (c.id in free_ids and (c.id, tid) in w) or (c.id not in free_ids and c.teacher_id == tid)]
            if len(terms) > 1:
                m.add(sum(terms) <= 1)

    for tag, cs in one_t.items():   # one teacher for every group of the class
        fx = fixed_in_tag[tag]
        mine = [c for c in cs if c.id in free_ids]
        if fx:
            for c in mine:
                for tid in prob.teachers:
                    if (c.id, tid) in w and tid != fx[0].teacher_id:
                        m.add(w[(c.id, tid)] == 0)
        elif len(mine) > 1:
            for c in mine[1:]:
                for tid in prob.teachers:
                    a_, b_ = w.get((mine[0].id, tid)), w.get((c.id, tid))
                    if a_ is not None and b_ is not None:
                        m.add(a_ == b_)
                    elif a_ is not None:
                        m.add(a_ == 0)
                    elif b_ is not None:
                        m.add(b_ == 0)

    over_terms, util_vars, under_terms, change_terms = [], [], [], []
    for c in free:   # stability: keep the teacher the course already has unless a cap or minimum says otherwise
        cur = w.get((c.id, c.teacher_id))
        if cur is not None:
            change_terms.append(1 - cur)
    for tid, items in per_teacher.items():
        cap, blocks = caps[tid]
        cap_eff = max(1, cap)
        load = sum(c.periods * v for c, v, _ in items)
        base = fixed_load.get(tid, 0)
        over = m.new_int_var(0, 10000, f"over_{tid}")
        m.add(load + base <= cap + over)
        over_terms.append(over)
        for L in {L for _, _, lens in items for L in lens}:
            cnt = sum(lens[L] * v for _, v, lens in items if L in lens)
            over_b = m.new_int_var(0, 10000, f"overb_{tid}_{L}")
            m.add(cnt + fixed_blocks[tid].get(L, 0) <= blocks.get(L, 0) + over_b)
            over_terms.append(over_b * 4)
        lo = prob.teachers[tid].min_per_week
        if lo:   # a condition: at least this many periods. Softer than a cap (a cap is physics), far stronger than evenness.
            under = m.new_int_var(0, 10000, f"under_{tid}")
            m.add(load + base + under >= lo)
            under_terms.append(under)
        util = m.new_int_var(0, 5000, f"util_{tid}")
        m.add(util * cap_eff >= (load + base) * 1000)
        util_vars.append(util)
    peak = m.new_int_var(0, 5000, "peak")
    for u in util_vars:
        m.add(peak >= u)
    wish_terms = []
    even_ids = [tid for tid, t in prob.teachers.items() if t.even]
    if len(even_ids) >= 2:   # wish: the weekly hours of these teachers are close to each other
        loads = []
        for tid in even_ids:
            mine = per_teacher.get(tid, [])
            loads.append(sum(c.periods * v for c, v, _ in mine) + fixed_load.get(tid, 0))
        hi, lo_ = m.new_int_var(0, 10000, "even_hi"), m.new_int_var(0, 10000, "even_lo")
        for ld in loads:
            m.add(hi >= ld)
            m.add(lo_ <= ld)
        wish_terms.append(EVEN_W * (hi - lo_))
    by_subject = defaultdict(list)
    for c in prob.courses.values():
        if c.same_teacher:
            by_subject[c.code or c.subject].append(c)
    for key, cs in by_subject.items():   # wish: one teacher for the same subject in every group
        if len(cs) < 2:
            continue
        used = {}
        for c in cs:
            if c.id in free_ids and any((c.id, tid) in w for tid in prob.teachers):
                for tid in prob.teachers:
                    if (c.id, tid) in w:
                        u = used.setdefault(tid, m.new_bool_var(f"su_{key}_{tid}"))
                        m.add(u >= w[(c.id, tid)])
            elif c.teacher_id in prob.teachers:
                used[c.teacher_id] = 1
        if len(used) > 1:
            wish_terms.append(SAME_W * (sum(used.values()) - 1))
    peak_w = 100 if wish_terms else 1000   # the engine's own "keep utilisation low" taste gives way to what the admin asked for
    m.minimize(100000 * sum(over_terms) + 20000 * sum(under_terms) + 400 * sum(change_terms) + peak_w * peak + sum(util_vars) + sum(wish_terms))

    solver = cp_model.CpSolver()
    # the time follows the size: a balanced load is wanted, not a proof, and the user waits for this while the files load
    solver.parameters.max_time_in_seconds = max(2.0, min(float(time_limit), 1.5 + 0.02 * len(free)))
    solver.parameters.relative_gap_limit = 0.05  # an even-enough load is good enough; do not burn the whole budget
    solver.parameters.random_seed = int(seed)
    solver.parameters.num_workers = 1 if deterministic else 4
    status = solver.solve(m)
    if status == cp_model.UNKNOWN or status == cp_model.FEASIBLE and any(solver.value(x) > 0 for x in over_terms + under_terms):
        # The clock (a slow or busy machine) stopped it at a half-made choice that gives somebody more than fits: the timetable could not be
        # filled from that. Go on, starting from the teachers the courses have now, or else from what was found.
        if all((c.id, c.teacher_id) in w for c in free):
            start = {k: int(k[1] == prob.courses[k[0]].teacher_id) for k in w}
        else:
            start = {k: solver.value(v) for k, v in w.items()} if status == cp_model.FEASIBLE else {}
        for k, x in start.items():
            m.add_hint(w[k], x)
        solver.parameters.max_time_in_seconds = max(8.0, 4 * solver.parameters.max_time_in_seconds)
        status = solver.solve(m)
    stats["status"] = solver.status_name(status)
    if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        for c in free:
            for tid in c.candidates:
                v = w.get((c.id, tid))
                if v is not None and solver.value(v):
                    c.teacher_id = tid
                    c.auto_teacher = True
                    stats["assigned"] += 1
                    break
        stats["overloaded"] = sum(1 for o in over_terms if solver.value(o) > 0)
        stats["max_util"] = round(solver.value(peak) / 10)
    else:  # fall back to the least-loaded eligible teacher, one by one
        load = defaultdict(int, fixed_load)
        for c in sorted(free, key=lambda c: -c.periods):
            cand = [t for t in c.candidates if t in prob.teachers]
            if not cand:
                continue
            tid = min(cand, key=lambda t: load[t] / max(1, caps[t][0]))
            c.teacher_id, c.auto_teacher = tid, True
            load[tid] += c.periods
            stats["assigned"] += 1
    stats["seconds"] = round(time.time() - t0, 1)
    return stats
