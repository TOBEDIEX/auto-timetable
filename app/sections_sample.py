"""Invented data in the "sections" workbook shape: the downloadable template and the small / medium / large samples.

A week is filled first (every block gets a day, a start and a room without a clash) and the tables are written from it, so each
sample is known to be solvable in full. The same size always gives the same file. No real person or college is in it.
"""
from __future__ import annotations

import io
import random

DAYS = ["จันทร์", "อังคาร", "พุธ", "พฤหัสบดี", "ศุกร์"]
HOURS = [8, 9, 10, 11, 13, 14, 15, 16]            # periods 1-8; lunch sits between 4 and 5
CLOSED = {(2, 7), (2, 8)}                          # Wednesday periods 7-8: club activities
SIZES = {
    #          groups, periods per group, rooms {type: (count, seats)}, students who also attend another group's section
    "small": (4, 22, {"lecture": (2, 40), "computer_lab": (3, 42), "hall": (1, 90)}, 2),
    "medium": (16, 23, {"lecture": (7, 40), "computer_lab": (7, 42), "electrical_lab": (2, 40), "hall": (1, 100)}, 8),
    "large": (48, 22, {"lecture": (22, 40), "computer_lab": (14, 42), "electrical_lab": (6, 40), "hall": (2, 120)}, 40),
}
DEPTS = [("AI", "เทคโนโลยีปัญญาประดิษฐ์", "computer_lab"), ("IT", "เทคโนโลยีสารสนเทศ", "computer_lab"),
         ("EL", "ไฟฟ้า", "electrical_lab"), ("ACC", "การบัญชี", "computer_lab")]
COMMON = [("30000-1101", "ภาษาไทยเพื่อการสื่อสาร", 2, 0, "2"), ("30000-1201", "ภาษาอังกฤษในงานอาชีพ", 2, 0, "2"),
          ("30000-1401", "คณิตศาสตร์สำหรับงานอาชีพ", 3, 0, "3"), ("30000-1501", "วิทยาศาสตร์เพื่ออาชีพ", 2, 0, "2")]
MAJOR = [("การเขียนโปรแกรม", 1, 3, "4"), ("ระบบฐานข้อมูล", 1, 3, "4"), ("เครือข่ายเบื้องต้น", 1, 2, "3"),
         ("การวิเคราะห์ระบบ", 2, 0, "2"), ("โครงงานวิชาชีพ", 0, 4, "2+2"), ("ปฏิบัติการเฉพาะสาขา", 1, 2, "3"),
         ("ความปลอดภัยในงาน", 2, 0, "2"), ("เทคโนโลยีในสาขา", 2, 2, "2+2")]
NAMES = ["กมล", "จันทนา", "ชัยวัฒน์", "ดารณี", "ธนพล", "นภา", "ปรีชา", "พรทิพย์", "มานพ", "รัตนา", "วิชัย", "ศิริพร", "สมบัติ", "อรุณี"]
SURNAMES = ["ใจดี", "แก้วมณี", "ทองสุข", "บุญมา", "ศรีสวัสดิ์", "วงศ์ใหญ่", "พันธุ์ดี", "มั่นคง"]


def _plant(rng, busy, keys, pattern, rooms, days_taken):
    """[(day, start, room)] for each block of `pattern`, free for every key; blocks on different days. None when there is no place."""
    out, used = [], set(days_taken)
    for length in pattern:
        choices = [(d, s) for d in range(5) for s in range(1, 9) if d not in used and s + length - 1 <= 8
                   and not (s <= 4 < s + length - 1) and not any((d, s + i) in CLOSED for i in range(length))]
        rng.shuffle(choices)
        choices.sort(key=lambda x: x[1] > 4)          # mornings first, so the planted week stays compact
        for d, s in choices:
            cells = [(d, s + i) for i in range(length)]
            if any((k, c) in busy for k in keys for c in cells):
                continue
            room = next((r for r in rooms if not any((r, c) in busy for c in cells)), None)
            if room:
                out.append((d, s, room, length))
                used.add(d)
                break
        else:
            return None
    return out


