"""Decision-support numbers for the report page."""
from __future__ import annotations

from collections import defaultdict

from .model import Placement, Problem
from .solvers.common import soft_cost


def compute_metrics(prob: Problem, placements: list[Placement], weights=None) -> dict:
    cfg = prob.config
    total_slots = cfg.total_slots
    r_used = defaultdict(int)
    t_load = defaultdict(int)
    t_days = defaultdict(set)
    g_occ = defaultdict(set)
    for pl in placements:
        c = prob.courses[pl.course_id]
        r_used[pl.room_id] += pl.length
        t_load[c.teacher_id] += pl.length
        t_days[c.teacher_id].add(pl.day)
        for (d, p) in pl.slots():
            g_occ[(c.group_id, d)].add(cfg.rank(p))  # rank: the lunch break is not an idle period

    rooms = []
    for r in prob.rooms.values():
        n = r_used.get(r.id, 0)
        rooms.append({"id": r.id, "name": r.name, "type": r.type, "used": n, "capacity_slots": total_slots,
                      "pct": round(100 * n / total_slots, 1)})
    total_used = sum(r_used.values())
    room_slots = len(prob.rooms) * total_slots
    # idle periods between first and last class of each group-day
    idle = 0
    for ps in g_occ.values():
        idle += (max(ps) - min(ps) + 1) - len(ps)
    teachers = []
    for t in prob.teachers.values():
        n = t_load.get(t.id, 0)
        days = len(t_days.get(t.id, ()))
        teachers.append({"id": t.id, "name": t.name, "periods": n, "days": days,
                         "avg_per_day": round(n / days, 1) if days else 0})
    placed = sum(pl.length for pl in placements)
    demand = sum(c.periods for c in prob.courses.values())
    return {
        "placed_periods": placed, "demand_periods": demand,
        "room_utilization_pct": round(100 * total_used / room_slots, 1) if room_slots else 0,
        "idle_periods": idle,
        "avg_teacher_per_day": round(sum(t["avg_per_day"] for t in teachers if t["days"]) /
                                     max(1, sum(1 for t in teachers if t["days"])), 1),
        "rooms": sorted(rooms, key=lambda r: -r["pct"]),
        "teachers": sorted(teachers, key=lambda t: -t["periods"]),
        "soft": soft_cost(prob, placements, weights),
    }
