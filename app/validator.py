"""Pre-solve validation: reference checks and quick feasibility (capacity) checks."""
from __future__ import annotations

from collections import defaultdict

from .loader import Issue
from .model import Problem, piece_lengths


def validate(prob: Problem) -> list[Issue]:
    issues: list[Issue] = []
    cfg = prob.config
    total_slots = cfg.total_slots

    # --- references --------------------------------------------------------
    for c in prob.courses.values():
        if c.group_id not in prob.groups:
            issues.append(Issue("error", "courses.csv", c.row, f"วิชา {c.id}: ไม่พบกลุ่มเรียน '{c.group_id}'",
                                "เพิ่มกลุ่มใน groups.csv หรือแก้รหัสกลุ่ม"))
        if c.teacher_id not in prob.teachers:
            issues.append(Issue("error", "courses.csv", c.row, f"วิชา {c.id}: ไม่พบครู '{c.teacher_id}'",
                                "เพิ่มครูใน teachers.csv หรือแก้รหัสครู"))
        if not any(cfg.can_start_block(s, c.block) for s in range(cfg.periods)):
            issues.append(Issue("error", "courses.csv", c.row,
                                f"วิชา {c.id}: คาบติดกัน {c.block} ไม่มีช่วงเวลาที่ลงได้ (คาบพักคั่นอยู่)",
                                "ลดจำนวนคาบติดกัน หรือแก้ตั้งค่าคาบพัก"))
        elif c.periods % c.block != 0:
            issues.append(Issue("warn", "courses.csv", c.row,
                                f"วิชา {c.id}: {c.periods} คาบ หารด้วยบล็อก {c.block} ไม่ลงตัว",
                                "ระบบจะแบ่งเป็น " + " + ".join(str(n) for n in piece_lengths(c.periods, c.block)) + " คาบ (ไม่เหลือคาบเดี่ยว)"))
    for s in prob.students.values():
        if s.group_id not in prob.groups:
            issues.append(Issue("warn", "students.csv", s.row, f"นักเรียน {s.id}: ไม่พบกลุ่ม '{s.group_id}'", "แก้รหัสกลุ่ม"))

    # --- room type / capacity -----------------------------------------------
    for c in prob.courses.values():
        g = prob.groups.get(c.group_id)
        if g is None:
            continue
        of_type = [r for r in prob.rooms.values() if r.type == c.room_type]
        if not of_type:
            issues.append(Issue("error", "courses.csv", c.row,
                                f"วิชา {c.id} ต้องใช้ห้องประเภท '{c.room_type}' แต่ไม่มีห้องประเภทนี้",
                                "เพิ่มห้องประเภทนี้ใน rooms.csv หรือแก้ประเภทห้องของวิชา"))
        elif not any(r.capacity >= g.size for r in of_type):
            mx = max(r.capacity for r in of_type)
            issues.append(Issue("error", "groups.csv", g.row,
                                f"กลุ่ม {g.id} มี {g.size} คน แต่ห้อง '{c.room_type}' ใหญ่สุดจุ {mx} (วิชา {c.id})",
                                f"เพิ่มห้องความจุ ≥ {g.size} หรือแบ่งกลุ่ม"))

    # --- load / capacity checks --------------------------------------------
    t_load = defaultdict(int)
    g_load = defaultdict(int)
    type_load = defaultdict(int)
    for c in prob.courses.values():
        t_load[c.teacher_id] += c.periods
        g_load[c.group_id] += c.periods
        type_load[c.room_type] += c.periods

    for tid, load in t_load.items():
        t = prob.teachers.get(tid)
        if not t:
            continue
        avail = total_slots - len(t.unavailable)
        per_day_cap = t.max_per_day * cfg.days
        limit = min(avail, per_day_cap)
        if load > limit:
            why = "ช่วงเวลาที่ว่างทั้งหมด" if avail <= per_day_cap else f"เพดานสอน {t.max_per_day} คาบ/วัน"
            issues.append(Issue("error", "teachers.csv", t.row,
                                f"ครู {t.name} ({tid}) ถูกกำหนด {load} คาบ แต่รับได้สูงสุด {limit} ({why})",
                                "ย้ายวิชาให้ครูคนอื่น ลดคาบ หรือปลดเวลาไม่ว่าง"))
        elif load > 0.9 * limit:
            issues.append(Issue("warn", "teachers.csv", t.row,
                                f"ครู {t.name} ({tid}) โหลด {load}/{limit} คาบ แน่นมาก อาจจัดไม่ลงตัว", ""))
        if t.unavailable and len(t.unavailable) == total_slots:
            issues.append(Issue("warn", "teachers.csv", t.row, f"ครู {tid} ไม่ว่างทุกคาบ", "ตรวจรูปแบบเวลาไม่ว่าง"))
    for gid, load in g_load.items():
        g = prob.groups.get(gid)
        if g and load > total_slots:
            issues.append(Issue("error", "groups.csv", g.row,
                                f"กลุ่ม {g.name} ({gid}) ถูกกำหนด {load} คาบ แต่สัปดาห์มี {total_slots} คาบ",
                                "ลดจำนวนคาบของวิชาในกลุ่มนี้"))
    for rtype, load in type_load.items():
        n_rooms = sum(1 for r in prob.rooms.values() if r.type == rtype)
        cap = n_rooms * total_slots
        if n_rooms and load > cap:
            issues.append(Issue("error", "rooms.csv", 0,
                                f"ห้องประเภท '{rtype}' มี {n_rooms} ห้อง รับได้ {cap} คาบ/สัปดาห์ แต่ต้องใช้ {load}",
                                "เพิ่มห้องประเภทนี้"))
        elif n_rooms and load > 0.85 * cap:
            issues.append(Issue("warn", "rooms.csv", 0,
                                f"ห้อง '{rtype}' ใช้ {load}/{cap} คาบ ({round(100 * load / cap)}%) แน่นมาก มีโอกาสวางไม่ครบ",
                                "เพิ่มห้องประเภทนี้ หรือลดคาบ/บล็อกติดกัน"))
    return issues


def has_errors(issues: list[Issue]) -> bool:
    return any(i.level == "error" for i in issues)
