"""Complete placement for tight data: sessions of free length, and the teacher chosen together with the time.

The ordinary model (cpsat.py) cuts every subject into blocks BEFORE solving (6 periods -> 4 + 2) and picks teachers BEFORE solving. When the
rooms are nearly full (95% of the room-periods used) neither choice can be taken back, and the solver ends with periods that fit nowhere
although a complete timetable exists. This model decides all three together, one yes/no per (subject of a group, day, period):

  - a subject meets at most ONCE a day, as one run of consecutive periods that stays on one side of a break and is at most `block` long
    (when the admin has opened Config.split_same_day: one run on each side of the break, still at most `block` periods a day in all),
  - how many periods it takes each day is left to the solver,
  - among the teachers who may teach it, exactly one is chosen (the earlier choice is only the starting guess).

Only courses whose block length is a policy of the system (not something the file states: Course.block_free) are free; every other
course keeps its blocks exactly as the ordinary model has them. Joint classes are not handled here (the caller falls back).
Used as a first try on tight data and as a rescue when the ordinary model could not place everything. Never trusted blindly: the caller
adopts the result only when EVERY period is placed, and the independent verifier still checks the final timetable.
"""
from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Optional

from ortools.sat.python import cp_model

from ..model import Placement, Problem, Unit, counts_as_practice
from .common import add_practice_cap, lunch_bounds

FLEX_DAY_MAX = 6   # a long free subject may take up to this many periods in one day (a 6+6 week), around lunch


@dataclass
class DenseResult:
    units: list                     # every unit of the new decomposition (uids 0..n-1)
    timed: list                     # [(unit, day, start)]
    teachers: dict                  # course id -> teacher id, for the courses whose teacher was chosen here
    placed: int = 0
    demand: int = 0
    seconds: float = 0.0
    status: str = ""
    notes: list = field(default_factory=list)


def free_courses(prob: Problem) -> list:
    """Courses that may have their sessions cut freely. A joint class (and anything locked) keeps its blocks; the other courses of the
    same data set are still free, so the pattern of a 12-period project can be searched together with the joint rule."""
    out = []
    for c in prob.courses.values():
        if getattr(c, "block_free", False) and not c.pin and not c.joint and c.periods >= 1 and (c.teacher_id or c.candidates):
            out.append(c.id)
    return out


def room_pressure(prob: Problem) -> float:
    """Highest share of any room type's weekly room-periods that the demand needs (1.0 = every room-period used)."""
    cfg = prob.config
    demand: dict = defaultdict(int)
    for c in prob.courses.values():
        demand[c.room_type] += c.periods
    worst = 0.0
    for rt, dem in demand.items():
        cap = sum(cfg.total_slots - len(r.unavailable) for r in prob.rooms.values() if r.type == rt)
        worst = max(worst, dem / cap if cap else 9.0)
    return worst


