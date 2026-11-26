"""Genetic Algorithm (comparison method).

Chromosome: one option index per unit. Fitness: hard-violation count * 1000 + soft cost.
Seeded with a greedy individual so it never starts from nothing; time-limited and
reproducible for a fixed seed (single thread).
"""
from __future__ import annotations

import random
import time
from collections import defaultdict
from typing import Optional

from ..model import Placement, Problem
from .common import DEFAULT_WEIGHTS, SolveResult, build_options, late_from
from .greedy import solve_greedy

HARD = 1000


def solve_ga(prob: Problem, seed: int = 0, time_limit: float = 15.0, weights: Optional[dict] = None,
             pop_size: int = 30, cancel=None) -> SolveResult:
    t0 = time.time()
    w = {**DEFAULT_WEIGHTS, **(weights or {})}
    rng = random.Random(seed)
    units = prob.units()
    LATE_FROM = late_from(prob.config)
    opts = build_options(prob, units)
    placeable = [u for u in units if opts[u.uid]]
    unplaceable = [u.uid for u in units if not opts[u.uid]]
    if not placeable:
        return SolveResult("ga", [], [u.uid for u in units], "NO_OPTIONS", time.time() - t0)

    rank = prob.config.rank
    info = {}
    for u in placeable:
        c = prob.courses[u.course_id]
        info[u.uid] = (c.teacher_id, c.group_id, c.id, u.length, prob.teachers[c.teacher_id].max_per_day)

    def evaluate(genes: dict) -> float:
        t_occ, g_occ, r_occ = defaultdict(int), defaultdict(int), defaultdict(int)
        t_day = defaultdict(int)
        g_days, t_days = defaultdict(set), defaultdict(set)
        course_day = defaultdict(int)
        late_n = 0
        for uid, k in genes.items():
            tid, gid, cid, ln, _ = info[uid]
            d, s, r = opts[uid].at(k)
            t_day[(tid, d)] += ln
            course_day[(cid, d)] += 1
            for p in range(s, s + ln):
                t_occ[(tid, d, p)] += 1
                g_occ[(gid, d, p)] += 1
                r_occ[(r, d, p)] += 1
                g_days[(gid, d)].add(rank(p))
                t_days[(tid, d)].add(rank(p))
                if p >= LATE_FROM:
                    late_n += p - LATE_FROM + 1
        hard = 0
        for occ in (t_occ, g_occ, r_occ):
            hard += sum(n - 1 for n in occ.values() if n > 1)
        for (tid, d), n in t_day.items():
            cap = prob.teachers[tid].max_per_day
            if n > cap:
                hard += n - cap
        gcap = prob.config.group_max_per_day
        if gcap:
            g_day = defaultdict(int)
            for uid, k in genes.items():
                g_day[(info[uid][1], opts[uid].at(k)[0])] += info[uid][3]
            hard += sum(n - gcap for n in g_day.values() if n > gcap)

        def gaps(m):
            tot = 0
            for ps in m.values():
                ps = sorted(ps)
                tot += sum(1 for a, b in zip(ps, ps[1:]) if b != a + 1)
            return tot
        soft = (w["group_gaps"] * gaps(g_days) + w["teacher_gaps"] * gaps(t_days)
                + w["spread"] * sum(n - 1 for n in course_day.values() if n > 1) + w["late"] * late_n)
        return hard * HARD + soft

    def random_ind():
        return {u.uid: rng.randrange(len(opts[u.uid])) for u in placeable}

    # seed one individual from greedy
    pop = []
    g = solve_greedy(prob, seed)
    idx = {(u.course_id, u.index): u for u in placeable}
    seeded = random_ind()
    for pl in g.placements:
        u = idx.get((pl.course_id, pl.index))
        if u is not None:
            try:
                seeded[u.uid] = opts[u.uid].index_of(pl.day, pl.start, pl.room_id)
            except ValueError:
                pass
    pop.append(seeded)
    while len(pop) < pop_size:
        pop.append(random_ind())
    fit = [evaluate(i) for i in pop]
    progress = []
    best_i = min(range(len(pop)), key=lambda i: fit[i])
    best, best_f = dict(pop[best_i]), fit[best_i]
    progress.append((round(time.time() - t0, 2), best_f))
    mut_rate = max(0.01, 2.0 / max(1, len(placeable)))

    def tournament():
        a, b = rng.randrange(len(pop)), rng.randrange(len(pop))
        return pop[a] if fit[a] <= fit[b] else pop[b]

    gens = 0
    while time.time() - t0 < time_limit and not (cancel is not None and cancel.is_set()):
        new = [dict(best)]
        while len(new) < pop_size:
            p1, p2 = tournament(), tournament()
            child = {uid: (p1[uid] if rng.random() < 0.5 else p2[uid]) for uid in p1}
            for uid in child:
                if rng.random() < mut_rate:
                    child[uid] = rng.randrange(len(opts[uid]))
            new.append(child)
        pop = new
        fit = [evaluate(i) for i in pop]
        bi = min(range(len(pop)), key=lambda i: fit[i])
        if fit[bi] < best_f:
            best, best_f = dict(pop[bi]), fit[bi]
            progress.append((round(time.time() - t0, 2), best_f))
        gens += 1

    placements = []
    for u in placeable:
        d, s, r = opts[u.uid].at(best[u.uid])
        placements.append(Placement(u.course_id, u.index, d, s, u.length, r))
    res = SolveResult("ga", placements, unplaceable, "HEURISTIC", time.time() - t0, objective=best_f, progress=progress)
    res.notes.append(f"generations={gens} pop={pop_size} seed={seed}")
    return res
