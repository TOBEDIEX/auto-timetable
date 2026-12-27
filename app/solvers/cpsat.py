"""CP-SAT (constraint programming) solver, two stages x two phases.

Stage 1 decides *when* every block is taught. Rooms are handled with a Hall-type
capacity constraint per room type and per size threshold (valid because the set of
rooms a block may use is nested: rooms with capacity >= group size), which keeps the
model small enough for hundreds of groups.
Stage 2 assigns concrete rooms (best-fit first, CP-SAT if best-fit gets stuck).

Stage 1 itself runs in two phases so large inputs stay tractable:
  A) placement only: maximise placed periods with no soft terms (small, fast model)
  B) full model: keep A's placement count as a floor, minimise soft penalties, warm
     started from A.
Every block may stay unplaced at a very large cost, so the model is never
"infeasible": if the data cannot be satisfied we still get the best partial timetable
plus a list of what could not be placed, and the agent explains why.
"""
from __future__ import annotations

import os
import re
import threading
import time
from collections import defaultdict
from typing import Optional

from ortools.sat.python import cp_model

from .stall import Stall
from ..model import Placement, Problem, counts_as_practice
from .common import BIG, DEFAULT_WEIGHTS, RUN_LIMIT, SolveResult, add_practice_cap, build_options, late_from, lunch_bounds, lunch_pairs


class Fixed:
    """Occupancy already decided by earlier batches (used for very large inputs)."""
    def __init__(self):
        self.t_busy: set = set()   # (teacher_id, day, period)
        self.r_busy: set = set()   # (room_id, day, period)
        self.t_day: dict = defaultdict(int)  # (teacher_id, day) -> periods already taught
        self.t_week: dict = defaultdict(int)  # teacher_id -> periods already taught this week

    def add(self, prob, pl):
        c = prob.courses[pl.course_id]
        if c.id in prob.joint_followers():   # taught together with another group by the same teacher: counted once, with the first
            for (d, p) in pl.slots():
                self.r_busy.add((pl.room_id, d, p))
            return
        for (d, p) in pl.slots():
            self.t_busy.add((c.teacher_id, d, p))
            self.r_busy.add((pl.room_id, d, p))
        self.t_day[(c.teacher_id, pl.day)] += pl.length
        self.t_week[c.teacher_id] += pl.length


LONG_RUN_MAX_UNITS = 400  # above this the long-run term only competes with gaps/late for polish time (measured), so it is off
AVOID_W = 40  # cost of one period in a time the teacher asked to avoid: above KEEP_WEIGHT, so a regenerate keeping the old timetable still moves the block
SOFT_END_DAY_W = 150  # plus this once for every (group, day) that still has a class after the wished end: late classes are gathered into few days
SOFT_END_W = 40  # cost of one period that starts at/after the wished end of the day (above spread 5 and group_gaps 7, above KEEP_WEIGHT)
EVERY_DAY_W = 300  # cost of a day without a class for a teacher who must teach every day (placing a period is worth 10000)
KEEP_WEIGHT = 15  # cost of moving one block away from the earlier timetable: a block moves only if that saves more than this
MAX_VARS = 60_000  # above this many start-time variables the problem is solved group-batch by group-batch
B_MIN_SECONDS = 8.0  # soft-polish budget once everything is placed: at least this ...
B_FACTOR = 1.5       # ... or this many times the time phase A took
DENSE_FIRST_AT = 0.90  # when the rooms are used this much, the dense model goes first (the ordinary one is tried first below it)


_tl = threading.local()


def set_notify(fn) -> None:
    """The caller (the agent) hands over a function that turns solver events into plain-language progress lines.
    Set per worker thread, so two jobs never talk into each other."""
    _tl.fn = fn


def _say(kind: str, **kw) -> None:
    fn = getattr(_tl, "fn", None)
    if fn is not None:
        try:
            fn(kind, kw)
        except Exception:
            pass


def _decoder(units, opts, x):
    """For the live board: [(course_id, index, day or None, start, length)] of every block of this model in the solution the
    callback holds now (None = not placed in it). Only real solver values: the page shows what the solver really has."""
    keys = [(u, [(k, tm) for k, tm in enumerate(opts[u.uid].times) if (u.uid, k) in x]) for u in units]

    def decode(cb):
        out = []
        for u, ks in keys:
            hit = next((tm for k, tm in ks if cb.value(x[(u.uid, k)])), None)
            out.append((u.course_id, u.index, hit[0] if hit else None, hit[1] if hit else 0, u.length))
        return out
    decode.size = sum(len(ks) for _u, ks in keys)
    return decode


class _Progress(cp_model.CpSolverSolutionCallback):
    def __init__(self, t0, cancel, sink, tag, total=0, decode=None, stall=None):
        super().__init__()
        self.stall = stall
        self.t0, self.cancel, self.sink, self.tag, self.total, self.decode = t0, cancel, sink, tag, total, decode
        self.fn = getattr(_tl, "fn", None)     # created in the worker thread; the callback itself runs in solver threads
        self.last, self.better, self.shown = 0.0, 0, 0.0
        n = getattr(decode, "size", 0)
        self.gap = 0.4 if n < 20000 else 1.2 if n < 120000 else None   # reading every value takes time on a big model: less often

    def on_solution_callback(self):
        if self.stall is not None:
            self.stall.better()
        self.sink.append((round(time.time() - self.t0, 2), self.tag, self.objective_value))
        self.better += 1
        now = time.time()
        if self.fn is not None and self.decode is not None and self.gap is not None and now - self.shown >= self.gap:
            self.shown = now
            try:
                self.fn("snapshot", {"stage": self.tag, "blocks": self.decode(self), "round": self.better})
            except Exception:
                pass
        if self.fn is not None and now - self.last >= (1.5 if self.tag == "A" else 2.5):
            self.last = now
            try:
                if self.tag == "A":
                    self.fn("placed", {"placed": max(0, int(round(-self.objective_value / BIG))), "total": self.total})
                else:
                    self.fn("polish", {"rounds": self.better})
            except Exception:
                pass
        if self.cancel is not None and self.cancel.is_set():
            self.stop_search()


