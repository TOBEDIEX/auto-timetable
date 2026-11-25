"""Decision-support numbers for the report page."""
from __future__ import annotations

from collections import defaultdict

from .model import Placement, Problem
from .solvers.common import soft_cost


def forced_late_group_days(prob: Problem) -> int:
    """Lower bound on how many (group, day) pairs must have a class in the late periods.

    Per room type: if the rooms are (nearly) full, some room-periods in the late periods
    *have* to be used. Each such room-period is a different group, so it is at least that
    many late group-days. Ignores everything else, so it is a true lower bound.
    """
    from .solvers.common import LATE_FROM
    cfg = prob.config
    late_periods = [p for p in range(LATE_FROM, cfg.periods) if not cfg.is_break(p)]
    if not late_periods:
        return 0
    demand = defaultdict(int)
    for c in prob.courses.values():
        demand[c.room_type] += c.periods
    total = 0
    for rtype, dem in demand.items():
        rooms = [r for r in prob.rooms.values() if r.type == rtype]
        cap = sum(cfg.total_slots - len(r.unavailable) for r in rooms)
        late_cap = sum(len(late_periods) * cfg.days - sum(1 for (d, p) in r.unavailable if p in late_periods) for r in rooms)
        slack = cap - dem
        total += max(0, late_cap - max(0, slack))
    return total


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
    from .solvers.common import LATE_FROM
    late_gd = {(prob.courses[pl.course_id].group_id, pl.day) for pl in placements if pl.start + pl.length > LATE_FROM}
    group_days = {(prob.courses[pl.course_id].group_id, pl.day) for pl in placements}
    return {
        "late_group_days": len(late_gd), "group_days": len(group_days),
        "late_forced_min": forced_late_group_days(prob),
        "placed_periods": placed, "demand_periods": demand,
        "room_utilization_pct": round(100 * total_used / room_slots, 1) if room_slots else 0,
        "idle_periods": idle,
        "avg_teacher_per_day": round(sum(t["avg_per_day"] for t in teachers if t["days"]) /
                                     max(1, sum(1 for t in teachers if t["days"])), 1),
        "rooms": sorted(rooms, key=lambda r: -r["pct"]),
        "teachers": sorted(teachers, key=lambda t: -t["periods"]),
        "soft": soft_cost(prob, placements, weights),
    }
