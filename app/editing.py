"""Manual edits: move one block to another slot, with the same hard rules the solver uses."""
from __future__ import annotations

from collections import defaultdict
from typing import Optional

from .model import DAY_SHORT, Placement, Problem


def _occupancy(prob: Problem, placements: list[Placement], skip: Optional[Placement]):
    t_busy, g_busy, r_busy = set(), set(), set()
    t_day = defaultdict(int)
    for pl in placements:
        if pl is skip:
            continue
        c = prob.courses[pl.course_id]
        t_day[(c.teacher_id, pl.day)] += pl.length
        for (d, p) in pl.slots():
            t_busy.add((c.teacher_id, d, p))
            g_busy.add((c.group_id, d, p))
            r_busy.add((pl.room_id, d, p))
    return t_busy, g_busy, r_busy, t_day


def find_unit(placements: list[Placement], course_id: str, index: int) -> Optional[Placement]:
    return next((p for p in placements if p.course_id == course_id and p.index == index), None)


def check_move(prob: Problem, placements: list[Placement], pl: Placement, day: int, start: int,
               room_id: Optional[str] = None):
    """Return (room_id or None, [reasons it cannot be placed there])."""
    cfg = prob.config
    c = prob.courses[pl.course_id]
    t, g = prob.teachers[c.teacher_id], prob.groups[c.group_id]
    errs: list[str] = []
    if not (0 <= day < cfg.days) or not cfg.can_start_block(start, pl.length):
        return None, ["ช่วงนี้ใส่บล็อกยาว %d คาบไม่ได้ (เกินวันหรือคร่อมพักกลางวัน)" % pl.length]
    t_busy, g_busy, r_busy, t_day = _occupancy(prob, placements, pl)
    slots = [(day, start + i) for i in range(pl.length)]
    for (d, p) in slots:
        if (d, p) in t.unavailable:
            errs.append(f"ครู {t.name} ไม่ว่าง {DAY_SHORT[d]}{p + 1}")
        if (t.id, d, p) in t_busy:
            errs.append(f"ครู {t.name} สอนวิชาอื่นอยู่ {DAY_SHORT[d]}{p + 1}")
        if (g.id, d, p) in g_busy:
            errs.append(f"กลุ่ม {g.name} มีเรียนวิชาอื่นอยู่ {DAY_SHORT[d]}{p + 1}")
    if cfg.group_max_per_day:
        g_load = sum(p.length for p in placements if p is not pl and p.day == day and prob.courses[p.course_id].group_id == g.id)
        if g_load + pl.length > cfg.group_max_per_day:
            errs.append(f"กลุ่ม {g.name} จะเรียนเกิน {cfg.group_max_per_day} คาบในวัน{DAY_SHORT[day]}")
    if t_day[(t.id, day)] + pl.length > t.max_per_day:
        errs.append(f"ครู {t.name} จะสอนเกิน {t.max_per_day} คาบในวัน{DAY_SHORT[day]}")
    cand = [r for r in sorted(prob.compatible_rooms(c), key=lambda r: (r.capacity, r.id))
            if all((r.id, d, p) not in r_busy and (d, p) not in r.unavailable for d, p in slots)]
    if room_id:
        cand = [r for r in cand if r.id == room_id]
    if not cand:
        errs.append("ไม่มีห้องที่ว่างและเหมาะสมในช่วงนี้" if not room_id else "ห้องที่เลือกไม่ว่างหรือไม่เหมาะสม")
    if errs:
        return None, list(dict.fromkeys(errs))
    keep = next((r for r in cand if r.id == pl.room_id), None)
    return (keep or cand[0]).id, []


def options_for(prob: Problem, placements: list[Placement], pl: Placement) -> list[list]:
    out = []
    for d in range(prob.config.days):
        for s in range(prob.config.periods):
            if (d, s) == (pl.day, pl.start):
                continue
            room, errs = check_move(prob, placements, pl, d, s)
            if not errs:
                out.append([d, s, room])
    return out


def move(prob: Problem, placements: list[Placement], course_id: str, index: int, day: int, start: int,
         room_id: Optional[str] = None):
    """Returns (new_placements, errors)."""
    pl = find_unit(placements, course_id, index)
    if pl is None:
        return placements, ["ไม่พบบล็อกนี้ในตาราง"]
    room, errs = check_move(prob, placements, pl, day, start, room_id)
    if errs:
        return placements, errs
    new = [Placement(p.course_id, p.index, day, start, p.length, room) if p is pl else p for p in placements]
    return new, []