def assign_rooms(prob: Problem, timed: list[tuple], workers: int = 4, seed: int = 0, busy0: Optional[set] = None,
                 prefer: Optional[dict] = None, kept_times: Optional[dict] = None, cancel=None, budget: float = 10.0):
    """Rooms for every timed block. A joint class (one session for several groups) gets ONE room big enough for all of
    its groups together, shared by every group of the session."""
    if not any(prob.courses[u.course_id].joint for u, _d, _s in timed):
        return _assign_rooms(prob, timed, workers, seed, busy0, prefer, kept_times, cancel, budget)
    first: dict = {}
    follower: dict = {}
    keep = []
    for t in timed:
        u, d, s = t
        cj = prob.courses[u.course_id].joint
        if cj:
            key = (cj, u.index, d, s)
            if key in first:
                follower[u.uid] = first[key]
                continue
            first[key] = u.uid
        keep.append(t)
    assign, failed = _assign_rooms(prob, keep, workers, seed, busy0, prefer, kept_times, cancel, budget)
    for uid, ref in follower.items():
        if ref in assign:
            assign[uid] = assign[ref]
        else:
            failed.append(uid)
    return assign, failed


def _assign_rooms(prob: Problem, timed: list[tuple], workers: int = 4, seed: int = 0, busy0: Optional[set] = None,
                  prefer: Optional[dict] = None, kept_times: Optional[dict] = None, cancel=None, budget: float = 10.0):
    """timed: [(unit, day, start)] -> ({uid: room_id}, [uids that got no room]).
    prefer: {(course_id, index): room_id} tried first, so a re-run keeps rooms where it can.
    kept_times: {(course_id, index): (day, start)} earlier times; blocks still at their old time are served first, so
    their old room is always free for them and only the blocks that really moved look for another room."""
    rooms_of = {}
    cache = {}
    for u, d, s in timed:
        c = prob.courses[u.course_id]
        key = (c.room_type, prob.joint_size(c))
        if key not in cache:
            cache[key] = sorted(prob.compatible_rooms(c), key=lambda r: (r.capacity, r.id))
        rooms_of[u.uid] = cache[key]
        want = (prefer or {}).get((u.course_id, u.index))
        if want and any(r.id == want for r in rooms_of[u.uid]):
            rooms_of[u.uid] = sorted(rooms_of[u.uid], key=lambda r: r.id != want)  # stable: preferred room first
    anchored = lambda t: bool(kept_times) and kept_times.get((t[0].course_id, t[0].index)) == (t[1], t[2])

    def best_fit(order):
        busy: set = set(busy0 or ())
        assign: dict[int, str] = {}
        failed = []
        day_rooms: dict = defaultdict(set)  # (group, day) -> rooms already used: a group prefers to stay in one room
        for u, d, s in order:
            slots = [(d, s + i) for i in range(u.length)]
            gid = prob.courses[u.course_id].group_id
            mine = day_rooms[(gid, d)]
            want = (prefer or {}).get((u.course_id, u.index))
            cands = sorted(rooms_of[u.uid], key=lambda r: (r.id != want, r.id not in mine))  # stable sort
            for r in cands:
                if all((r.id, *x) not in busy for x in slots):
                    for x in slots:
                        busy.add((r.id, *x))
                    assign[u.uid] = r.id
                    mine.add(r.id)
                    break
            else:
                failed.append(u.uid)
        return assign, failed

    order = sorted(timed, key=lambda t: (not anchored(t), -prob.joint_size(prob.courses[t[0].course_id]), -t[0].length, t[0].uid))
    assign, failed = best_fit(order)
    if failed:
        # the same rooms in the order of the clock: with rooms that fit everybody this never needs more rooms than the busiest moment
        # has blocks, so it places what the other order could not (rooms are tried for the biggest groups first within a moment)
        sweep = sorted(timed, key=lambda t: (not anchored(t), t[1], t[2], -prob.joint_size(prob.courses[t[0].course_id]), -t[0].length, t[0].uid))
        a2, f2 = best_fit(sweep)
        if len(f2) < len(failed):
            assign, failed = a2, f2
    if not failed or (cancel is not None and cancel.is_set()):
        return assign, failed       # (cancelled: the exact search is skipped, the best-fit answer is kept)

    # best-fit got stuck: solve the assignment exactly
    m = cp_model.CpModel()
    y = {}
    cover = defaultdict(list)
    by_uid = {u.uid: (u, d, s) for u, d, s in timed}
    for uid, (u, d, s) in by_uid.items():
        vs = []
        for r in rooms_of[uid]:
            if busy0 and any((r.id, d, s + i) in busy0 for i in range(u.length)):
                continue
            v = m.new_bool_var(f"y{uid}_{r.id}")
            y[(uid, r.id)] = v
            vs.append(v)
            for i in range(u.length):
                cover[(r.id, d, s + i)].append(v)
        if vs:
            m.add_at_most_one(vs)
    for lits in cover.values():
        if len(lits) > 1:
            m.add_at_most_one(lits)
    # place as many as possible first; among equal answers keep earlier rooms (and so avoid reshuffling every room)
    wants = {(uid, (prefer or {}).get((by_uid[uid][0].course_id, by_uid[uid][0].index))) for uid in by_uid}
    m.maximize(1000 * sum(y.values()) + sum(y[(uid, rid)] for uid, rid in wants if rid and (uid, rid) in y))
    sv = cp_model.CpSolver()
    sv.parameters.max_time_in_seconds = max(1.0, min(10.0, float(budget)))   # inside what is left of the user's time limit
    sv.parameters.num_workers = workers
    sv.parameters.random_seed = seed
    fallback = (assign, failed)
    stop = threading.Event()
    if cancel is not None:
        def _watch():
            while not stop.is_set():
                if cancel.is_set():
                    sv.stop_search()
                stop.wait(0.2)
        threading.Thread(target=_watch, daemon=True).start()
    try:
        st = sv.solve(m)
    finally:
        stop.set()
    if st not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return fallback             # no exact answer in time (or cancelled): the best-fit rooms stay, they are valid
    assign, failed = {}, []
    if st in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        for uid in by_uid:
            for r in rooms_of[uid]:
                if (uid, r.id) in y and sv.value(y[(uid, r.id)]):  # rooms closed at that time have no variable
                    assign[uid] = r.id
                    break
            else:
                failed.append(uid)
    else:
        failed = list(by_uid)
    return assign, failed


class _Model:
    pass


def wish_cost(prob: Problem, c, d: int, s: int, length: int) -> int:
    """Cost of putting this block here against the wishes: a time its teacher asked to avoid, a period at/after the wished end of day."""
    t = prob.teachers.get(c.teacher_id)
    avoid = t.avoid if t else ()
    end = prob.config.soft_end
    return sum(AVOID_W * ((d, p) in avoid) + (SOFT_END_W if end is not None and p >= end else 0) for p in range(s, s + length))