def workbook(size: str) -> bytes:
    import openpyxl
    n_groups, target, room_spec, n_extra = SIZES[size]
    rng = random.Random(f"sections-{size}")
    rooms = [(f"{ {'lecture': 'LR', 'computer_lab': 'CL', 'electrical_lab': 'EL', 'hall': 'HL'}[t]}{i + 1:02d}", t, seats)
             for t, (n, seats) in room_spec.items() for i in range(n)]
    groups = []                                        # (id, name, dept code, dept, level, size)
    for i in range(n_groups):
        code, dept, _lab = DEPTS[(i // 2) % len(DEPTS)]
        level, sec = 1 + (i // 8) % 2, i % 2 + 1
        batch = i // 16 + 1
        gid = f"{code}-{level}-{sec}" + (f"-{batch}" if batch > 1 else "")
        groups.append((gid, f"ปวส.{level}/{sec} {dept}" + (f" รุ่น {batch}" if batch > 1 else ""), code, dept, f"ปวส.{level}", rng.randint(18, 30)))
    teachers: list = []                                # (id, name, dept)
    load: dict = {}
    busy: set = set()
    sections, planted, subjects = [], {}, {}
    group_load = {g[0]: 0 for g in groups}

    def teacher_for(dept, pattern, type_rooms, gids):
        """A colleague of the department with room left, else a new one."""
        pool = [t for t in teachers if t[2] == dept and load[t[0]] + sum(pattern) <= 18]
        rng.shuffle(pool)
        for t in pool + [None]:
            if t is None:
                tid = f"T{len(teachers) + 1:03d}"
                t = (tid, f"ครู{rng.choice(NAMES)} {rng.choice(SURNAMES)}", dept)
                fresh = True
            else:
                fresh = False
            plan = _plant(rng, busy, [t[0]] + gids, pattern, type_rooms, ())
            if plan:
                if fresh:
                    teachers.append(t)
                    load[t[0]] = 0
                return t[0], plan
        return None, None

    def add(subject, gids, rtype, dept):
        code, name, theory, practice, pattern = subject
        blocks = [int(x) for x in pattern.split("+")]
        heads = sum(g[5] for g in groups if g[0] in gids)
        fit = [r[0] for r in rooms if r[1] == rtype and r[2] >= heads + 2]
        tid, plan = teacher_for(dept, blocks, fit, gids)
        if not tid:
            return False
        sid = f"S{len(sections) + 1:04d}"
        sections.append([sid, code, name, tid, list(gids), heads, sum(blocks), pattern, rtype])
        planted[sid] = plan
        subjects[code] = [code, name, dept, theory, practice, max(1, theory + practice - 1), sum(blocks), pattern, rtype]
        load[tid] += sum(blocks)
        for d, s, room, length in plan:
            for i in range(length):
                for key in [tid, room] + gids:
                    busy.add((key, (d, s + i)))
        for g in gids:
            group_load[g] += sum(blocks)
        return True

    for i in range(0, n_groups - 1, 2):                # one subject per pair of sections of a level, taught together in the hall
        add((*COMMON[1][:4], COMMON[1][4]), [groups[i][0], groups[i + 1][0]], "hall", "สามัญ")
    for g in groups:
        _gid, _name, code, dept, _level, _size = g
        lab = next(x[2] for x in DEPTS if x[0] == code)
        for c in COMMON:
            if c[0] != COMMON[1][0]:
                add(c, [g[0]], "lecture", "สามัญ")
        k = 0
        order = list(range(len(MAJOR)))
        rng.shuffle(order)
        while group_load[g[0]] < target and k < len(order):
            m = order[k]
            name, theory, practice, pattern = MAJOR[m]
            add((f"3{code}-{2001 + m}", f"{name} ({dept})", theory, practice, pattern), [g[0]], lab if practice else "lecture", dept)
            k += 1

    students, by_group = [], {}
    for gi, g in enumerate(groups):
        for n in range(g[5]):
            st = f"69{gi + 1:03d}{n + 1:03d}"
            students.append([st, f"นักศึกษา {rng.choice(NAMES)} {rng.choice(SURNAMES)}", g[0]])
            by_group.setdefault(g[0], []).append(st)
    cells = lambda sid: {(d, s + i) for d, s, _r, n in planted[sid] for i in range(n)}
    extras, taken = [], set()
    pool = [s for s in sections if len(s[4]) == 1]
    for _try in range(4000):
        if len(extras) >= n_extra:
            break
        sec = rng.choice(pool)
        g = rng.choice(groups)
        st = rng.choice(by_group[g[0]])
        if g[0] in sec[4] or st in taken or any(cells(sec[0]) & cells(x[0]) for x in sections if g[0] in x[4]):
            continue
        if not any(r[1] == sec[8] and r[2] >= sec[5] + 1 and r[0] == planted[sec[0]][0][2] for r in rooms):
            continue
        taken.add(st)
        sec[5] += 1
        extras.append([st, sec[0], sec[1], "ลงทะเบียนเรียนซ้ำ/ตกค้าง"])

    off = []
    for tid, _name, _dept in teachers:
        free = [(d, p) for d in range(5) for p in range(1, 9) if (tid, (d, p)) not in busy and (d, p) not in CLOSED]
        if free and rng.random() < 0.5:
            d, p = rng.choice(free)
            half = range(1, 5) if p <= 4 else range(5, 9)
            off += [[tid, DAYS[d], q, "ประชุม/อบรม"] for q in half if (d, q) in free]

    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    def sheet(name, head, rows, width=18):
        ws = wb.create_sheet(name)
        ws.append(head)
        for r in rows:
            ws.append(r)
        for col in range(len(head)):
            ws.column_dimensions[openpyxl.utils.get_column_letter(col + 1)].width = width

    sheet("README", ["หัวข้อ", "รายละเอียด"], [
        ["ชุดข้อมูล", f"ข้อมูลสมมติขนาด {size} ของระบบ ใช้ทดลองหรือแก้เป็นข้อมูลจริง"],
        ["timeslots", "วันและคาบ 1-8 (พักกลางวันระหว่างคาบ 4 กับ 5) is_available=0 คือห้ามจัด"],
        ["teachers", "ครู และจำนวนคาบสอนสูงสุดต่อวัน/ต่อสัปดาห์"], ["teacher_unavailability", "คาบที่ครูไม่สะดวก 1 แถว = 1 คาบ"],
        ["rooms", "ห้อง ประเภท และความจุ"], ["sections", "ตอนเรียน: วิชา ครู กลุ่ม (เรียนรวมคั่นด้วย ;) จำนวนคน คาบ/สัปดาห์ การแบ่งคาบ ประเภทห้อง"],
        ["extra_enrollments", "นักศึกษาที่ลงเรียนตอนเรียนของกลุ่มอื่นเพิ่ม"],
        ["ผลลัพธ์", "CSV: section_id, meeting_no, day, start_period, length, room_id"]], 60)
    sheet("timeslots", ["day", "day_order", "period", "time", "is_available", "note"],
          [[d, i + 1, p + 1, f"{h:02d}:00-{h + 1:02d}:00", 0 if (i, p + 1) in CLOSED else 1, "กิจกรรม" if (i, p + 1) in CLOSED else None]
           for i, d in enumerate(DAYS) for p, h in enumerate(HOURS)])
    sheet("teachers", ["teacher_id", "teacher_name", "department", "max_periods_per_day", "max_periods_per_week"],
          [[t, n, d, 8, 18] for t, n, d in teachers])
    sheet("teacher_unavailability", ["teacher_id", "day", "period", "reason"], off)
    sheet("rooms", ["room_id", "room_name", "room_type", "capacity", "building"],
          [[r, f"ห้อง {r}", t, c, "อาคาร 1"] for r, t, c in rooms])
    sheet("subjects", ["subject_id", "subject_name", "department", "theory", "practice", "credits", "periods_per_week", "block_pattern", "room_type"],
          sorted(subjects.values()))
    sheet("groups", ["group_id", "group_name", "department", "level", "size"], [[g[0], g[1], g[3], g[4], g[5]] for g in groups])
    sheet("sections", ["section_id", "subject_id", "subject_name", "teacher_id", "group_ids", "total_students", "periods_per_week", "block_pattern", "required_room_type"],
          [[s[0], s[1], s[2], s[3], ";".join(s[4]), s[5], s[6], s[7], s[8]] for s in sections])
    sheet("students", ["student_id", "student_name", "group_id"], students)
    sheet("extra_enrollments", ["student_id", "section_id", "subject_id", "note"], extras)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
