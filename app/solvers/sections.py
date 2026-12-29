"""CP-SAT for the "sections" format: each block of each section needs a day, a start and a room.

Times are chosen first (rooms only counted, per type and size), then rooms are given out block by block; if that second step
fails, one model with rooms inside is solved instead. A block may stay unplaced at a very high cost, so the result is never
"infeasible". All options come from common.build_options, so conditions (closed times, unavailability, forbids, pins) apply.
"""
from __future__ import annotations

import os
import time
from collections import defaultdict

from ortools.sat.python import cp_model

from .stall import Stall
from ..model import Placement, Problem, counts_as_practice
from .common import SolveResult, add_practice_cap, build_options

W_GAP, W_OVER, W_SPREAD, W_WISH, W_KEEP = 10, 20, 2, 30, 50
# (S1 free periods, S3 long days, S2 uneven days, teacher wishes, keeping the earlier time)
STAY_ROOM = 20        # a block changes its room only when it must
GROUP_DAY = 7         # S3: "a group studies at most 7 periods a day"


def _items(prob: Problem):
    """One entry per block of a section: its courses (one per group), the times all of them allow and the rooms that fit."""
    units = prob.units()
    opts = build_options(prob, units)
    by: dict = defaultdict(list)
    for u in units:
        c = prob.courses[u.course_id]
        by[(c.section or c.id, u.index)].append(u)
    out = []
    for key in sorted(by):
        us = by[key]
        times = set(opts[us[0].uid].times)
        rooms = list(opts[us[0].uid].rooms)
        for u in us[1:]:
            times &= set(opts[u.uid].times)
            rooms = [r for r in rooms if r in opts[u.uid].rooms]
        first = prob.courses[us[0].course_id]
        out.append({"key": key, "units": us, "courses": [prob.courses[u.course_id] for u in us], "first": first,
                    "length": us[0].length, "times": sorted(times) if rooms else [], "rooms": rooms})
    return out


class _Watch(cp_model.CpSolverSolutionCallback):
    """For the live board and the cancel button: the times the solver really holds now."""

    def __init__(self, items, x, stage, show, cancel, stall=None):
        super().__init__()
        self.stall = stall
        self.items, self.x, self.stage, self.show, self.cancel, self.shown = items, x, stage, show, cancel, 0.0
        self.gap = 0.4 if len(x) < 20000 else 1.2

    def on_solution_callback(self):
        if self.stall is not None:
            self.stall.better()
        if self.show is not None and time.time() - self.shown >= self.gap:
            self.shown = time.time()
            self.show(self.stage, _board(self.items, {i: (d, s) for (i, d, s, _r), v in self.x.items() if self.value(v)}))
        if self.cancel is not None and self.cancel.is_set():
            self.stop_search()


def _board(items, timed):
    """[(course_id, index, day or None, start, length)] of every block."""
    return [(u.course_id, u.index, *(timed[i] if i in timed else (None, 0)), u.length) for i, it in enumerate(items) for u in it["units"]]


def _solver(seconds, seed, workers):
    s = cp_model.CpSolver()
    s.parameters.max_time_in_seconds = max(2.0, seconds)
    s.parameters.random_seed = seed
    s.parameters.num_workers = workers
    return s


