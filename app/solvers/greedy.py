"""Baseline: most-constrained-first greedy with first-fit, no backtracking."""
from __future__ import annotations

import random
import time
from collections import defaultdict

from ..model import Placement, Problem, counts_as_practice
from .common import SolveResult, build_options


def solve_greedy(prob: Problem, seed: int = 0, cancel=None) -> SolveResult:
    t0 = time.time()
    rng = random.Random(seed)
    units = prob.units()
    opts = build_options(prob, units)
    order = sorted(units, key=lambda u: (len(opts[u.uid]), -u.length, u.uid))

    t_busy, g_busy, r_busy = set(), set(), set()
    for r_ in prob.rooms.values():
        for (d_, p_) in r_.unavailable:
            r_busy.add((r_.id, d_, p_))
    t_week = defaultdict(int)
    t_day = defaultdict(int)
    g_day = defaultdict(int)
    g_prac = defaultdict(set)   # (group, day) -> practice subjects already on that day
    placements, unplaced = [], []
    for u in order:
        if cancel is not None and cancel.is_set():
            unplaced.append(u.uid)
            continue
        c = prob.courses[u.course_id]
        t = prob.teachers.get(c.teacher_id)
        if t is None:  # nobody may teach this course: cannot be placed (never give it to a stranger)
            unplaced.append(u.uid)
            continue
        times = list(opts[u.uid].times)
        rng.shuffle(times)
        if t.max_per_week is not None and t_week[t.id] + u.length > t.max_per_week:
            times = []
        done = False
        for (d, s) in times:
            slots = [(d, s + i) for i in range(u.length)]
            if t_day[(t.id, d)] + u.length > t.max_per_day:
                continue
            if prob.config.group_max_per_day and g_day[(c.group_id, d)] + u.length > prob.config.group_max_per_day:
                continue
            if prob.config.practice_cap and d in prob.config.practice_cap and counts_as_practice(prob.config, c) \
                    and c.id not in g_prac[(c.group_id, d)] and len(g_prac[(c.group_id, d)]) >= prob.config.practice_cap[d]:
                continue
            if any((t.id, *x) in t_busy or (c.group_id, *x) in g_busy for x in slots):
                continue
            room = next((r for r in opts[u.uid].rooms if all((r, *x) not in r_busy for x in slots)), None)
            if room is None:
                continue
            for x in slots:
                t_busy.add((t.id, *x)); g_busy.add((c.group_id, *x)); r_busy.add((room, *x))
            t_day[(t.id, d)] += u.length
            g_day[(c.group_id, d)] += u.length
            if (c.practice or 0) > 0:
                g_prac[(c.group_id, d)].add(c.id)
            t_week[t.id] += u.length
            placements.append(Placement(c.id, u.index, d, s, u.length, room))
            done = True
            break
        if not done:
            unplaced.append(u.uid)
    return SolveResult("greedy", placements, unplaced, "HEURISTIC", time.time() - t0)