def join_options(prob: Problem, units, opts, pairs: set):
    """The options of the two pieces of every pair, cut down to the lunch-straddling places: one piece ends at the last period before the
    break, the other starts at the first period after it (either way round), on any day. Other units are left as they are."""
    cfg = prob.config
    out = dict(opts)
    by_c = defaultdict(list)
    for u in units:
        if u.course_id in pairs:
            by_c[u.course_id].append(u)
    for cid, us in by_c.items():
        if len(us) != 2:
            continue
        for u in us:
            allowed = set()
            for pb, pa in lunch_bounds(cfg):
                allowed.add(pb + 1 - u.length)   # ends at pb
                allowed.add(pa)                  # starts at pa
            o = opts[u.uid]
            out[u.uid] = type(o)([(d, s) for (d, s) in o.times if s in allowed], o.rooms) if o.times else o
    return out


def _build(prob: Problem, units, opts, w: dict, soft: bool, fixed: Optional[Fixed] = None, keep: Optional[dict] = None,
           freeze: Optional[set] = None, join_hard: Optional[set] = None):
    cfg = prob.config
    fixed = fixed or Fixed()
    rooms_by_type = defaultdict(list)
    for r in prob.rooms.values():
        rooms_by_type[r.type].append((r.id, r.capacity))

    # joint classes: units with the same (tag, index) are one session for several groups. The first is the reference: it
    # carries the room demand of everybody (combined head-count); the others follow its time and take no room of their own.
    joint_ref: dict = {}
    seen_joint: dict = {}
    for u in units:
        cj = prob.courses[u.course_id].joint
        if cj:
            ref = seen_joint.setdefault((cj, u.index), u.uid)
            joint_ref[u.uid] = ref
    M = _Model()
    m = cp_model.CpModel()
    x: dict = {}
    tcov, gcov = defaultdict(list), defaultdict(list)
    hall = defaultdict(list)
    tday = defaultdict(list)
    gday = defaultdict(list)
    pday = defaultdict(list)   # (group, day, practice subject) -> block literals (a capped day allows only n practice subjects per group)
    cday = defaultdict(list)
    placed_terms = []
    placeable = []
    late_terms = []
    keep_vars = []
    avoid_terms = []
    lf = late_from(cfg)
    late_gd = defaultdict(list)   # (group, day) -> blocks reaching the wished end of day
    shared_t = prob.joint_followers()   # taught together with another group by the same teacher: the teacher's time is taken once, by the first
    for u in units:
        o = opts[u.uid]
        if not o.times:
            continue
        c = prob.courses[u.course_id]
        g = prob.groups[c.group_id]
        vs = []
        want = keep.get((u.course_id, u.index)) if keep else None
        for k, (d, s) in enumerate(o.times):
            v = m.new_bool_var(f"x{u.uid}_{k}")
            x[(u.uid, k)] = v
            vs.append(v)
            if want == (d, s):
                keep_vars.append(v)
                if freeze and u.uid in freeze:
                    m.add(v == 1)  # local repair: this block stays exactly where it was
            for p in range(s, s + u.length):
                if c.id not in shared_t:
                    tcov[(c.teacher_id, d, p)].append(v)
                gcov[(c.group_id, d, p)].append(v)
                if joint_ref.get(u.uid, u.uid) == u.uid:   # a joint follower sits in the reference's room
                    hall[(c.room_type, prob.joint_size(c), d, p)].append(v)
            if c.id not in shared_t:
                tday[(c.teacher_id, d)].append((u.length, v))
            gday[(c.group_id, d)].append((u.length, v))
            if cfg.practice_cap and d in cfg.practice_cap and counts_as_practice(cfg, c):
                pday[(c.group_id, d, c.id)].append(v)
            wc = wish_cost(prob, c, d, s, u.length)
            if wc:
                avoid_terms.append(wc * v)
            if cfg.soft_end is not None and s + u.length > cfg.soft_end:
                late_gd[(c.group_id, d)].append(v)
            if soft:
                cday[(c.id, d)].append(v)
                n_late = sum(max(0, s + i - lf + 1) for i in range(u.length))
                if n_late:
                    late_terms.append(n_late * v)
        m.add_at_most_one(vs)
        placed_terms.append((u.length, sum(vs)))
        placeable.append(u.uid)

    for cov in (tcov, gcov):
        for lits in cov.values():
            if len(lits) > 1:
                m.add_at_most_one(lits)
    for uid, ref in joint_ref.items():   # a joint class: the same start for every group (a time one of them cannot take is closed for all)
        if uid == ref:
            continue
        mine = {(d, s): x[(uid, k)] for k, (d, s) in enumerate(opts[uid].times) if (uid, k) in x}
        theirs = {(d, s): x[(ref, k)] for k, (d, s) in enumerate(opts[ref].times) if (ref, k) in x}
        for t in set(mine) | set(theirs):
            if t in mine and t in theirs:
                m.add(mine[t] == theirs[t])
            else:
                m.add((mine[t] if t in mine else theirs[t]) == 0)   # (not `or`: a solver variable has no truth value)

    if join_hard:   # the two pieces of a pair share a day and sit on the two sides of the break (the options are already cut to those places)
        by_c = defaultdict(list)
        for u in units:
            if u.course_id in join_hard:
                by_c[u.course_id].append(u)
        for cid, us in by_c.items():
            if len(us) != 2:
                continue
            u0, u1 = us
            at = lambda u: {(d, s_): x[(u.uid, k)] for k, (d, s_) in enumerate(opts[u.uid].times) if (u.uid, k) in x}
            p0, p1 = at(u0), at(u1)
            for d in range(cfg.days):
                for pb, pa in lunch_bounds(cfg):
                    for k0, k1 in (((d, pb + 1 - u0.length), (d, pa)), ((d, pa), (d, pb + 1 - u1.length))):
                        a, b = p0.get(k0), p1.get(k1)
                        if a is not None and b is not None:
                            m.add(a == b)
                        elif a is not None:
                            m.add(a == 0)
                        elif b is not None:
                            m.add(b == 0)

    per_slot = defaultdict(dict)
    for (rt, need, d, p), lits in hall.items():
        per_slot[(rt, d, p)].setdefault(need, []).extend(lits)
    for (rt, d, p), by_need in per_slot.items():
        needs = sorted(by_need)
        for n in needs:
            lits = [v for nn in needs if nn >= n for v in by_need[nn]]
            cap_rooms = sum(1 for rid, cap in rooms_by_type[rt] if cap >= n and (rid, d, p) not in fixed.r_busy)
            if len(lits) > cap_rooms:
                m.add(sum(lits) <= cap_rooms)

    if cfg.group_max_per_day:  # a student group may study at most N periods per day
        for (gid, d), terms in gday.items():
            if sum(l for l, _ in terms) > cfg.group_max_per_day:
                m.add(sum(l * v for l, v in terms) <= cfg.group_max_per_day)
    if cfg.practice_cap:
        add_practice_cap(m, cfg, pday)
    penalties_every_day = []
    for (tid, d), terms in tday.items():   # a teacher who must teach every day: a day without a class costs EVERY_DAY_W
        if prob.teachers[tid].every_day and not fixed.t_day.get((tid, d), 0):
            miss = m.new_bool_var(f"ed_{tid}_{d}")
            m.add(sum(v for _l, v in terms) + miss >= 1)
            penalties_every_day.append(EVERY_DAY_W * miss)
    tweek = defaultdict(list)
    for (tid, d), terms in tday.items():
        cap = prob.teachers[tid].max_per_day - fixed.t_day.get((tid, d), 0)
        if sum(l for l, _ in terms) > cap:
            m.add(sum(l * v for l, v in terms) <= cap)
        tweek[tid].extend(terms)
    for tid, terms in tweek.items():  # weekly cap
        wk = prob.teachers[tid].max_per_week
        if wk is not None and sum(l for l, _ in terms) > wk - fixed.t_week.get(tid, 0):
            m.add(sum(l * v for l, v in terms) <= wk - fixed.t_week.get(tid, 0))
    penalties = list(penalties_every_day) + avoid_terms
    for (gid, d), vs in late_gd.items():
        ld = m.new_bool_var(f"ld_{gid}_{d}")
        for v in vs:
            m.add(ld >= v)
        penalties.append(SOFT_END_DAY_W * ld)
    for kv in keep_vars:  # stability: moving a block that could stay costs KEEP_WEIGHT (placement still wins: BIG)
        penalties.append(KEEP_WEIGHT * (1 - kv))
    if soft:
        for (cid, d), vs in cday.items():
            if len(vs) > 1:
                extra = m.new_int_var(0, len(vs), f"sp_{cid}_{d}")
                m.add(extra >= sum(vs) - 1)
                penalties.append(w["spread"] * extra)

        def add_gap_terms(cov, weight, tag):
            if weight <= 0:
                return
            by_res_day = defaultdict(dict)
            for (res, d, p), lits in cov.items():
                by_res_day[(res, d)][p] = lits
            for (res, d), per in by_res_day.items():
                occ = {}
                for p in range(cfg.periods):
                    if p in per:
                        b = m.new_bool_var(f"o_{tag}_{res}_{d}_{p}")
                        m.add(b == sum(per[p]))
                        occ[p] = b
                if len(occ) < 2:
                    continue  # one occupied period can never form a gap
                used = m.new_bool_var(f"u_{tag}_{res}_{d}")
                m.add(used <= sum(occ.values()))
                runs = []
                for p, b in occ.items():
                    m.add(used >= b)
                    run = m.new_bool_var(f"r_{tag}_{res}_{d}_{p}")
                    pp = p - 1
                    if cfg.is_break(pp):
                        pp -= 1  # a break (lunch) between two classes is not an idle gap
                    if pp in occ:
                        m.add(run >= b - occ[pp])
                    else:
                        m.add(run >= b)
                    runs.append(run)
                gaps = m.new_int_var(0, cfg.periods, f"gap_{tag}_{res}_{d}")
                m.add(gaps >= sum(runs) - used)
                penalties.append(weight * gaps)

        add_gap_terms(gcov, w["group_gaps"], "g")
        add_gap_terms(tcov, w["teacher_gaps"], "t")
        if late_terms and w["late"] > 0:
            penalties.append(w["late"] * sum(late_terms))

        def add_balance(per_day, weight, tag):
            """Lower the busiest day of each group/teacher: the weekly total is fixed, so this evens out the days."""
            if weight <= 0:
                return
            by_res = defaultdict(list)
            for (res, d), terms in per_day.items():
                by_res[res].append(terms)
            for res, days in by_res.items():
                if len(days) < 2:
                    continue
                peak = m.new_int_var(0, max(sum(l for l, _ in t) for t in days), f"pk_{tag}_{res}")
                for terms in days:
                    m.add(peak >= sum(l * v for l, v in terms))
                penalties.append(weight * peak)

        add_balance(gday, w.get("group_balance", 0), "g")
        add_balance(tday, w.get("teacher_balance", 0), "t")

        if w.get("long_run", 0) > 0:  # more than RUN_LIMIT back-to-back periods for a group
            win = RUN_LIMIT + 1
            by_gd = defaultdict(dict)
            for (gid, d, p), lits in gcov.items():
                by_gd[(gid, d)][p] = lits
            for (gid, d), per in by_gd.items():
                for p in per:
                    if all((p + i) in per for i in range(win)):
                        viol = m.new_bool_var(f"lr_{gid}_{d}_{p}")
                        m.add(viol >= sum(sum(per[p + i]) for i in range(win)) - RUN_LIMIT)
                        penalties.append(w["long_run"] * viol)

    placed_len = sum(l * s for l, s in placed_terms) if placed_terms else 0
    M.m, M.x, M.placed_len, M.penalties, M.placeable = m, x, placed_len, penalties, placeable
    M.total_len = sum(l for l, _ in placed_terms)
    if placed_terms:
        m.minimize((sum(penalties) if penalties else 0) - BIG * placed_len)
    return M


