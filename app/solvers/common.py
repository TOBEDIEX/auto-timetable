"""Shared pieces for all solvers: candidate options and the soft-cost formula."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Optional

from ..model import Placement, Problem, Unit

# Measured (medium sample, 3 seeds, equal time): switching the two balance terms on doubled the students' idle periods
# and made late finishes 18% worse for a 6% gain in balance, so they are off by default (still reported in soft_cost).
# long_run=1 cuts long back-to-back stretches by a third and leaves late finishes and teacher gaps unchanged.
DEFAULT_WEIGHTS = {"group_gaps": 7, "teacher_gaps": 3, "spread": 5, "late": 2,
                   "group_balance": 0, "teacher_balance": 0, "long_run": 1}
RUN_LIMIT = 3  # more than this many back-to-back periods for a group counts as a long run
LATE_MINUTES = 16 * 60  # a period that starts at 16:00 or later counts as "late" (the later, the worse)


def late_from(cfg) -> int:
    """0-based index of the first late period for THIS grid (the first one starting at 16:00 or later; none = nothing is late).
    It used to be the constant 8, right only for a 08:00 start with 60-minute periods."""
    for p in range(cfg.periods):
        h, m = (int(x) for x in cfg.time_of(p).split(":")[:2])
        if h * 60 + m >= LATE_MINUTES:
            return p
    return cfg.periods
TOGETHER_W = 3  # a two-piece subject on two days costs this much more than the same two pieces around lunch of ONE day (below spread 5)
BIG = 10_000  # reward per placed period; far above any soft cost


@dataclass
class Opt:
    """Candidate times and rooms for one unit. Stored separately (times x rooms) so
    memory stays small even with thousands of blocks and dozens of rooms."""
    times: list  # [(day, start)]
    rooms: list  # [room_id], smallest sufficient capacity first

    def __len__(self):
        return len(self.times) * len(self.rooms)

    def at(self, k: int):
        nr = len(self.rooms)
        d, s = self.times[k // nr]
        return d, s, self.rooms[k % nr]

    def index_of(self, d: int, s: int, room: str) -> int:
        return self.times.index((d, s)) * len(self.rooms) + self.rooms.index(room)


def build_options(prob: Problem, units: list[Unit]) -> dict[int, Opt]:
    """uid -> Opt satisfying every *static* hard rule: room type/capacity, block fits the
    day and avoids breaks, teacher available."""
    cfg = prob.config
    time_cache: dict = {}
    room_cache: dict = {}
    out: dict[int, Opt] = {}
    for u in units:
        c = prob.courses[u.course_id]
        t = prob.teachers.get(c.teacher_id)
        g = prob.groups.get(c.group_id)
        if t is None or g is None:
            out[u.uid] = Opt([], [])
            continue
        need = c.head or g.need
        rk = (c.room_type, need)
        if rk not in room_cache:
            rs = [r for r in prob.rooms.values() if r.type == c.room_type and r.capacity >= need]
            room_cache[rk] = [r.id for r in sorted(rs, key=lambda r: (r.capacity, r.id))]
        tk = (t.id, u.length)
        if tk not in time_cache:
            time_cache[tk] = [(d, s) for d in range(cfg.days) for s in range(cfg.periods)
                              if cfg.can_start_block(s, u.length)
                              and not any((d, s + i) in t.unavailable for i in range(u.length))]
        times, rooms = time_cache[tk], room_cache[rk]
        if cfg.blocked or g.unavailable or c.forbid or c.pin:  # per-unit restrictions added by conditions
            bad = cfg.blocked | g.unavailable | c.forbid
            times = [(d, s) for (d, s) in times
                     if (not c.pin or u.index != 0 or (d, s) == tuple(c.pin))  # the lock applies to the first session
                     and not any((d, s + i) in bad for i in range(u.length))]
        out[u.uid] = Opt(times, rooms) if rooms else Opt([], [])
    return out


def lunch_bounds(cfg) -> list:
    """(last period before a break, first period after it): the two periods that touch each side of the lunch break."""
    out = []
    for b in sorted(cfg.break_set()):
        if b - 1 >= 0 and b + 1 < cfg.periods and not cfg.is_break(b - 1) and not cfg.is_break(b + 1):
            out.append((b - 1, b + 1))
    return out


def lunch_pairs(prob: Problem, units=None) -> set:
    """Courses whose two pieces should sit on one day around lunch: the block length is the system's own policy (block_free), the subject
    is cut into exactly two pieces and is at most 2 periods longer than a block (5 or 6 with the default 4). Empty when the setting is off."""
    cfg = prob.config
    if not getattr(cfg, "lunch_join", False) or not lunch_bounds(cfg):
        return set()
    n_units: dict = defaultdict(int)
    for u in (units if units is not None else prob.units()):
        n_units[u.course_id] += 1
    def every_day(c) -> bool:   # a teacher who must teach every day needs a subject's two pieces on two days, not one
        ids = [c.teacher_id] + list(c.candidates or [])
        return any(prob.teachers[t].every_day for t in ids if t in prob.teachers)

    return {cid for cid, n in n_units.items() if n == 2 and prob.courses[cid].block_free and not prob.courses[cid].pin
            and prob.courses[cid].periods <= max(1, prob.courses[cid].block) + 2 and not every_day(prob.courses[cid])}


def is_lunch_straddle(cfg, pieces) -> bool:
    """pieces: [(day, start, length)] of one subject. True when exactly two pieces share a day and one touches each side of a break."""
    if len(pieces) != 2 or pieces[0][0] != pieces[1][0]:
        return False
    cover = [set(range(st, st + ln)) for _d, st, ln in pieces]
    return any((pb in cover[0] and pa in cover[1]) or (pb in cover[1] and pa in cover[0]) for pb, pa in lunch_bounds(cfg))


def soft_cost(prob: Problem, placements: list[Placement], weights: Optional[dict] = None) -> dict:
    w = {**DEFAULT_WEIGHTS, **(weights or {})}
    cfg = prob.config
    g_occ = defaultdict(set)
    t_occ = defaultdict(set)
    course_day = defaultdict(int)
    late = 0
    lf = late_from(cfg)
    for pl in placements:
        c = prob.courses[pl.course_id]
        course_day[(c.id, pl.day)] += 1
        for (d, p) in pl.slots():
            g_occ[(c.group_id, d)].add(cfg.rank(p))   # rank: a break between two classes is not a gap
            t_occ[(c.teacher_id, d)].add(cfg.rank(p))
            if p >= lf:
                late += p - lf + 1  # the later, the worse: 16-17h costs 1, 17-18h costs 2, ... 19-20h costs 4

    def runs_extra(occ_map):
        total = 0
        for ps in occ_map.values():
            ps = sorted(ps)
            runs = 1 + sum(1 for a, b in zip(ps, ps[1:]) if b != a + 1)
            total += runs - 1
        return total

    gg = runs_extra(g_occ)
    tg = runs_extra(t_occ)
    sp = sum(n - 1 for n in course_day.values() if n > 1)
    together = 0
    pairs = lunch_pairs(prob)
    if pairs:   # a pair around lunch on one day is not "spread"; a pair on two days costs TOGETHER_W
        by_c = defaultdict(list)
        for pl in placements:
            if pl.course_id in pairs:
                by_c[pl.course_id].append((pl.day, pl.start, pl.length))
        for cid, pcs in by_c.items():
            if len(pcs) == 2:
                if pcs[0][0] != pcs[1][0]:
                    together += 1
                elif is_lunch_straddle(cfg, pcs):
                    sp -= 1

    # balance: the busiest day of each group / teacher (the weekly total is fixed, so a lower peak = more even days)
    g_load, t_load = defaultdict(int), defaultdict(int)
    raw_g = defaultdict(set)   # (group, day) -> real period indexes (a lunch break splits a run)
    rooms_used = defaultdict(set)
    for pl in placements:
        c = prob.courses[pl.course_id]
        g_load[(c.group_id, pl.day)] += pl.length
        t_load[(c.teacher_id, pl.day)] += pl.length
        rooms_used[(c.group_id, pl.day)].add(pl.room_id)
        for (d, p) in pl.slots():
            raw_g[(c.group_id, d)].add(p)
    g_peak, t_peak = defaultdict(int), defaultdict(int)
    for (g, d), n in g_load.items():
        g_peak[g] = max(g_peak[g], n)
    for (t, d), n in t_load.items():
        t_peak[t] = max(t_peak[t], n)
    gb, tb = sum(g_peak.values()), sum(t_peak.values())

    long_run = 0  # windows of RUN_LIMIT+1 consecutive periods that are all occupied
    win = RUN_LIMIT + 1
    for ps in raw_g.values():
        long_run += sum(1 for p in ps if all((p + i) in ps for i in range(win)))
    room_changes = sum(len(rs) - 1 for rs in rooms_used.values())  # shown, not optimised in the time stage
    return {
        "group_gaps": gg, "teacher_gaps": tg, "spread": sp, "late": late,
        "group_balance": gb, "teacher_balance": tb, "long_run": long_run, "room_changes": room_changes, "apart": together,
        "total": (w["group_gaps"] * gg + w["teacher_gaps"] * tg + w["spread"] * sp + w["late"] * late
                  + w["group_balance"] * gb + w["teacher_balance"] * tb + w["long_run"] * long_run + TOGETHER_W * together),
    }


def add_practice_cap(m, cfg, pday) -> None:
    """On a capped day a group may have at most n PRACTICE subjects: one flag per (group, day, subject) that any of its blocks switches on."""
    by: dict = {}
    for (gid, d, cid), lits in pday.items():
        by.setdefault((gid, d), {})[cid] = lits
    for (gid, d), cs in by.items():
        cap = cfg.practice_cap.get(d)
        if cap is None or len(cs) <= cap:
            continue
        ys = []
        for cid, lits in cs.items():
            y = m.new_bool_var(f"pr_{gid}_{d}_{cid}")
            for lit in lits:
                m.add_implication(lit, y)
            ys.append(y)
        m.add(sum(ys) <= cap)


@dataclass
class SolveResult:
    method: str
    placements: list[Placement]
    unplaced: list[int]  # unit uids
    status: str
    seconds: float
    objective: Optional[float] = None
    bound: Optional[float] = None
    placement_optimal: bool = False  # True when the solver proved no better *placement count* exists
    progress: list = field(default_factory=list)  # [(seconds, objective)]
    notes: list = field(default_factory=list)