def _timing(prob, items, keep, seconds, seed, workers, rooms_inside: bool, show=None, cancel=None):
    cfg = prob.config
    m = cp_model.CpModel()
    x: dict = {}                              # (item, day, start, room or None) -> literal
    cell = defaultdict(list)                  # ("t"/"g"/"s"/"r", who, day, period) -> literals
    need = defaultdict(list)                  # (room type, day, period) -> [(size, literal)]
    by_day = defaultdict(list)                # (section, day) -> literals
    tday, gday, pday = defaultdict(list), defaultdict(list), defaultdict(list)
    student_of = defaultdict(list)            # course id -> students who must not clash on it
    for st, cids in prob.clashes:
        for cid in cids:
            student_of[cid].append(st)
    placed, costs = [], []
    for i, it in enumerate(items):
        c, ln = it["first"], it["length"]
        groups = [k.group_id for k in it["courses"]]
        mine = []
        for d, s in it["times"]:
            usable = [r for r in it["rooms"] if not any((d, s + k) in prob.rooms[r].unavailable for k in range(ln))]
            if not usable:
                continue
            for room in (usable if rooms_inside else [None]):
                v = m.new_bool_var("")
                x[(i, d, s, room)] = v
                mine.append(v)
                by_day[(it["key"][0], d)].append(v)
                tday[(c.teacher_id, d)].append((ln, v))
                for g in groups:
                    gday[(g, d)].append((ln, v))
                    k = prob.courses[it["units"][groups.index(g)].course_id]
                    if cfg.practice_cap and d in cfg.practice_cap and counts_as_practice(cfg, k):
                        pday[(g, d, k.id)].append(v)
                students = {st for k in it["courses"] for st in student_of.get(k.id, ())}
                for p in range(s, s + ln):
                    cell[("t", c.teacher_id, d, p)].append(v)
                    for g in groups:
                        cell[("g", g, d, p)].append(v)
                    for st in students:
                        cell[("s", st, d, p)].append(v)
                    if room is None:
                        need[(c.room_type, d, p)].append((prob.joint_size(c), v))
                    else:
                        cell[("r", room, d, p)].append(v)
                cost = 0
                for p in range(s, s + ln):
                    cost += W_WISH * ((d, p) in prob.teachers[c.teacher_id].avoid)
                    cost += W_WISH * (cfg.soft_end is not None and p >= cfg.soft_end)
                if keep and keep.get((c.id, it["key"][1])) == (d, s):
                    cost -= W_KEEP
                if cost:
                    costs.append(cost * v)
        m.add_at_most_one(mine)
        placed.append(ln * sum(mine))

    for lits in cell.values():
        if len(lits) > 1:
            m.add_at_most_one(lits)
    for (rtype, d, p), entries in need.items():   # enough rooms of each size: the big classes first
        caps = [r.capacity for r in prob.rooms.values() if r.type == rtype and (d, p) not in r.unavailable]
        for n in sorted({size for size, _v in entries}):
            lits = [v for size, v in entries if size >= n]
            have = sum(1 for cap in caps if cap >= n)
            if len(lits) > have:
                m.add(sum(lits) <= have)
    if not cfg.split_same_day:                    # H10: the blocks of one section on different days
        n_blocks = defaultdict(int)
        for it in items:
            n_blocks[it["key"][0]] += 1
        for (sec, d), lits in by_day.items():
            if 1 < n_blocks[sec] <= cfg.days:
                chosen = defaultdict(list)
                for i, it in enumerate(items):
                    if it["key"][0] == sec:
                        chosen[i] = [v for (j, dd, _s, _r), v in x.items() if j == i and dd == d]
                m.add(sum(v for vs in chosen.values() for v in vs) <= 1)
    week = defaultdict(list)
    for (tid, d), terms in tday.items():
        t = prob.teachers[tid]
        m.add(sum(l * v for l, v in terms) <= t.max_per_day)
        week[tid] += terms
    for tid, terms in week.items():
        t = prob.teachers[tid]
        if t.max_per_week is not None:
            m.add(sum(l * v for l, v in terms) <= t.max_per_week)
        loads = [sum(l * v for l, v in tday.get((tid, d), [])) for d in range(cfg.days)]
        hi, lo = m.new_int_var(0, cfg.periods, ""), m.new_int_var(0, cfg.periods, "")
        for load in loads:
            m.add(hi >= load)
            m.add(lo <= load)
        costs.append(W_SPREAD * (hi - lo))        # S2
        if t.every_day:
            for d in range(cfg.days):
                miss = m.new_bool_var("")
                m.add(sum(v for _l, v in tday.get((tid, d), [])) + miss >= 1)
                costs.append(W_WISH * 10 * miss)
    if cfg.group_max_per_day:
        for terms in gday.values():
            m.add(sum(l * v for l, v in terms) <= cfg.group_max_per_day)
    if cfg.practice_cap:
        add_practice_cap(m, cfg, pday)
    teaching = [p for p in range(cfg.periods) if not cfg.is_break(p)]
    for (gid, d), terms in gday.items():
        busy = []
        for p in teaching:
            b = m.new_bool_var("")
            m.add(b == sum(cell.get(("g", gid, d, p), [])))
            busy.append(b)
        over = m.new_int_var(0, len(teaching), "")
        m.add(over >= sum(busy) - GROUP_DAY)
        costs.append(W_OVER * over)               # S3
        before, after = [busy[0]], [busy[-1]]
        for i in range(1, len(busy)):             # S1: a free period with classes both before and after it
            b, a = m.new_bool_var(""), m.new_bool_var("")
            m.add_max_equality(b, [before[-1], busy[i]])
            m.add_max_equality(a, [after[-1], busy[-1 - i]])
            before.append(b)
            after.append(a)
        after.reverse()
        for i in range(1, len(busy) - 1):
            hole = m.new_bool_var("")
            m.add(hole >= before[i - 1] + after[i + 1] - busy[i] - 1)
            costs.append(W_GAP * hole)
    # first place everything (the wishes only slow this down), then tidy up without ever losing a placed period
    t0 = time.time()
    m.minimize(-sum(placed))
    sv = _solver(seconds * 0.7, seed, workers)
    status = sv.solve(m, _Watch(items, x, "place", show, cancel))
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return None, sv.status_name(status)
    best = int(round(-sv.objective_value))
    found = {k: sv.value(v) for k, v in x.items()}
    for k, v in x.items():
        m.add_hint(v, found[k])
    m.add(sum(placed) >= best)
    m.minimize(sum(costs))
    polish = _solver(seconds - (time.time() - t0), seed, workers)
    with Stall(polish, enabled=workers > 1) as stall:
        st2 = cp_model.UNKNOWN if cancel is not None and cancel.is_set() else polish.solve(m, _Watch(items, x, "polish", show, cancel, stall))
    if st2 in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        found, status, sv = {k: polish.value(v) for k, v in x.items()}, st2, polish
    return {i: (d, s, r) for (i, d, s, r), on in found.items() if on}, sv.status_name(status)


