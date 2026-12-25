"""Manual edits: move one block to another slot, with the same hard rules the solver uses."""
from __future__ import annotations

from collections import defaultdict
from typing import Optional

from .model import DAY_SHORT, Placement, Problem


def _members(prob: Problem, placements: list[Placement], pl: Placement) -> list[Placement]:
    """A joint class is one session for several groups: moving one of them moves all of them (same day, time and room)."""
    tag = prob.courses[pl.course_id].joint
    if not tag:
        return [pl]
    return [p for p in placements if p.index == pl.index and prob.courses[p.course_id].joint == tag]


def _occupancy(prob: Problem, placements: list[Placement], skip):
    skipped = {id(x) for x in (skip if isinstance(skip, (list, tuple, set)) else [skip] if skip is not None else [])}
    t_busy, g_busy, r_busy = set(), set(), set()
    t_day = defaultdict(int)
    shared = prob.joint_followers()
    for pl in placements:
        if id(pl) in skipped:
            continue
        c = prob.courses[pl.course_id]
        if c.id not in shared:
            t_day[(c.teacher_id, pl.day)] += pl.length
        for (d, p) in pl.slots():
            t_busy.add((c.teacher_id, d, p))
            g_busy.add((c.group_id, d, p))
            r_busy.add((pl.room_id, d, p))
    return t_busy, g_busy, r_busy, t_day


def find_unit(placements: list[Placement], course_id: str, index: int) -> Optional[Placement]:
    return next((p for p in placements if p.course_id == course_id and p.index == index), None)


def _section_errors(prob: Problem, placements: list[Placement], section: str, moving: list, day: int, slots: list) -> list[str]:
    """The two rules only the "sections" format has: blocks of one section on different days, and a student who also attends
    another group's section never in two classes at once."""
    others = [p for p in placements if all(p is not m for m in moving)]
    errs = []
    if not prob.config.split_same_day and any(prob.courses[p.course_id].section == section and p.day == day for p in others):
        errs.append(f"ตอนเรียนนี้มีอีกช่วงในวัน{DAY_SHORT[day]}อยู่แล้ว ต้องอยู่คนละวัน")
    for student, cids in prob.clashes:
        secs = {prob.courses[c].section for c in cids if c in prob.courses}
        if section not in secs:
            continue
        if any(prob.courses[p.course_id].section in secs - {section} and set(p.slots()) & set(slots) for p in others):
            errs.append(f"นักศึกษา {student} (ลงข้ามกลุ่ม) จะมีคาบเรียนซ้อนกัน")
    return errs


def check_move(prob: Problem, placements: list[Placement], pl: Placement, day: int, start: int,
               room_id: Optional[str] = None):
    """Return (room_id or None, [reasons it cannot be placed there]). A joint class moves as one: every group's block, one room."""
    cfg = prob.config
    c = prob.courses[pl.course_id]
    members = _members(prob, placements, pl)
    errs: list[str] = []
    if not (0 <= day < cfg.days) or not cfg.can_start_block(start, pl.length):
        return None, ["ช่วงนี้ใส่บล็อกยาว %d คาบไม่ได้ (เกินวันหรือคร่อมพักกลางวัน)" % pl.length]
    t_busy, g_busy, r_busy, t_day = _occupancy(prob, placements, members)
    slots = [(day, start + i) for i in range(pl.length)]
    teachers = {}
    if prob.source_format == "sections":
        errs += _section_errors(prob, placements, c.section, members, day, slots)
    for m in members:
        mc = prob.courses[m.course_id]
        t, g = prob.teachers[mc.teacher_id], prob.groups[mc.group_id]
        teachers[t.id] = t
        for (d, p) in slots:
            if (d, p) in cfg.blocked:
                errs.append(f"{DAY_SHORT[d]}{p + 1} ถูกปิดไม่ให้จัดเรียน")
            if (d, p) in g.unavailable:
                errs.append(f"กลุ่ม {g.name} ไม่ว่าง {DAY_SHORT[d]}{p + 1}")
            if (d, p) in mc.forbid:
                errs.append(f"วิชานี้ถูกกำหนดไม่ให้จัด {DAY_SHORT[d]}{p + 1}")
            if (d, p) in t.unavailable:
                errs.append(f"ครู {t.name} ไม่ว่าง {DAY_SHORT[d]}{p + 1}")
            if (t.id, d, p) in t_busy:
                errs.append(f"ครู {t.name} สอนวิชาอื่นอยู่ {DAY_SHORT[d]}{p + 1}")
            if (g.id, d, p) in g_busy:
                errs.append(f"กลุ่ม {g.name} มีเรียนวิชาอื่นอยู่ {DAY_SHORT[d]}{p + 1}")
        if cfg.group_max_per_day:
            g_load = sum(p.length for p in placements if all(p is not x for x in members) and p.day == day and prob.courses[p.course_id].group_id == g.id)
            if g_load + pl.length > cfg.group_max_per_day:
                errs.append(f"กลุ่ม {g.name} จะเรียนเกิน {cfg.group_max_per_day} คาบในวัน{DAY_SHORT[day]}")
    for t in teachers.values():   # a teacher who takes the joint class for two groups teaches it once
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
    moving = {id(m) for m in _members(prob, placements, pl)}   # a joint class: all its groups go together, into the same room
    new = [Placement(p.course_id, p.index, day, start, p.length, room) if id(p) in moving else p for p in placements]
    return new, []


def swap(prob: Problem, placements: list[Placement], course_a: str, index_a: int, course_b: str, index_b: int):
    """Two blocks of the same length trade places (each keeps its own teacher and group; rooms are re-picked to fit). Returns (new, errors).
    Each side is checked with the other taken out of the way, so a swap that two single moves could not do (each wants the other's slot) works.
    A joint class is not swapped (it is several groups' block at once): move it instead."""
    a, b = find_unit(placements, course_a, index_a), find_unit(placements, course_b, index_b)
    if a is None or b is None:
        return placements, ["ไม่พบบล็อกที่จะสลับในตาราง"]
    if a is b:
        return placements, ["เลือกบล็อกเดียวกันสองครั้ง"]
    if prob.courses[a.course_id].joint or prob.courses[b.course_id].joint:
        return placements, ["วิชาที่เรียนรวมกันสลับไม่ได้ ให้ย้ายทีละคาบแทน"]
    if a.length != b.length:
        return placements, [f"สลับไม่ได้ เพราะยาวไม่เท่ากัน ({a.length} กับ {b.length} คาบ)"]
    without_b = [p for p in placements if p is not b]
    room_a, errs = check_move(prob, without_b, a, b.day, b.start)
    if errs:
        return placements, [f"{prob.courses[a.course_id].subject}: {e}" for e in errs]
    a2 = Placement(a.course_id, a.index, b.day, b.start, a.length, room_a)
    after_a = [a2 if p is a else p for p in without_b]
    room_b, errs = check_move(prob, after_a, b, a.day, a.start)
    if errs:
        return placements, [f"{prob.courses[b.course_id].subject}: {e}" for e in errs]
    b2 = Placement(b.course_id, b.index, a.day, a.start, b.length, room_b)
    return [a2 if p is a else b2 if p is b else p for p in placements], []