def solve_dense(prob: Problem, units: list, opts: dict, fixed, time_limit: float, workers: int, seed: int, cancel=None,
                tidy_seconds: float = 0.0, hint: Optional[list] = None, maximize: bool = False,
                hint_teachers: Optional[dict] = None) -> Optional[DenseResult]:
    """Try to place every period (maximize=False: all or nothing), or as many as possible (maximize=True, starting from `hint`, the
    placements already found, which may be moved). Returns None when it could not (the caller then keeps its own result)."""
    t0 = time.time()
    cfg = prob.config
    flex_ids = set(free_courses(prob))
    if not flex_ids:
        return None
    rooms_by_type = defaultdict(list)
    for r in prob.rooms.values():
        rooms_by_type[r.type].append((r.id, r.capacity))
    segs, cur = [], []
    for p in range(cfg.periods):
        if cfg.is_break(p):
            if cur:
                segs.append(cur)
            cur = []
        else:
            cur.append(p)
    if cur:
        segs.append(cur)

    lb = lunch_bounds(cfg)
    lunch_two = lb[0] if len(segs) == 2 and len(lb) == 1 else None   # a long subject may use both sides of ONE lunch break
    placed_expr: list = []         # expressions whose sum is the number of periods placed (maximize mode)
    shared_t = prob.joint_followers()
    m = cp_model.CpModel()
    tcov, gcov, hall = defaultdict(list), defaultdict(list), defaultdict(list)
    tday, gday = defaultdict(list), defaultdict(list)
    pday = defaultdict(list)       # (group, day, practice subject) -> literals, for a day that allows only n practice subjects
    placed_terms = []              # (weight, literal)
    starts_all = []                # literals that start a session (to keep sessions few)
    o: dict = {}
    y: dict = {}
    flex_demand = 0
    for cid in flex_ids:
        c = prob.courses[cid]
        g = prob.groups.get(c.group_id)
        if g is None:
            return None
        cands = [t for t in (c.candidates or []) if t in prob.teachers] if (c.candidates and (not c.teacher_id or c.auto_teacher)) else []
        if not cands:
            if c.teacher_id not in prob.teachers:
                return None
            cands = [c.teacher_id]
        ysel = {}
        if len(cands) > 1:
            for t in cands:
                ysel[t] = m.new_bool_var(f"y_{cid}_{t}")
                y[(cid, t)] = ysel[t]
            m.add_exactly_one(list(ysel.values()))
        cap = max(1, min(c.periods, c.block or c.periods))
        # a subject longer than its block may take more of one day (a 6+6 week): a run on each side of the lunch break, touching it
        longc = bool(lunch_two) and (cfg.lunch_join or cfg.split_same_day) and c.periods > cap
        day_cap = max(cap, min(c.periods, FLEX_DAY_MAX)) if longc else cap
        demand_here = c.periods
        flex_demand += demand_here
        day_all = []
        for d in range(cfg.days):
            lits_day = {}
            for p in range(cfg.periods):
                if cfg.is_break(p) or (d, p) in g.unavailable or (d, p) in c.forbid or (d, p) in cfg.blocked:
                    continue
                if all((d, p) in prob.teachers[t].unavailable for t in cands):
                    continue
                v = m.new_bool_var(f"o_{cid}_{d}_{p}")
                o[(cid, d, p)] = v
                lits_day[p] = v
            if not lits_day:
                continue
            for p, v in lits_day.items():
                gcov[(c.group_id, d, p)].append(v)
                hall[(c.room_type, prob.joint_size(c), d, p)].append(v)
                gday[(c.group_id, d)].append((1, v))
                if cfg.practice_cap and d in cfg.practice_cap and counts_as_practice(cfg, c):
                    pday[(c.group_id, d, c.id)].append(v)
                if len(cands) == 1:
                    tcov[(cands[0], d, p)].append(v)
                    tday[(cands[0], d)].append((1, v))
                else:
                    for t in cands:
                        if (d, p) in prob.teachers[t].unavailable:
                            m.add_bool_or([v.Not(), ysel[t].Not()])
                            continue
                        z = m.new_bool_var(f"z_{cid}_{t}_{d}_{p}")
                        m.add_bool_or([v.Not(), ysel[t].Not(), z])
                        tcov[(t, d, p)].append(z)
                        tday[(t, d)].append((1, z))
            if len(lits_day) > day_cap:
                m.add(sum(lits_day.values()) <= day_cap)
            if longc:
                # no stray single period: every taken period sits in a run of at least two
                for seg in segs:
                    for k, p in enumerate(seg):
                        if p in lits_day:
                            near = [lits_day[q] for q in (seg[k - 1] if k else None, seg[k + 1] if k + 1 < len(seg) else None) if q is not None and q in lits_day]
                            m.add_bool_or([lits_day[p].Not()] + near)
                # both sides of the break on one day only when the two runs are the end of the morning and the start of the afternoon
                side = []
                for seg in segs:
                    used = m.new_bool_var(f"us_{cid}_{d}_{seg[0]}")
                    mine = [lits_day[q] for q in seg if q in lits_day]
                    for v in mine:
                        m.add(used >= v)
                    if mine:
                        m.add(used <= sum(mine))
                    else:
                        m.add(used == 0)
                    side.append(used)
                pb, pa = lunch_two
                if pb in lits_day and pa in lits_day:
                    m.add_bool_or([side[0].Not(), side[1].Not(), lits_day[pb]])
                    m.add_bool_or([side[0].Not(), side[1].Not(), lits_day[pa]])
                else:
                    m.add(side[0] + side[1] <= 1)
            # one run a day: a period starts a run when it is taken and the one before it is not; at most one such start
            sts = []
            for seg in segs:
                seg_sts = []
                for k, p in enumerate(seg):
                    if p not in lits_day:
                        continue
                    prev = lits_day.get(seg[k - 1]) if k > 0 else None
                    if prev is None:
                        seg_sts.append(lits_day[p])         # nothing before it: taking it IS a start
                    else:
                        st = m.new_bool_var(f"st_{cid}_{d}_{p}")
                        m.add(st >= lits_day[p] - prev)
                        seg_sts.append(st)
                if (cfg.split_same_day or longc) and len(seg_sts) > 1:
                    m.add(sum(seg_sts) <= 1)                # opened by the admin, or a long subject: one run on each side of the break
                sts.extend(seg_sts)
            if not (cfg.split_same_day or longc) and len(sts) > 1:
                m.add(sum(sts) <= 1)
            starts_all.extend(sts)
            day_all.extend(lits_day.values())
        if day_all:
            if maximize:
                m.add(sum(day_all) <= demand_here)   # as many as fit: the objective below rewards every placed period
                placed_expr.append(sum(day_all))
            else:
                m.add(sum(day_all) == demand_here)   # complete or nothing: every period of the subject is placed
        elif maximize:
            continue   # nowhere to go this week: the subject stays unplaced and the rest is still placed
        else:
            return None   # a course with nowhere to go: the caller's own diagnosis is better

    # courses that keep their blocks: the ordinary start-time variables
    other = [u for u in units if u.course_id not in flex_ids]
    other_demand = 0
    xs: dict = {}
    joint_ref: dict = {}           # a joint class: the groups' units with the same (tag, index) meet at the same time, in one shared room
    seen_joint: dict = {}
    for u in other:
        cj = prob.courses[u.course_id].joint
        if cj:
            joint_ref[u.uid] = seen_joint.setdefault((cj, u.index), u.uid)
    for u in other:
        oo = opts[u.uid]
        c = prob.courses[u.course_id]
        other_demand += u.length
        if not oo.times:
            if maximize:
                continue
            return None
        vs = []
        for k, (d, s) in enumerate(oo.times):
            v = m.new_bool_var(f"x_{u.uid}_{k}")
            xs[(u.uid, k)] = v
            vs.append(v)
            for p in range(s, s + u.length):
                if c.id not in shared_t:   # one teacher teaching the class to two groups together is in the room once
                    tcov[(c.teacher_id, d, p)].append(v)
                gcov[(c.group_id, d, p)].append(v)
                if joint_ref.get(u.uid, u.uid) == u.uid:   # the first group of a joint class carries the room of everybody
                    hall[(c.room_type, prob.joint_size(c), d, p)].append(v)
            if c.id not in shared_t:
                tday[(c.teacher_id, d)].append((u.length, v))
            gday[(c.group_id, d)].append((u.length, v))
            if cfg.practice_cap and d in cfg.practice_cap and counts_as_practice(cfg, c):
                pday[(c.group_id, d, c.id)].append(v)
        if maximize:
            m.add_at_most_one(vs)
            placed_expr.append(u.length * sum(vs))
        else:
            m.add_exactly_one(vs)
    for uid, ref in joint_ref.items():
        if uid == ref:
            continue
        mine = {(d, s): xs[(uid, k)] for k, (d, s) in enumerate(opts[uid].times) if (uid, k) in xs}
        theirs = {(d, s): xs[(ref, k)] for k, (d, s) in enumerate(opts[ref].times) if (ref, k) in xs}
        for t in set(mine) | set(theirs):
            if t in mine and t in theirs:
                m.add(mine[t] == theirs[t])
            else:
                m.add((mine[t] if t in mine else theirs[t]) == 0)
    demand = flex_demand + other_demand

    for cov in (tcov, gcov):
        for lits in cov.values():
            if len(lits) > 1:
                m.add_at_most_one(lits)
    per_slot = defaultdict(dict)
    for (rt, need, d, p), lits in hall.items():
        per_slot[(rt, d, p)].setdefault(need, []).extend(lits)
    for (rt, d, p), by_need in per_slot.items():
        needs = sorted(by_need)
        prev_cap = None
        for n in needs:
            cap_rooms = sum(1 for rid, cap in rooms_by_type[rt] if cap >= n and (rid, d, p) not in fixed.r_busy)
            if cap_rooms == prev_cap:
                continue                   # the smaller group size already counts these periods against the same rooms
            prev_cap = cap_rooms
            lits = [v for nn in needs if nn >= n for v in by_need[nn]]
            if len(lits) > cap_rooms:
                m.add(sum(lits) <= cap_rooms)
    if cfg.group_max_per_day:
        for (gid, d), terms in gday.items():
            if sum(l for l, _ in terms) > cfg.group_max_per_day:
                m.add(sum(l * v for l, v in terms) <= cfg.group_max_per_day)
    if cfg.practice_cap:
        add_practice_cap(m, cfg, pday)
    tweek = defaultdict(list)
    for (tid, d), terms in tday.items():
        cap = prob.teachers[tid].max_per_day
        if sum(l for l, _ in terms) > cap:
            m.add(sum(l * v for l, v in terms) <= cap)
        tweek[tid].extend(terms)
    for tid, terms in tweek.items():
        wk = prob.teachers[tid].max_per_week
        if wk is not None and sum(l for l, _ in terms) > wk:
            m.add(sum(l * v for l, v in terms) <= wk)


    if hint:   # the timetable already found is the starting point: the search may move any of its placed periods
        hp = {(h.course_id, h.index): h for h in hint}
        covered: dict = defaultdict(set)
        for h in hint:
            for (d_, p_) in h.slots():
                covered[(h.course_id, d_)].add(p_)
        for (cid_, d_, p_), v in o.items():
            m.add_hint(v, 1 if p_ in covered.get((cid_, d_), ()) else 0)
        for (cid_, t_), v in y.items():
            m.add_hint(v, 1 if (hint_teachers or {}).get(cid_, prob.courses[cid_].teacher_id) == t_ else 0)
        by_uid = {u.uid: u for u in other}
        for (uid_, k_), v in xs.items():
            u_ = by_uid[uid_]
            h = hp.get((u_.course_id, u_.index))
            m.add_hint(v, 1 if h is not None and (h.day, h.start) == tuple(opts[uid_].times[k_]) else 0)
    if maximize and placed_expr:
        # every placed period outweighs any number of sessions; among equal placements fewer, longer sessions win (a project in 6+6
        # or 4+4+4 rather than in twelve fragments)
        m.maximize((len(starts_all) + 1) * sum(placed_expr) - (sum(starts_all) if starts_all else 0))
    sv = cp_model.CpSolver()
    sv.parameters.max_time_in_seconds = max(2.0, float(time_limit))
    sv.parameters.num_workers = workers
    sv.parameters.random_seed = int(seed)
    sv.parameters.log_search_progress = False

    import threading
    done = threading.Event()
    if cancel is not None:
        def _watch():
            while not done.is_set():
                if cancel.is_set():
                    sv.stop_search()
                done.wait(0.2)
        threading.Thread(target=_watch, daemon=True).start()
    try:
        st = sv.solve(m)
    finally:
        done.set()
    status = sv.status_name(st)
    if st not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return DenseResult([], [], {}, 0, demand, time.time() - t0, status, [f"dense: {status}"])

    def snapshot(solver):
        return ({k: bool(solver.value(v)) for k, v in o.items()}, {k: bool(solver.value(v)) for k, v in xs.items()},
                {k: bool(solver.value(v)) for k, v in y.items()})

    def snap_placed(sn):
        o_s, x_s, _y = sn
        out = [sum(1 for k, on in o_s.items() if on)]
        by_uid = {u.uid: u.length for u in other}
        out += [by_uid[uid] for (uid, _k), on in x_s.items() if on]
        return out

    snap = snapshot(sv)
    # second step: the same answer is kept as the hint and the number of sessions is lowered for a few seconds (fewer, longer sessions)
    left = float(time_limit) - (time.time() - t0)
    if maximize and sum(snap_placed(snap)) < demand:
        tidy_seconds = min(tidy_seconds, 1.0)   # not everything is placed yet: the seconds are worth more as another search than as fewer sessions
    if tidy_seconds > 0 and left > 3 and starts_all and not (cancel is not None and cancel.is_set()):
        if maximize and placed_expr:
            m.add(sum(placed_expr) >= sum(snap_placed(snap)))   # fewer sessions, but never fewer placed periods
        m.clear_hints()
        for k, v in o.items():
            m.add_hint(v, 1 if snap[0][k] else 0)
        m.minimize(sum(starts_all))
        sv2 = cp_model.CpSolver()
        sv2.parameters.max_time_in_seconds = max(1.0, min(float(tidy_seconds), left - 1))
        sv2.parameters.num_workers = workers
        sv2.parameters.random_seed = int(seed)
        done2 = threading.Event()
        if cancel is not None:
            def _watch2():
                while not done2.is_set():
                    if cancel.is_set():
                        sv2.stop_search()
                    done2.wait(0.2)
            threading.Thread(target=_watch2, daemon=True).start()
        try:
            st2 = sv2.solve(m)
        finally:
            done2.set()
        if st2 in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            snap = snapshot(sv2)
            status = sv2.status_name(st2)
    o_val, x_val, y_val = snap

    # decode: the sessions of the free courses (one run a day), the chosen start of every other unit, the chosen teachers
    new_units: list = []
    timed: list = []
    teachers: dict = {}
    taken = defaultdict(list)
    for (cc, dd, p), on in o_val.items():
        if on:
            taken[(cc, dd)].append(p)
    for cid in flex_ids:
        c = prob.courses[cid]
        idx = 0
        for d in range(cfg.days):
            ps = sorted(taken.get((cid, d), ()))
            runs, cur = [], []
            for q in ps:                      # one run a day, or one on each side of the break when the admin opened that
                if cur and q != cur[-1] + 1:
                    runs.append(cur)
                    cur = []
                cur.append(q)
            if cur:
                runs.append(cur)
            for run in runs:
                u = Unit(len(new_units), cid, idx, len(run))
                new_units.append(u)
                timed.append((u, d, run[0]))
                idx += 1
        chosen = [t for (cc, t), on in y_val.items() if cc == cid and on]
        if chosen:
            teachers[cid] = chosen[0]
    for u in other:
        oo = opts[u.uid]
        hit = next((oo.times[k] for k in range(len(oo.times)) if x_val.get((u.uid, k))), None)
        nu = Unit(len(new_units), u.course_id, u.index, u.length)
        new_units.append(nu)
        if hit is not None:
            timed.append((nu, hit[0], hit[1]))
    placed = sum(u.length for u, _d, _s in timed)
    return DenseResult(new_units, timed, teachers, placed, demand, time.time() - t0, status,
                       [f"dense: {status} {placed}/{demand} ({time.time() - t0:.1f}s), {len(new_units)} sessions"])
