"""Decision-support numbers for the report page."""
from __future__ import annotations

from collections import defaultdict

from .model import Placement, Problem
from .solvers.common import soft_cost


def forced_late_group_days(prob: Problem) -> int:
    """Lower bound on how many (group, day) pairs must have a class in the late periods.

    Per room type: if the rooms are (nearly) full, some room-periods in the late periods
    *have* to be used. A group-day holds at most one such room-period per late period, so there are at least
    ceil(cells / late periods) late group-days (never more than groups x days). Ignores everything else: a true lower bound.
    """
    from .solvers.common import late_from
    cfg = prob.config
    LATE_FROM = late_from(cfg)
    late_periods = [p for p in range(LATE_FROM, cfg.periods) if not cfg.is_break(p)]
    if not late_periods:
        return 0
    demand = defaultdict(int)
    for c in prob.courses.values():
        demand[c.room_type] += c.periods
    cells = 0
    for rtype, dem in demand.items():
        rooms = [r for r in prob.rooms.values() if r.type == rtype]
        cap = sum(cfg.total_slots - len(r.unavailable) for r in rooms)
        late_cap = sum(len(late_periods) * cfg.days - sum(1 for (d, p) in r.unavailable if p in late_periods) for r in rooms)
        slack = cap - dem
        cells += max(0, late_cap - max(0, slack))
    # `cells` counts room-periods that must be used late. One group on one day can fill several late periods (one room each), so
    # that many cells fill at least cells / (late periods per day) group-days, and never more than there are group-days at all.
    return min(-(-cells // len(late_periods)), len(prob.groups) * cfg.days)


def heatmap(prob: Problem, placements: list[Placement]) -> dict:
    """How busy the college is at each (day, period): rooms in use and groups in class."""
    cfg = prob.config
    rooms = [[set() for _ in range(cfg.periods)] for _ in range(cfg.days)]
    groups = [[set() for _ in range(cfg.periods)] for _ in range(cfg.days)]
    for pl in placements:
        c = prob.courses[pl.course_id]
        for (d, p) in pl.slots():
            rooms[d][p].add(pl.room_id)
            groups[d][p].add(c.group_id)
    return {
        "days": [(cfg.day_labels[d] if cfg.day_labels and d < len(cfg.day_labels) else str(d + 1)) for d in range(cfg.days)],
        "periods": cfg.periods, "breaks": sorted(cfg.break_set()),
        "times": [cfg.time_of(p) for p in range(cfg.periods)],
        "rooms_total": len(prob.rooms), "groups_total": len(prob.groups),
        "rooms": [[len(x) for x in row] for row in rooms],
        "groups": [[len(x) for x in row] for row in groups],
    }


def compute_metrics(prob: Problem, placements: list[Placement], weights=None) -> dict:
    cfg = prob.config
    total_slots = cfg.total_slots
    r_used = defaultdict(int)
    t_load = defaultdict(int)
    t_days = defaultdict(set)
    g_occ = defaultdict(set)
    shared_t = prob.joint_followers()   # a class two groups share with one teacher is taught once: the teacher and the room are used once
    seen_room: set = set()
    for pl in placements:
        c = prob.courses[pl.course_id]
        rk = (pl.room_id, pl.day, pl.start, pl.length)
        if not (c.joint and rk in seen_room):
            r_used[pl.room_id] += pl.length
        if c.joint:
            seen_room.add(rk)
        if c.id not in shared_t:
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
    from .solvers.common import late_from
    LATE_FROM = late_from(prob.config)
    late_gd = {(prob.courses[pl.course_id].group_id, pl.day) for pl in placements if pl.start + pl.length > LATE_FROM}
    group_days = {(prob.courses[pl.course_id].group_id, pl.day) for pl in placements}
    latest = max((pl.start + pl.length for pl in placements), default=0)
    return {
        "latest_end": cfg.time_of(latest) if latest else "",
        "late_group_days": len(late_gd), "group_days": len(group_days),
        "late_forced_min": forced_late_group_days(prob),
        "placed_periods": placed, "demand_periods": demand, "skipped_rows": len(prob.skipped),
        "output_rows": sum(1 if prob.source_format == "sections" else pl.length for pl in placements if pl.course_id not in shared_t),   # (the sections file: one row per block)
          # a joint class is one output.csv row
        "room_utilization_pct": round(100 * total_used / room_slots, 1) if room_slots else 0,
        "idle_periods": idle,
        "avg_teacher_per_day": round(sum(t["avg_per_day"] for t in teachers if t["days"]) /
                                     max(1, sum(1 for t in teachers if t["days"])), 1),
        "rooms": sorted(rooms, key=lambda r: -r["pct"]),
        "teachers": sorted(teachers, key=lambda t: -t["periods"]),
        "soft": soft_cost(prob, placements, weights),
    }