def _run(M, time_s, seed, workers, cancel, t0, progress, tag, decode=None):
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = max(2.0, float(time_s))
    solver.parameters.random_seed = int(seed)
    solver.parameters.num_workers = workers
    solver.parameters.log_search_progress = False
    done = threading.Event()
    if cancel is not None:
        # The progress callback only runs when the solver finds a better answer, so a cancel pressed between two answers was not seen
        # until the time limit. This watcher stops the search within a fraction of a second whatever the solver is doing. It asks
        # again every tick, because a request made before solve() has started would be lost.
        def _watch():
            while not done.is_set():
                if cancel.is_set():
                    solver.stop_search()
                done.wait(0.2)
        threading.Thread(target=_watch, daemon=True).start()
    try:
        with Stall(solver, enabled=tag == "B" and workers > 1) as stall:   # tidying up only; placing classes keeps its whole budget
            status = solver.solve(M.m, _Progress(t0, cancel, progress, tag, getattr(M, "total_len", 0), decode, stall))
    finally:
        done.set()
    return solver, status


def _hint_from_placements(units, opts, hint):
    hset = {(h.course_id, h.index): (h.day, h.start) for h in hint}
    out = {}
    for u in units:
        want = hset.get((u.course_id, u.index))
        for k, o in enumerate(opts[u.uid].times):
            out[(u.uid, k)] = 1 if o == want else 0
    return out