def _rooms(prob, items, timed, seed, workers, prefer=None):
    """A room for every timed block, the smallest that fits where possible (`prefer`: the room it had before, item -> room). None when they cannot all get one."""
    m = cp_model.CpModel()
    y, cell, costs = {}, defaultdict(list), []
    for i, (d, s, _r) in timed.items():
        it = items[i]
        ln = it["length"]
        mine = []
        for rank, rid in enumerate(it["rooms"]):
            if any((d, s + k) in prob.rooms[rid].unavailable for k in range(ln)):
                continue
            v = m.new_bool_var("")
            y[(i, rid)] = v
            mine.append(v)
            costs.append((0 if (prefer or {}).get(i) == rid else rank + (STAY_ROOM if (prefer or {}).get(i) else 0)) * v)
            for p in range(s, s + ln):
                cell[(rid, d, p)].append(v)
        if not mine:
            return None
        m.add_exactly_one(mine)
    for lits in cell.values():
        if len(lits) > 1:
            m.add_at_most_one(lits)
    m.minimize(sum(costs))
    sv = _solver(20.0, seed, workers)
    with Stall(sv, quiet=3.0, share=0.0, cap=5.0, enabled=workers > 1) as stall:   # which of two fitting rooms matters little: do not wait for the last one
        class _Mark(cp_model.CpSolverSolutionCallback):
            def on_solution_callback(self):
                stall.better()
        status = sv.solve(m, _Mark())
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return None
    return {i: rid for (i, rid), v in y.items() if sv.value(v)}


def first_fit(prob: Problem) -> SolveResult:
    """The plain method the main solver is compared with: blocks in file order, each into the first time and room that breaks no
    hard rule. No looking ahead, no going back, no wishes."""
    t0 = time.time()
    cfg = prob.config
    items = _items(prob)
    students = defaultdict(set)
    for st, cids in prob.clashes:
        for cid in cids:
            students[prob.courses[cid].section].add(st)
    busy, day_of = set(), set()
    t_day, t_week, g_day = defaultdict(int), defaultdict(int), defaultdict(int)
    placements, done = [], set()
    for it in items:
        c, ln, sec = it["first"], it["length"], it["key"][0]
        t = prob.teachers[c.teacher_id]
        keys = [("t", t.id)] + [("g", k.group_id) for k in it["courses"]] + [("s", s) for s in sorted(students.get(sec, ()))]
        for d, s in it["times"]:
            cells = [(d, s + i) for i in range(ln)]
            if (sec, d) in day_of and not cfg.split_same_day:
                continue
            if t_day[(t.id, d)] + ln > t.max_per_day or (t.max_per_week is not None and t_week[t.id] + ln > t.max_per_week):
                continue
            if cfg.group_max_per_day and any(g_day[(k.group_id, d)] + ln > cfg.group_max_per_day for k in it["courses"]):
                continue
            if any((k, x) in busy for k in keys for x in cells):
                continue
            room = next((r for r in it["rooms"] if not any((("r", r), x) in busy or x in prob.rooms[r].unavailable for x in cells)), None)
            if room is None:
                continue
            busy.update((k, x) for k in keys + [("r", room)] for x in cells)
            day_of.add((sec, d))
            t_day[(t.id, d)] += ln
            t_week[t.id] += ln
            for u in it["units"]:
                g_day[(prob.courses[u.course_id].group_id, d)] += ln
                placements.append(Placement(u.course_id, u.index, d, s, u.length, room))
                done.add(u.uid)
            break
    return SolveResult("greedy", placements, [u.uid for u in prob.units() if u.uid not in done], "BASELINE", time.time() - t0, notes=["first fit"])


