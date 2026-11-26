"""Make *any* parsed input schedulable without asking the user to fix anything.

Every repair is recorded as an Issue(level="fix") so it is visible afterwards, but nothing
blocks. What cannot be repaired honestly (e.g. a teacher given more periods than the week
has) is left to the solver, which schedules what fits and reports the rest.
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict
from statistics import median

from .loader import Issue, _fz
from .model import Group, Problem, Room, Teacher


def _fix(issues: list, kind: str, msg: str, file: str = "", hint: str = "") -> None:
    issues.append(Issue("fix", file, 0, msg, hint, kind))


def autofix(prob: Problem, issues: list) -> None:
    cfg = prob.config
    slots = cfg.total_slots

    # --- 0. period count: widen the day if a file mentions later periods than we have -------------
    # (handled by caller via config; nothing to do here)

    # --- 1. courses that name no teacher / group: give each a private placeholder -----------------
    for c in prob.courses.values():
        if not c.teacher_id and not c.candidates and prob.source_format != "official":
            tid = f"ไม่ระบุครู-{c.id}"
            prob.teachers[tid] = Teacher(tid, "(ไม่ระบุครู)", cfg.usable_periods, set(), 0)
            c.teacher_id = tid
            _fix(issues, "no_teacher", f"วิชา {c.id} ไม่มีครู: สร้างครูสมมติให้ (ไม่ทำให้เวลาชนกับใคร)", "courses")
        if not c.group_id:
            gid = f"ไม่ระบุกลุ่ม-{c.id}"
            prob.groups[gid] = Group(gid, "(ไม่ระบุกลุ่ม)", 30, 0)
            c.group_id = gid
            _fix(issues, "no_group", f"วิชา {c.id} ไม่มีกลุ่มเรียน: สร้างกลุ่มสมมติให้", "courses")

    # --- 2. references to teachers / groups that do not exist: create them ------------------------
    made_t, made_g = [], []
    for c in prob.courses.values():
        if c.teacher_id and c.teacher_id not in prob.teachers:
            prob.teachers[c.teacher_id] = Teacher(c.teacher_id, c.teacher_id, cfg.usable_periods, set(), 0)
            made_t.append(c.teacher_id)
        if c.group_id not in prob.groups:
            prob.groups[c.group_id] = Group(c.group_id, c.group_id, 30, 0)
            made_g.append(c.group_id)
    if made_t:
        _fix(issues, "ref_created", f"พบครู {len(set(made_t))} คนในรายวิชาที่ไม่มีในไฟล์ครู: สร้างให้อัตโนมัติ",
             "teachers", "ตัวอย่าง: " + ", ".join(sorted(set(made_t))[:3]))
    if made_g:
        _fix(issues, "ref_created", f"พบกลุ่มเรียน {len(set(made_g))} กลุ่มในรายวิชาที่ไม่มีในไฟล์กลุ่ม: สร้างให้ (สมมติ 30 คน)",
             "groups", "ตัวอย่าง: " + ", ".join(sorted(set(made_g))[:3]))
    for s in list(prob.students.values()):
        if s.group_id not in prob.groups:
            del prob.students[s.id]  # a student of an unknown group cannot be shown a timetable
    # --- 3. clamp blocks that can never fit ---------------------------------------------------------
    longest = max((n for n in range(1, cfg.periods + 1) if any(cfg.can_start_block(s, n) for s in range(cfg.periods))), default=1)
    for c in prob.courses.values():
        if c.block > longest:
            _fix(issues, "block_clamped", f"วิชา {c.id}: คาบติดกัน {c.block} ยาวเกินช่วงว่างที่มี ลดเป็น {longest}", "courses")
            c.block = longest

    # --- 4. rooms ----------------------------------------------------------------------------------
    types_needed: Counter = Counter()      # periods per week that need each room type
    groups_of = defaultdict(set)
    for c in prob.courses.values():
        types_needed[c.room_type] += c.periods
        groups_of[c.room_type].add(c.group_id)
    if not prob.rooms:
        max_size = max((g.size for g in prob.groups.values()), default=40)
        cap = max(40, max_size)
        for rtype, periods in types_needed.items():
            # enough rooms to run at ~50% occupancy, but never more rooms than groups that could use them at once
            n = max(1, min(math.ceil(periods / (slots * 0.5)), len(groups_of[rtype])))
            for i in range(n):
                rid = f"AUTO-{rtype}-{i + 1}"
                prob.rooms[rid] = Room(rid, f"{rtype} {i + 1}", cap, rtype, 0)
            _fix(issues, "rooms_generated",
                 f"ไม่มีข้อมูลห้อง: สร้างห้อง '{rtype}' {n} ห้อง (จุ {cap}) ให้พอกับจำนวนคาบ", "rooms")
    else:
        have = Counter(r.type for r in prob.rooms.values())
        default_type = have.most_common(1)[0][0]
        remap = {}
        for rtype in types_needed:
            if rtype not in have:
                # nearest existing type by name, else the most common one
                near = next((t for t in have if _fz(t) in _fz(rtype) or _fz(rtype) in _fz(t)), default_type)
                remap[rtype] = near
        for c in prob.courses.values():
            if c.room_type in remap:
                c.room_type = remap[c.room_type]
        for old, new in remap.items():
            _fix(issues, "room_type_remap",
                 f"ไม่มีห้องประเภท '{old}': ให้วิชาเหล่านี้ใช้ห้อง '{new}' แทน ({types_needed[old]} คาบ)", "rooms")

    # groups bigger than every suitable room: match against the biggest room instead
    relaxed = []
    for g in prob.groups.values():
        if prob.source_format == "official":
            break  # the competition files state capacities themselves: a group that fits no room stays unplaced and is reported
        types = {c.room_type for c in prob.courses.values() if c.group_id == g.id}
        for t in types:
            caps = [r.capacity for r in prob.rooms.values() if r.type == t]
            if caps and max(caps) < g.size:
                g.relax_to = min(g.relax_to or g.size, max(caps))
                relaxed.append(g.name)
    if relaxed:
        _fix(issues, "capacity_relaxed",
             f"{len(set(relaxed))} กลุ่มมีนักเรียนมากกว่าห้องที่ใหญ่สุด: จัดลงห้องใหญ่สุดที่มี",
             "groups", "ตัวอย่าง: " + ", ".join(sorted(set(relaxed))[:3]))

    # --- 5. teachers: impossible availability / daily caps ------------------------------------------
    load = defaultdict(int)
    for c in prob.courses.values():
        if c.teacher_id:
            load[c.teacher_id] += c.periods
    raised, cleared = [], []
    for tid, t in prob.teachers.items():
        n = load.get(tid, 0)
        if t.unavailable and len(t.unavailable) >= slots:
            t.unavailable = set()
            cleared.append(t.name)
        if n and t.max_per_day * cfg.days < n and t.max_per_day < cfg.usable_periods:
            t.max_per_day = min(cfg.usable_periods, max(t.max_per_day, math.ceil(n / cfg.days)))
            raised.append(t.name)
    if cleared:
        _fix(issues, "avail_cleared", f"ครู {len(cleared)} คนถูกระบุว่าไม่ว่างทุกคาบ: ยกเลิกข้อจำกัดนี้",
             "teachers", ", ".join(cleared[:3]))
    if raised:
        _fix(issues, "cap_raised", f"ครู {len(raised)} คนมีคาบมากกว่าเพดานต่อวันที่ตั้งไว้: ปรับเพดานให้พอ",
             "teachers", ", ".join(raised[:3]))
    over = []
    for tid, n in load.items():
        t = prob.teachers[tid]
        if n > cfg.total_slots - len(t.unavailable):
            over.append(t.name)
    if over:
        _fix(issues, "overload",
             f"ครู {len(over)} คนมีคาบมากกว่าเวลาที่มีทั้งสัปดาห์: ระบบจะจัดเท่าที่ลงได้ที่สุดและรายงานส่วนที่เหลือ",
             "teachers", ", ".join(over[:3]))
