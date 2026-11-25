"""Shared pieces for all solvers: candidate options and the soft-cost formula."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Optional

from ..model import Placement, Problem, Unit

DEFAULT_WEIGHTS = {"group_gaps": 7, "teacher_gaps": 3, "spread": 5, "late": 2}
LATE_FROM = 8  # 0-based period index: period 9 (16:00) onwards counts as "late"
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
        rk = (c.room_type, g.need)
        if rk not in room_cache:
            rs = [r for r in prob.rooms.values() if r.type == c.room_type and r.capacity >= g.need]
            room_cache[rk] = [r.id for r in sorted(rs, key=lambda r: (r.capacity, r.id))]
        tk = (t.id, u.length)
        if tk not in time_cache:
            time_cache[tk] = [(d, s) for d in range(cfg.days) for s in range(cfg.periods)
                              if cfg.can_start_block(s, u.length)
                              and not any((d, s + i) in t.unavailable for i in range(u.length))]
        times, rooms = time_cache[tk], room_cache[rk]
        out[u.uid] = Opt(times, rooms) if rooms else Opt([], [])
    return out


def soft_cost(prob: Problem, placements: list[Placement], weights: Optional[dict] = None) -> dict:
    w = {**DEFAULT_WEIGHTS, **(weights or {})}
    cfg = prob.config
    g_occ = defaultdict(set)
    t_occ = defaultdict(set)
    course_day = defaultdict(int)
    late = 0
    for pl in placements:
        c = prob.courses[pl.course_id]
        course_day[(c.id, pl.day)] += 1
        for (d, p) in pl.slots():
            g_occ[(c.group_id, d)].add(cfg.rank(p))   # rank: a break between two classes is not a gap
            t_occ[(c.teacher_id, d)].add(cfg.rank(p))
            if p >= LATE_FROM:
                late += p - LATE_FROM + 1  # the later, the worse: 16-17h costs 1, 17-18h costs 2, ... 19-20h costs 4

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
    return {
        "group_gaps": gg, "teacher_gaps": tg, "spread": sp, "late": late,
        "total": w["group_gaps"] * gg + w["teacher_gaps"] * tg + w["spread"] * sp + w["late"] * late,
    }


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