def _frozen(prob, items, keep_map, level):
    """The blocks that can stay where they are while the timetable is repaired: item -> (day, start).
    Free: what is no longer allowed there, sits where a wish says no, clashes, or belongs to a teacher now over a limit; level 1 also frees the
    other blocks of the teachers involved, level 2 those of the groups involved."""
    cfg = prob.config
    valid, bad = {}, set()
    for i, it in enumerate(items):
        want = keep_map.get((it["first"].id, it["key"][1]))
        if want is None or want not in it["times"]:
            bad.add(i)
            continue
        valid[i] = want
        d, s = want
        if any((d, p) in prob.teachers[it["first"].teacher_id].avoid or (cfg.soft_end is not None and p >= cfg.soft_end) for p in range(s, s + it["length"])):
            bad.add(i)
    busy, day, week = set(), defaultdict(int), defaultdict(int)
    for i, (d, s) in valid.items():
        if i in bad:
            continue
        it = items[i]
        who = [("t", it["first"].teacher_id)] + [("g", c.group_id) for c in it["courses"]]
        slots = {(*w, d, p) for w in who for p in range(s, s + it["length"])}
        if slots & busy:
            bad.add(i)
            continue
        busy |= slots
        day[(it["first"].teacher_id, d)] += it["length"]
        week[it["first"].teacher_id] += it["length"]
    over = {t for (t, _d), n in day.items() if n > prob.teachers[t].max_per_day}
    over |= {t for t, n in week.items() if prob.teachers[t].max_per_week is not None and n > prob.teachers[t].max_per_week}
    over |= {t.id for t in prob.teachers.values() if t.every_day and week[t.id] and any(not day[(t.id, d)] for d in range(cfg.days))}
    free = bad | {i for i, it in enumerate(items) if it["first"].teacher_id in over}
    if level >= 1:
        ts = over | {items[i]["first"].teacher_id for i in bad}
        free |= {i for i, it in enumerate(items) if it["first"].teacher_id in ts}
    if level >= 2:
        gs = {c.group_id for i in free for c in items[i]["courses"]}
        free |= {i for i, it in enumerate(items) if gs & {c.group_id for c in it["courses"]}}
    return {i: w for i, w in valid.items() if i not in free}


def _repair(prob, items, keep_map, prefer, seconds, seed, workers, show, cancel):
    """Place only what the change unsettled, everything else frozen. (timed, rooms, status, note), or None when that cannot place everything."""
    last = None
    for level in (0, 1, 2):
        stay = _frozen(prob, items, keep_map, level)
        if not stay or len(stay) == last or (cancel is not None and cancel.is_set()):
            continue
        last = len(stay)
        part = [{**it, "times": [stay[i]]} if i in stay else it for i, it in enumerate(items)]
        timed, status = _timing(prob, part, keep_map, max(4.0, 0.2 * seconds), seed, workers, False, show, cancel)
        if timed is None or len(timed) < sum(1 for it in items if it["times"]):
            continue
        rooms = _rooms(prob, items, timed, seed, workers, prefer)
        if rooms is not None:
            return timed, rooms, status, f"repair level {level}: {len(items) - len(stay)} blocks free"
    return None


def solve_sections(prob: Problem, seed: int = 0, time_limit: float = 60.0, deterministic: bool = False, keep=None,
                   show=None, cancel=None) -> SolveResult:
    t0 = time.time()
    workers = 1 if deterministic else max(1, min(8, os.cpu_count() or 1))
    items = _items(prob)
    keep_map = {(p.course_id, p.index): (p.day, p.start) for p in keep} if keep else None
    notes = [f"blocks={len(items)} workers={workers}"]
    old_room = {(p.course_id, p.index): p.room_id for p in keep} if keep else {}
    prefer = {i: old_room[k] for i, it in enumerate(items) if (k := (it["first"].id, it["key"][1])) in old_room}
    fixed = _repair(prob, items, keep_map, prefer, float(time_limit), seed, workers, show, cancel) if keep_map else None
    if fixed:
        timed, rooms, status, note = fixed
        notes.append(note)
    else:
        timed, status = _timing(prob, items, keep_map, float(time_limit), seed, workers, False, show, cancel)
        rooms = _rooms(prob, items, timed, seed, workers, prefer) if timed else None
    if timed and rooms is None:                   # the count of rooms was not enough to seat everyone: rooms inside the model
        notes.append("rooms-inside")
        timed, status = _timing(prob, items, keep_map, float(time_limit), seed, workers, True, show, cancel)
        rooms = {i: r for i, (_d, _s, r) in (timed or {}).items()}
    placements, done = [], set()
    for i, (d, s, _r) in (timed or {}).items():
        for u in items[i]["units"]:
            placements.append(Placement(u.course_id, u.index, d, s, u.length, rooms[i]))
            done.add(u.uid)
    unplaced = [u.uid for u in prob.units() if u.uid not in done]
    if show is not None:
        show("final", _board(items, {i: (d, s) for i, (d, s, _r) in (timed or {}).items()}))
    return SolveResult("cpsat", placements, unplaced, status, time.time() - t0, notes=notes)