def _filter_opts(prob, units, opts, fixed: Fixed):
    """Drop start times that clash with teacher time already taken by earlier batches."""
    if not fixed.t_busy and not fixed.t_day:
        return opts
    out = {}
    for u in units:
        o = opts[u.uid]
        if not o.times:
            out[u.uid] = o
            continue
        c = prob.courses[u.course_id]
        tid = c.teacher_id
        cap = prob.teachers[tid].max_per_day
        ok = [(d, s) for (d, s) in o.times
              if fixed.t_day.get((tid, d), 0) + u.length <= cap
              and not any((tid, d, s + i) in fixed.t_busy for i in range(u.length))]
        out[u.uid] = type(o)(ok, o.rooms)
    return out


def _solve_subset(prob, units, opts, w, seed, time_limit, workers, hint, cancel, t0, progress, fixed: Fixed,
                  quick: bool = False, keep: Optional[dict] = None, freeze: Optional[set] = None, dense: bool = False,
                  info: Optional[dict] = None):
    """Two-phase CP-SAT over `units`. Returns (timed, unplaced_uids, notes, status_name, objective).
    When the dense model is adopted the sessions are cut differently from `units`: info["dense"] is set and the caller must
    work out what is unplaced from the placements (the uids of the returned timed units belong to the new cut)."""
    ok = (cp_model.OPTIMAL, cp_model.FEASIBLE)
    notes: list[str] = []
    opts = _filter_opts(prob, units, opts, fixed)
    started = time.time()
    unplaced = [u.uid for u in units if not opts[u.uid].times]

    # Phase A: place everything (no soft terms, small model)
    from . import dense as _dn
    use_dense = bool(dense) and not keep and not freeze and bool(_dn.free_courses(prob))
    # what comes after the search (rooms for every block, the checks) takes a few seconds on a big timetable: the limit counts all of it
    post = min(8.0, 2.0 + 0.04 * float(time_limit)) if len(units) > 300 else 0.0
    limit = float(time_limit) - post
    cancelled = lambda: cancel is not None and cancel.is_set()
    dres = None
    dense_final = None
    proved = {"no": False}

    def dense_try(budget: float, why: str, beat: Optional[int] = None, hint_pl: Optional[list] = None, hint_t: Optional[dict] = None, seed_add: int = 0):
        """The dense model (sessions of free length, teacher chosen with the time). Adopted when it places EVERY period, or, with `beat`
        (the periods the ordinary model placed), when it places more than that: it then starts from `hint_pl` and may move all of it."""
        _say("dense", why=why)
        r = _dn.solve_dense(prob, units, opts, fixed, budget, workers, seed + seed_add, cancel, tidy_seconds=min(12.0, 0.2 * limit if beat is not None else 0.1 * limit),
                            hint=hint_pl, maximize=beat is not None, hint_teachers=hint_t)
        proved["no"] = r is not None and beat is None and r.status == "INFEASIBLE"   # no complete timetable exists: more tries cannot find one
        if r is not None:
            notes.extend(r.notes)
        if r is not None and r.timed and (r.placed >= r.demand or (beat is not None and r.placed > beat)):
            return r
        return None

    if use_dense and _dn.room_pressure(prob) >= DENSE_FIRST_AT:   # nearly every room-period is needed: the fixed blocks cannot fit
        dres = dense_try((0.7 if _dn.room_pressure(prob) >= 0.95 else 0.5) * limit, "tight")   # the tighter, the longer it needs

    def classic_a(budget, hint_vals=None, use_opts=None, join=None):
        use_opts = use_opts or opts
        A = _build(prob, units, use_opts, w, False, fixed, keep, freeze, join)
        starting = dict(_hint_from_placements(units, use_opts, hint)) if hint else {}
        starting.update(hint_vals or {})         # one hint per variable: a repeated hint makes the model invalid
        for key, val in starting.items():
            if key in A.x:
                A.m.add_hint(A.x[key], val)
        _say("phaseA", units=len(units))
        solverA, stA = _run(A, budget, seed, workers, cancel, t0, progress, "A", _decoder(units, use_opts, A.x))
        vals, ln = None, 0
        if stA in ok:
            vals = {k: solverA.value(v) for k, v in A.x.items()}
            ln = int(round(solverA.value(A.placed_len))) if A.total_len else 0
        return A, solverA, stA, vals, ln

    joined = set()
    if dres is None:
        full = max(3.0, (0.7 if len(units) > 500 else 0.4) * limit - (time.time() - started))
        jp = lunch_pairs(prob, units) if not keep and not freeze else set()
        if jp and (limit - (time.time() - started) < max(3.5, 0.5 * limit) or _dn.room_pressure(prob) >= DENSE_FIRST_AT - 0.05):
            jp = set()   # too little time, or rooms so full that the pieces cannot be held to two places: not worth the seconds
        A = None
        if jp and not cancelled():
            # First try with every subject that is too long for the morning held to ONE day around lunch (the end of the morning + the
            # first period after it). Adopted only when it still places EVERY period. When the classes are too full for that, the same is
            # tried for the half of those subjects whose classes have the lightest week; otherwise the ordinary model below runs as before.
            load: dict = defaultdict(int)
            for c in prob.courses.values():
                load[c.group_id] += c.periods
            tries = [jp]
            if len(jp) >= 6:
                tries.append(set(sorted(jp, key=lambda cid: (load[prob.courses[cid].group_id], cid))[: len(jp) // 2]))
            required = sum(u.length for u in units if opts[u.uid].times)
            for ti, pset in enumerate(tries):
                if cancelled() or (ti and limit - (time.time() - started) < 10):
                    break
                _say("join", n=len(pset))
                jopts = join_options(prob, units, opts, pset)
                t_j0 = time.time()
                Aj, solverJ, stJ, vJ, lJ = classic_a(min(3.0, max(2.0, 0.3 * full)) if use_dense else max(3.0, (0.2 if ti else 0.3) * full), None, jopts, pset)
                notes.append(f"J{ti + 1}={solverJ.status_name(stJ)} {lJ}/{Aj.total_len} ({time.time() - started:.1f}s)")
                good = stJ in ok and lJ >= required and lJ >= Aj.total_len
                _say("join_done", ok=bool(good), n=len(pset), seconds=round(time.time() - t_j0, 1))
                full = max(3.0, full - (time.time() - t_j0))
                if good:
                    A, solverA, stA, a_vals, a_len = Aj, solverJ, stJ, vJ, lJ
                    opts, joined = jopts, set(pset)
                    break
        if A is None:
            A, solverA, stA, a_vals, a_len = classic_a(min(4.0, max(2.0, 0.15 * limit)) if use_dense else full)   # a quick ordinary answer: the start and the number to beat
        if use_dense and a_len < sum(u.length for u in units) and not cancelled() and limit - (time.time() - started) > 6:   # (blocks with no possible start are not in A.total_len)
            notes.append(f"A={solverA.status_name(stA)} {a_len}/{A.total_len} ({time.time() - started:.1f}s) → ลองตัวจัดแบบตัดคาบเองและเลือกครูไปพร้อมกัน")
            a_pl = [Placement(u.course_id, u.index, d_, s_, u.length, "") for u in units for k_, (d_, s_) in enumerate(opts[u.uid].times)
                    if a_vals and a_vals.get((u.uid, k_))] if a_vals else None
            dres = dense_try(min(0.4 * limit, limit - (time.time() - started) - 3), "incomplete", beat=a_len, hint_pl=a_pl)
            # not complete yet and time is left: go on from what it found (every placed period may move) until it is complete or the
            # time left is only what the polish and the rooms need
            for _round in range(5):
                if dres is None or dres.placed >= dres.demand or cancelled():
                    break
                time_left = limit - (time.time() - started)
                if time_left < 7:
                    break
                prev = dres
                nxt = dense_try(min(0.5 * time_left, time_left - 4), "improve", beat=prev.placed,
                                hint_pl=[Placement(u.course_id, u.index, d_, s_, u.length, "") for u, d_, s_ in prev.timed], hint_t=prev.teachers,
                                seed_add=101 * (_round + 1))   # another seed each round: a different part of the search space
                if nxt is not None:
                    dres = nxt
            left = full - (time.time() - started)
            if dres is None and not cancelled() and not proved["no"] and left > 3:
                # it could not do better: go on with the ordinary model for what is left, keeping the better of the two answers
                A2, solver2, st2, vals2, len2 = classic_a(left, a_vals)
                if st2 in ok and len2 >= a_len:
                    A, solverA, stA, a_vals, a_len = A2, solver2, st2, vals2, len2
    if dres is not None:
        if info is not None:
            info["dense"] = True
        for cid, tid in dres.teachers.items():
            prob.courses[cid].teacher_id = tid
        if cancelled():             # stopped: the complete answer already found is returned as it is, nothing more is built
            notes.append("ยกเลิก: ใช้ผลที่ได้ตอนนี้")
            return list(dres.timed), [], notes, "CANCELLED_PLACED", None
        units = dres.units
        opts = build_options(prob, units)
        hint2 = [Placement(u.course_id, u.index, d, s_, u.length, "") for u, d, s_ in dres.timed]
        # the complete answer of the dense model IS phase A: it is not solved again with the ordinary model (that could only lose
        # periods); the soft polish below starts from it and the dense answer stays when the polish finds nothing better
        dense_final = list(dres.timed)
        a_total = a_len = sum(u.length for u in units)
        a_demand = dres.demand        # what the courses ask for in all: the sessions above are only the placed ones
        a_vals = dict(_hint_from_placements(units, opts, hint2))
        A, solverA, stA = None, None, cp_model.FEASIBLE
    else:
        a_total = a_demand = A.total_len
    notes.append(f"A={'DENSE' if dense_final is not None else solverA.status_name(stA)} {a_len}/{a_demand} ({time.time() - started:.1f}s)")
    _say("phaseA_done", placed=a_len, total=a_demand, seconds=round(time.time() - started, 1))

    chosen, status_name, soft_ok = None, ("PLACED_NO_SOFT_OPT" if dense_final is not None else solverA.status_name(stA)), False
    run_b = stA in ok and not (cancel is not None and cancel.is_set()) and time.time() - started < limit - 2
    if run_b:
        B = _build(prob, units, opts, w, True, fixed, keep, freeze, joined or None)
        B.m.add(B.placed_len >= a_len)
        for key, val in (a_vals or {}).items():
            B.m.add_hint(B.x[key], val)
        remaining = limit - (time.time() - started)
        if quick and a_len == a_total:
            # everything is placed already: polishing the soft terms gets a budget proportional to the
            # time it took to place, instead of burning the whole limit
            remaining = min(remaining, max(B_MIN_SECONDS, B_FACTOR * (time.time() - started)))
        _say("phaseB", seconds=round(remaining))
        solverB, stB = _run(B, remaining, seed, workers, cancel, t0, progress, "B", _decoder(units, opts, B.x))
        notes.append(f"B={solverB.status_name(stB)} ({time.time() - started:.1f}s)")
        if stB in ok:
            chosen, status_name, soft_ok = (solverB, B), solverB.status_name(stB), True
    if chosen is None and dense_final is not None:
        return dense_final, unplaced, notes, status_name, None
    if chosen is None and stA in ok:
        chosen = (solverA, A)
        if stA == cp_model.OPTIMAL and run_b:
            status_name = "PLACED_NO_SOFT_OPT"  # complete placement, soft terms not improved in time
    if chosen is None:
        timed_g, unp_g = _greedy_subset(prob, units, opts, fixed, seed)
        notes.append(f"CP-SAT ไม่พบคำตอบทันเวลา ใช้ greedy กับชุดนี้แทน (วาง {len(timed_g)}/{len(timed_g) + len(unp_g)} บล็อก)")
        return timed_g, unplaced + unp_g, notes, "GREEDY_FALLBACK", None
    solver, M = chosen
    timed = []
    for u in units:
        o = opts[u.uid]
        if not o.times:
            continue
        hit = next((tm for k, tm in enumerate(o.times) if solver.value(M.x[(u.uid, k)])), None)
        if hit is None:
            unplaced.append(u.uid)
        else:
            timed.append((u, hit[0], hit[1]))
    return timed, unplaced, notes, status_name, solver.objective_value if soft_ok else None


def _uncovered(prob, units, placements) -> list:
    """uids of the original blocks that the placements leave uncovered (a course short of k periods leaves its last blocks)."""
    got: dict = defaultdict(int)
    for pl in placements:
        got[pl.course_id] += pl.length
    by_course: dict = defaultdict(list)
    for u in units:
        by_course[u.course_id].append(u)
    out = []
    for cid, us in by_course.items():
        short = sum(u.length for u in us) - got.get(cid, 0)
        for u in reversed(us):
            if short <= 0:
                break
            out.append(u.uid)
            short -= u.length
    return out


def _greedy_subset(prob, units, opts, fixed: Fixed, seed: int):
    """First-fit for one batch while honouring teacher/room time taken by earlier batches.
    Returns ([(unit, day, start)], [unplaced uids]); concrete rooms are assigned afterwards."""
    import random
    rng = random.Random(seed)
    t_busy, g_busy = set(fixed.t_busy), set()
    r_taken: set = set()  # (room, day, period) reserved within this batch
    t_day = defaultdict(int, fixed.t_day)
    g_day = defaultdict(int)
    g_cap = prob.config.group_max_per_day or 10 ** 6
    timed, unplaced = [], []
    for u in sorted(units, key=lambda u: (len(opts[u.uid].times), -u.length, u.uid)):
        o = opts[u.uid]
        if not o.times:
            unplaced.append(u.uid)
            continue
        c = prob.courses[u.course_id]
        cap = prob.teachers[c.teacher_id].max_per_day
        times = list(o.times)
        rng.shuffle(times)
        for (d, s_) in times:
            slots = [(d, s_ + i) for i in range(u.length)]
            if t_day[(c.teacher_id, d)] + u.length > cap or g_day[(c.group_id, d)] + u.length > g_cap:
                continue
            if any((c.teacher_id, *x) in t_busy or (c.group_id, *x) in g_busy for x in slots):
                continue
            room = next((r for r in o.rooms
                         if all((r, *x) not in fixed.r_busy and (r, *x) not in r_taken for x in slots)), None)
            if room is None:
                continue
            for x in slots:
                t_busy.add((c.teacher_id, *x)); g_busy.add((c.group_id, *x)); r_taken.add((room, *x))
            t_day[(c.teacher_id, d)] += u.length
            g_day[(c.group_id, d)] += u.length
            timed.append((u, d, s_))
            break
        else:
            unplaced.append(u.uid)
    return timed, unplaced


def _batches(prob: Problem, units, limit: int):
    by_group = defaultdict(list)
    for u in units:
        by_group[prob.courses[u.course_id].group_id].append(u)
    # hardest groups first: most blocks that need special rooms / long blocks
    def weight(gid):
        return -sum(u.length * (2 if prob.courses[u.course_id].room_type != "ทั่วไป" else 1) for u in by_group[gid])
    batches, cur = [], []
    for gid in sorted(by_group, key=lambda g: (weight(g), g)):
        if cur and len(cur) + len(by_group[gid]) > limit:
            batches.append(cur)
            cur = []
        cur.extend(by_group[gid])
    if cur:
        batches.append(cur)
    return batches


def _freeze_uids(prob, units, opts, keep, fixed, level):
    """Blocks of the earlier timetable that can stay exactly where they are, for a local repair.

    Free (may move): blocks whose old time is no longer allowed, blocks that now clash (e.g. a replaced teacher),
    blocks of teachers who now exceed a daily/weekly cap, and every other block of the teachers involved.
    Levels grow the free set: 0 only what must move, 1 + the involved teachers' blocks, 2 + the involved groups' blocks."""
    opts = _filter_opts(prob, units, opts, fixed)
    valid = {}
    for u in units:
        want = keep.get((u.course_id, u.index))
        if want is not None and want in set(opts[u.uid].times):
            valid[u.uid] = want
    broken = {u.uid for u in units if (u.course_id, u.index) in keep and u.uid not in valid}
    for u in units:   # a block sitting where a wish says "not here" may move (a wish, not a must)
        if u.uid in valid and wish_cost(prob, prob.courses[u.course_id], valid[u.uid][0], valid[u.uid][1], u.length):
            broken.add(u.uid)
    t_busy, g_busy, load = set(), set(), defaultdict(int)
    for u in units:
        if u.uid not in valid:
            continue
        c = prob.courses[u.course_id]
        d, st = valid[u.uid]
        slots = [(d, st + i) for i in range(u.length)]
        if any((c.teacher_id, *x) in t_busy or (c.group_id, *x) in g_busy for x in slots):
            broken.add(u.uid)  # two blocks of the same teacher/group at one time after a change
            continue
        for x in slots:
            t_busy.add((c.teacher_id, *x))
            g_busy.add((c.group_id, *x))
        load[(c.teacher_id, d)] += u.length
    bad_t = {t for (t, d), n in load.items() if n > prob.teachers[t].max_per_day}
    wk = defaultdict(int)
    for (t, d), n in load.items():
        wk[t] += n
    bad_t |= {t for t, n in wk.items() if prob.teachers[t].max_per_week is not None and n > prob.teachers[t].max_per_week}
    free = set(broken) | {u.uid for u in units if prob.courses[u.course_id].teacher_id in bad_t}   # level 0: only what must move
    if level >= 1:   # also the other blocks of the teachers involved (they may need to make room)
        teachers = bad_t | {prob.courses[u.course_id].teacher_id for u in units if u.uid in broken}
        free |= {u.uid for u in units if prob.courses[u.course_id].teacher_id in teachers}
    if level >= 2:   # and the other blocks of the student groups involved
        groups = {prob.courses[u.course_id].group_id for u in units if u.uid in free}
        free |= {u.uid for u in units if prob.courses[u.course_id].group_id in groups}
    return {uid for uid in valid if uid not in free}, len(free)


def _solve_keeping(prob, units, opts, w, seed, time_limit, workers, hint, cancel, t0, progress, fixed, quick, keep):
    """Re-solve with as few moved blocks as possible: first a local repair (everything unaffected is frozen),
    then a wider one, and only then the whole problem with a soft 'stay put' preference."""
    baseline_unplaced = sum(1 for u in units if (u.course_id, u.index) not in keep or not opts[u.uid].times)
    last_free = -1
    fallback = None   # a repair that placed everything but left a wish (avoided time) unmet: kept while a wider repair is tried
    all_free = False  # even the widest repair left nothing frozen: it is the whole problem, solved below
    def cost_of(res):   # the wishes' share of the objective, the same terms the model pays (periods in avoided times, late days)
        timed = res[0]
        total = sum(wish_cost(prob, prob.courses[u.course_id], d, s_, u.length) for u, d, s_ in timed)
        if prob.config.soft_end is not None:
            total += SOFT_END_DAY_W * len({(prob.courses[u.course_id].group_id, d) for u, d, s_ in timed if s_ + u.length > prob.config.soft_end})
        return total
    for level in (0, 1, 2):
        freeze, n_free = _freeze_uids(prob, units, opts, keep, fixed, level)
        if not freeze:
            all_free = True
            break
        if n_free == last_free:   # this level frees nothing new: it would repeat the failed attempt
            continue
        last_free = n_free
        res = _solve_subset(prob, units, opts, w, seed, max(3.0, 0.2 * float(time_limit)), workers, hint, cancel, t0, progress,
                            fixed, quick, keep, freeze)
        timed, unp, nts, st, obj = res
        if len(unp) <= baseline_unplaced and st != "GREEDY_FALLBACK":
            out = (timed, unp, [f"ซ่อมเฉพาะจุด (ระดับ {level}): ขยับได้ {n_free} บล็อก ที่เหลืออยู่ที่เดิม"] + nts, st, obj)
            if not cost_of(out) or level == 2:
                return out
            fallback = out
    if fallback and not all_free:
        return fallback
    full = _solve_subset(prob, units, opts, w, seed, time_limit, workers, hint, cancel, t0, progress, fixed, quick, keep)
    if fallback and (len(full[1]) > len(fallback[1]) or cost_of(full) >= cost_of(fallback)):
        return fallback   # the whole-problem answer is no better for the wishes: keep the one that moved less
    return full


def solve_cpsat(prob: Problem, seed: int = 0, time_limit: float = 30.0, weights: Optional[dict] = None,
                deterministic: bool = False, hint: Optional[list[Placement]] = None, cancel=None,
                batch_units: Optional[int] = None, quick: bool = False,
                keep: Optional[list[Placement]] = None) -> SolveResult:
    """keep: an earlier timetable to disturb as little as possible (used when only a condition changed)."""
    t0 = time.time()
    keep_map = {(p.course_id, p.index): (p.day, p.start) for p in keep} if keep else None
    prefer_room = {(p.course_id, p.index): p.room_id for p in keep} if keep else None
    w = {**DEFAULT_WEIGHTS, **(weights or {})}
    workers = 1 if deterministic else max(1, min(8, os.cpu_count() or 1))
    units = prob.units()
    if len(units) > LONG_RUN_MAX_UNITS and "long_run" not in (weights or {}):
        w["long_run"] = 0
    opts = build_options(prob, units)
    progress: list = []
    fixed = Fixed()
    for r in prob.rooms.values():  # rooms that are out of service at some times
        for (d, p) in r.unavailable:
            fixed.r_busy.add((r.id, d, p))
    dense_info: dict = {}
    all_timed, all_unplaced, notes = [], [], [f"workers={workers} seed={seed} blocks={len(units)}"]
    statuses = []
    a_opt: list = []

    # Split into batches only when the single model would be too big (counted in start-time variables,
    # which is what really drives memory/time), not by block count.
    total_vars = sum(len(opts[u.uid].times) for u in units)
    if batch_units is None:
        limit = max(300, int(len(units) * MAX_VARS / total_vars)) if total_vars > MAX_VARS else None
    else:
        limit = batch_units if len(units) > batch_units else None
    groups = _batches(prob, units, limit) if limit else [units]
    batched = len(groups) > 1
    if batched:
        notes.append(f"ข้อมูลใหญ่ ({len(units)} บล็อก): แบ่งจัดเป็น {len(groups)} ชุดตามกลุ่มเรียน แล้วต่อกัน")
    total_units = max(1, len(units))
    used_rooms_busy: set = set()
    placements: list[Placement] = []
    for bi, sub in enumerate(groups):
        if cancel is not None and cancel.is_set():
            all_unplaced += [u.uid for u in sub]
            continue
        share = float(time_limit) * len(sub) / total_units if batched else float(time_limit)
        share = max(min(20.0, max(6.0, float(time_limit) / len(groups))), share) if batched else share
        sub_hint = None
        if hint:
            ids = {(u.course_id, u.index) for u in sub}
            sub_hint = [h for h in hint if (h.course_id, h.index) in ids]
        if keep_map:
            timed, unp, nts, st, _obj = _solve_keeping(prob, sub, opts, w, seed, share, workers, sub_hint, cancel, t0,
                                                       progress, fixed, quick, keep_map)
        else:
            timed, unp, nts, st, _obj = _solve_subset(prob, sub, opts, w, seed, share, workers, sub_hint, cancel, t0,
                                                      progress, fixed, quick, keep_map, dense=not batched and not keep_map,
                                                      info=dense_info)
        # placement can't be improved when everything placeable is placed (or the solver proved the optimum)
        a_opt.append(any(re.match(r"^A=(\w+) (\d+)/(\d+)", n) and (re.match(r"^A=OPTIMAL", n) or
                         re.match(r"^A=\w+ (\d+)/\1\b", n)) for n in nts))
        statuses.append(st)
        notes += [f"[{bi + 1}/{len(groups)}] " + n for n in nts] if batched else nts
        if timed:
            _say("rooms", n=len(timed))
            assign, failed = assign_rooms(prob, timed, workers, seed, busy0=fixed.r_busy, prefer=prefer_room, kept_times=keep_map, cancel=cancel,
                                        budget=float(time_limit) - (time.time() - t0))
            unp = list(unp) + failed
            if failed:
                notes.append(f"จัดห้องไม่ได้ {len(failed)} บล็อก")
            for u, d, s_ in timed:
                if u.uid in assign:
                    pl = Placement(u.course_id, u.index, d, s_, u.length, assign[u.uid])
                    placements.append(pl)
                    fixed.add(prob, pl)
        all_unplaced += unp

    if dense_info.get("dense"):     # the blocks were cut anew: what is unplaced is what the placements do not cover
        all_unplaced = _uncovered(prob, units, placements)

    if all(s == "UNKNOWN" for s in statuses) and not placements and hint:
        notes.append("CP-SAT ไม่พบคำตอบทันเวลา ใช้ผล greedy ที่ใช้เป็นจุดตั้งต้นแทน")
        placed = {(h.course_id, h.index) for h in hint}
        res = SolveResult("cpsat", list(hint), [u.uid for u in units if (u.course_id, u.index) not in placed],
                          "FALLBACK_HINT", time.time() - t0, progress=progress, notes=notes)
        return res

    if batched:
        status = "BATCHED" if all(s in ("OPTIMAL", "FEASIBLE", "PLACED_NO_SOFT_OPT") for s in statuses) else "BATCHED_PARTIAL"
    else:
        status = statuses[0] if statuses else "UNKNOWN"
    res = SolveResult("cpsat", placements, all_unplaced, status, time.time() - t0, progress=progress, notes=notes)
    res.placement_optimal = bool(a_opt) and all(a_opt)
    return res
