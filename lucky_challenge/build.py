"""Generate the competition inputs and check the planted schedules.

From the repository root: python lucky_challenge/build.py
Pilot: python lucky_challenge/build.py --pilot --problem 1
Full benchmark: python lucky_challenge/build.py --benchmark --problem 1
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from time import perf_counter

from ortools.sat.python import cp_model

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from app import conditions, official, rules_th
from app.agent import run_agent
from app.loader import auto_load, parse_slots
from app.model import Placement
from app.verify import verify

DAYS = ("จันทร์", "อังคาร", "พุธ", "พฤหัสบดี", "ศุกร์")
SHORT = ("จ.", "อ.", "พ.", "พฤ.", "ศ.")
PERIODS = (0, 1, 2, 3, 5, 6, 7, 8)
WEEK = {(day, period) for day in range(5) for period in PERIODS}
SEEDS = (7, 19, 42, 73, 101)
TEACHERS = (
    "ครูธนพล", "ครูมนัสวี", "ครูสาริศา", "ครูวรภพ", "ครูพิมพ์ชนก",
    "ครูณัฐวุฒิ", "ครูกัญญารัตน์", "ครูภาคิน", "ครูวิภาดา", "ครูศุภกร",
    "ครูมัลลิกา", "ครูชยุต", "ครูจิราภรณ์", "ครูปริญญา", "ครูธัญชนก",
)
TOPICS = (
    "เครือข่ายคอมพิวเตอร์", "ความมั่นคงข้อมูล", "ระบบปฏิบัติการ", "ฐานข้อมูล",
    "การพัฒนาเว็บ", "สถาปัตยกรรมคอมพิวเตอร์", "ระบบอัตโนมัติ", "การทดสอบซอฟต์แวร์",
    "ประมวลผลสัญญาณ", "ออกแบบวงจร", "การจัดการอุปกรณ์", "การเขียนโปรแกรม",
    "งานบริการดิจิทัล", "การสื่อสารข้อมูล", "การประยุกต์ไมโครคอนโทรลเลอร์",
)
TITLES = (
    "แล็บเครือข่ายสองห้อง", "ครูข้ามกลุ่มและเวลาสอนจำกัด",
    "เรียนรวมและช่วงปฏิบัติต่อเนื่อง", "ปรับตารางตามประกาศหลายเงื่อนไข",
    "แฟ้มจากหลายแผนกและตารางคำตอบเดียว",
)

@dataclass
class Lesson:
    groups: tuple[int, ...]
    teachers: tuple[int, ...]
    room: int
    day: int
    start: int
    length: int
    pin: bool = False

    def slots(self):
        return {(self.day, p) for p in range(self.start, self.start + self.length)}


def code(prefix, index):
    return f"{prefix}{index + 1:02d}"


def dump_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def write_csv(path, header, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        if header:
            writer.writerow(header)
        writer.writerows(rows)


def split(rng, length, choices):
    blocks = []
    while length:
        block = rng.choice([n for n in choices if n <= length])
        blocks.append(block)
        length -= block
    rng.shuffle(blocks)
    return blocks


def design(number):
    rng = random.Random(72600 + number)
    number_groups = 8
    number_teachers = {1: 12, 2: 12, 3: 15, 4: 12, 5: 14}[number]
    sizes = [24, 28, 32, 23, 29, 31, 25, 27][:number_groups]
    rooms = [("ห้องทฤษฎี", 38)] * 8
    if number == 1:
        rooms[:2] = [("ห้องเครือข่าย", 34), ("ห้องเครือข่าย", 28)]
    if number == 3:
        rooms[:2] = [("ห้องปฏิบัติการ", 96), ("ห้องปฏิบัติการ", 56)]
        rooms[2:] = [("ห้องปฏิบัติการ", 34)] * 6
    if number == 5:
        rooms = [(f"ห้องเฉพาะทาง {i + 1}", 36) for i in range(number_groups)]

    lessons = []
    busy = defaultdict(set)
    for day in range(5):
        for section, start in enumerate((0, 5)):
            lanes = list(range(number_groups))
            rng.shuffle(lanes)
            if number == 1:
                if sizes[lanes[1]] > 28:
                    other = next(i for i in range(2, 8) if sizes[lanes[i]] <= 28)
                    lanes[1], lanes[other] = lanes[other], lanes[1]
            missing = {}
            if number == 3 and (day, section) != (4, 1):
                joint_room = 0 if (day + section) % 3 else 1
                headcount = 3 if joint_room == 0 else 2
                joint_groups = lanes[:headcount]
                if joint_room == 1 and sum(sizes[g] for g in joint_groups) > 56:
                    joint_groups = sorted(lanes, key=sizes.__getitem__)[:headcount]
                group_length = 3 if (day + section) % 2 else 4
                joint_teachers = tuple(rng.sample(range(3), headcount))
                lessons.append(Lesson(tuple(joint_groups), joint_teachers, joint_room, day, start, group_length))
                remaining = [group for group in lanes if group not in joint_groups]
                available_rooms = [room for room in range(8) if room != joint_room]
                rng.shuffle(available_rooms)
                lanes = dict(zip(available_rooms, remaining))
            else:
                lanes = dict(enumerate(lanes))
            if number == 1:
                if (day, section) in ((1, 0), (3, 1), (4, 1)):
                    missing[1] = 1
                if section == 1:
                    missing.update({2 + (day % 3): 2, 5 + (day % 3): 2})
            if number == 2 and section == 1:
                missing.update({(day + j * 2) % 8: 1 for j in range(3)})
            if number == 4:
                if (day, section) == (4, 1):
                    missing = dict.fromkeys(lanes, 1)
                elif section == 1:
                    missing.update({(day + j * 2) % 8: 1 for j in range(3)})
            if number == 5 and section == 1:
                missing.update({(day + j * 2) % 8: 1 for j in range(2)})

            batches = []
            for room, group in lanes.items():
                total = 4 - missing.get(room, 0)
                choices = (1, 1, 1, 2, 2, 3) if number == 5 else (1, 1, 2, 2, 3, 4)
                at = start
                for length in split(rng, total, choices):
                    batches.append(Lesson((group,), (), room, day, at, length))
                    at += length
            # Colour the intervals with teachers. Starting in time order means a free
            # teacher exists as long as the simultaneous class count fits the pool.
            rng.shuffle(batches)
            pool = list(range(3 if number == 3 else 0, number_teachers))
            for lesson in sorted(batches, key=lambda item: item.start):
                eligible = [t for t in pool if not busy[t] & lesson.slots()]
                rng.shuffle(eligible)
                teacher = min(eligible, key=lambda t: (
                    sum(d == day for d, _ in busy[t]) + (3 if number == 2 and t >= 6 else 0),
                    len(busy[t]),
                ))
                lesson.teachers = (teacher,)
                busy[teacher] |= lesson.slots()
                lessons.append(lesson)

    rng.shuffle(lessons)
    source_periods = {n: WEEK for n in range(number_teachers)}
    day_caps = {}
    if number in (2, 5):
        for t in range(number_teachers):
            extra = sorted(WEEK - busy[t])
            source_periods[t] = busy[t] | set(rng.sample(extra, min(len(extra), 5 if number == 5 else (4 if t < 6 else 10))))
    if number == 2:
        day_caps = {t: max(sum(d == day for d, _ in busy[t]) for day in range(5)) for t in range(number_teachers)}
    if number == 5:
        pins, uniqueness = unique_pins(lessons, source_periods, rng)
        for i in pins:
            lessons[i].pin = True
    else:
        uniqueness = None
    return lessons, sizes, rooms, number_teachers, busy, source_periods, day_caps, uniqueness


def unique_pins(lessons, teacher_slots, rng):
    """Prove uniqueness of the published instance, including its room choice.

    Each subject has one assigned teacher and exactly one room of its required type.
    Each subject has a single block. Daily group/teacher caps are 8 and lunch is
    excluded by the domains, so clash constraints already imply both caps.
    """
    def resources(lesson):
        return (("g", lesson.groups[0]), ("t", lesson.teachers[0]), ("r", lesson.room))

    domains = []
    for lesson in lessons:
        allowed = teacher_slots[lesson.teachers[0]]
        domains.append([
            (day, p) for day, p in sorted(WEEK)
            if all((day, period) in allowed for period in range(p, p + lesson.length))
        ])

    def alternative_status(active, budget):
        occupied = defaultdict(set)
        for i in sorted(active):
            lesson = lessons[i]
            for who in resources(lesson):
                occupied[who].update(lesson.slots())
        model = cp_model.CpModel()
        other_occupancy, original = defaultdict(list), []
        for i, lesson in enumerate(lessons):
            if i in active:
                continue
            use = resources(lesson)
            starts = []
            for day, period in domains[i]:
                slots = [(day, p) for p in range(period, period + lesson.length)]
                if any(occupied[who].intersection(slots) for who in use):
                    continue
                var = model.new_bool_var(f"s_{i}_{day}_{period}")
                starts.append(var)
                for who in use:
                    for slot in slots:
                        other_occupancy[who, slot].append(var)
                if (day, period) == (lesson.day, lesson.start):
                    original.append(var)
            model.add_exactly_one(starts)
        for vars_ in other_occupancy.values():
            if len(vars_) > 1:
                model.add_at_most_one(vars_)
        if len(original) != len(lessons) - len(active):
            raise ValueError("Planted solution excluded by alternative model")
        model.add(sum(original) <= len(original) - 1)

        solver = cp_model.CpSolver()
        solver.parameters.num_search_workers = 1
        solver.parameters.max_deterministic_time = budget
        return solver.solve(model)

    order = list(range(len(lessons)))
    pins = set(order)
    rng.shuffle(order)
    for i in order:
        without = pins - {i}
        if alternative_status(without, 0.2) == cp_model.INFEASIBLE:
            pins = without
    status = alternative_status(pins, 5.0)
    if status != cp_model.INFEASIBLE:
        raise ValueError(f"Uniqueness proof did not finish: {status}")
    return pins, {"status_with_witness_excluded": "INFEASIBLE", "pinned_subjects": len(pins), "total_subjects": len(lessons)}


def room_name(number, room):
    if number == 1 and room < 2:
        return f"ห้องเครือข่าย {room + 1}"
    if number == 3 and room < 2:
        return ("ห้องปฏิบัติการรวมใหญ่", "ห้องปฏิบัติการรวมกลาง")[room]
    return f"ห้องเรียน {room + 1:02d}"


def make_conditions(number, lessons, busy, source_periods, day_caps):
    # Each entry carries the exact effect we expect the Thai parser to produce.
    lines = []

    def add(text, action, **effect):
        lines.append((text, {"action": action, **effect}))

    if number == 1:
        for day, p in ((1, 3), (4, 8)):
            add(f"ห้องเครือข่าย 2 ปิดวัน{DAYS[day]} คาบ {p + 1}", "room_unavailable", room="R02", slots={(day, p)})
    if number == 2:
        for t in (0, 1, 2):
            day, p = min(source_periods[t] - busy[t])
            add(f"{TEACHERS[t]}ไม่ว่างวัน{DAYS[day]} คาบ {p + 1}", "teacher_unavailable", teacher=code("T", t), slots={(day, p)})
            add(f"{TEACHERS[t]}สอนไม่เกิน {day_caps[t]} คาบต่อวัน", "teacher_max_per_day", teacher=code("T", t), value=day_caps[t])
    if number == 3:
        for i, lesson in enumerate(lessons):
            if len(lesson.groups) == 3 and lesson.length == 4:
                add(f"ล็อกวิชา {code('S', i)} ให้เริ่มเรียนวัน{DAYS[lesson.day]} คาบ {lesson.start + 1}",
                    "subject_pin", course_ids=[f"{code('G', g)}|{code('S', i)}" for g in sorted(lesson.groups)],
                    day=lesson.day, period=lesson.start + 1)
                break
    if number == 4:
        add("ห้ามจัดเรียนหลัง 17:00 ทุกวัน", "block_time", slots={(d, 9) for d in range(5)})
        add("งดเรียนวันศุกร์ คาบ 9", "block_time", slots={(4, 8)})
        for g in (0, 2, 4):
            occupied = set().union(*(item.slots() for item in lessons if g in item.groups))
            spare = sorted(WEEK - occupied - {(4, 8)})
            if spare:
                day, p = spare[0]
                add(f"กลุ่ม ปวช.2/{g + 1} ไม่ว่างวัน{DAYS[day]} คาบ {p + 1}", "group_unavailable",
                    group=code("G", g), slots={(day, p)})
        for room in (0, 2, 4):
            occupied = set().union(*(item.slots() for item in lessons if item.room == room))
            spare = sorted(WEEK - occupied - {(4, 8)})
            if spare:
                day, p = spare[-1]
                add(f"{room_name(number, room)} ปิดวัน{DAYS[day]} คาบ {p + 1}", "room_unavailable",
                    room=code("R", room), slots={(day, p)})
        for t in (0, 1, 2):
            day, p = min(WEEK - busy[t] - {(4, 8)})
            add(f"{TEACHERS[t]}ไม่ว่างวัน{DAYS[day]} คาบ {p + 1}", "teacher_unavailable",
                teacher=code("T", t), slots={(day, p)})
            cap = max(sum(d == day for d, _ in busy[t]) for day in range(5))
            add(f"{TEACHERS[t]}สอนไม่เกิน {cap} คาบต่อวัน", "teacher_max_per_day", teacher=code("T", t), value=cap)
        add(f"{TEACHERS[3]}สอนไม่เกิน {len(busy[3])} คาบต่อสัปดาห์", "teacher_max_per_week",
            teacher="T04", value=len(busy[3]))
        adjust = next(i for i, item in enumerate(lessons) if item.length == 2)
        lesson = lessons[adjust]
        sid = code("S", adjust)
        cid = f"{code('G', lesson.groups[0])}|{sid}"
        add(f"วิชา {sid} เหลือ 2 คาบ", "subject_periods", course_ids=[cid], value=2)
        for i, lesson in enumerate(lessons[:5]):
            sid = code("S", i)
            cid = f"{code('G', lesson.groups[0])}|{sid}"
            if i < 2:
                add(f"ล็อกวิชา {sid} ให้เริ่มเรียนวัน{DAYS[lesson.day]} คาบ {lesson.start + 1}",
                    "subject_pin", course_ids=[cid], day=lesson.day, period=lesson.start + 1)
            else:
                day = (lesson.day + 1) % 5
                add(f"วิชา {sid} ไม่จัดวัน{DAYS[day]}", "subject_forbid", course_ids=[cid],
                    slots={(day, p) for p in PERIODS + (9,)})
        return lines, adjust
    return lines, None


def generate(number):
    lessons, sizes, rooms, teacher_count, busy, teacher_slots, caps, uniqueness = design(number)
    rules, adjusted = make_conditions(number, lessons, busy, teacher_slots, caps)
    folder = HERE / f"problem_{number}"
    data = folder / "data"
    data.mkdir(parents=True, exist_ok=True)
    max_period = 10 if number == 4 else 9
    write_csv(data / "timeslot.csv", ("timeslot_id", "day", "period", "start", "end"), [
        (d * max_period + p, day, p, f"{7 + p:02d}:00", f"{8 + p:02d}:00")
        for d, day in enumerate(("Mon", "Tue", "Wed", "Thu", "Fri"))
        for p in range(1, max_period + 1)
    ])
    write_csv(data / "config.csv", None, [
        ("ภาคเรียน", 2), ("ปีการศึกษา", 2569), ("ตารางที่", number),
        ("วันที่เริ่ม", "19/10/2569"), ("วันที่สิ้นสุด", "20/02/2570"),
        ("คาบพัก", 5), ("เพดานคาบต่อวัน", 8), ("คาบติดกันสูงสุด", 4),
        ("แบ่งวิชาในวันเดียวกัน", "ไม่"), ("ต่อวิชาข้ามพักเที่ยง", "ไม่"),
    ])

    def numeric(value, i):
        return f" {value}.0 " if number == 5 and i % 3 == 0 else value

    write_csv(data / "room.csv", ("room_id", "room_name", "ประเภท", "capacity"), [
        (code("R", i), room_name(number, i), name, numeric(capacity, i))
        for i, (name, capacity) in enumerate(rooms)
    ])
    write_csv(data / "student_group.csv", ("group_id", "group_name", "student_count", "advisor"), [
        (code("G", i), f"ปวช.2/{i + 1}", numeric(size, i), "") for i, size in enumerate(sizes)
    ])
    teacher_rows = []
    for t in range(teacher_count):
        name = TEACHERS[0] if number == 5 and t == 1 else TEACHERS[t]
        unavailable = ";".join(f"{SHORT[d]}{p + 1}" for d, p in sorted(WEEK - teacher_slots[t]))
        tid = f" {code('T', t)} " if number == 5 and t % 3 == 0 else code("T", t)
        role = "ครูประจำ" if t % 4 else ""
        dept = "สามัญ" if number == 5 and t == 1 else "คอมพิวเตอร์"
        teacher_rows.append((tid, name, role, dept, "", "", unavailable, "" if t < 3 else caps.get(t, "")))
    write_csv(data / "teacher.csv", (
        "teacher_id", "teacher_name", "ตำแหน่ง", "แผนก", "ชั่วโมงสอน", "เวลาไม่สะดวก", "เวลาไม่ว่าง", "max_per_day",
    ), teacher_rows)
    subjects, teach, register = [], [], []
    expected_teachers, placements = {}, []
    for i, lesson in enumerate(lessons):
        sid = code("S", i)
        joint = len(lesson.groups) > 1
        name = f"ปฏิบัติการรวม {TOPICS[i % len(TOPICS)]}" if joint else TOPICS[i % len(TOPICS)]
        if number != 5:
            name += f" ({sid})"
        elif i % 3 == 0:
            name = f" {name} "
        periods = lesson.length + (i == adjusted)
        theory, practice = (0, periods) if joint or rooms[lesson.room][0] != "ห้องทฤษฎี" else (periods, 0)
        pin = f"วัน{DAYS[lesson.day]} คาบ {lesson.start + 1}" if lesson.pin else ""
        subjects.append((
            sid, name, numeric(theory, i), numeric(practice, i), numeric(periods, i),
            rooms[lesson.room][0], "ใช่" if joint else "", pin, lesson.length,
        ))
        teach.extend((code("T", t), sid) for t in sorted(lesson.teachers))
        for group, teacher in zip(lesson.groups, lesson.teachers):
            gid = code("G", group)
            register.append((f" {gid} " if number == 5 and i % 4 == 0 else gid, sid))
            cid = f"{gid}|{sid}"
            expected_teachers[cid] = code("T", teacher)
            placements.append(Placement(cid, 0, lesson.day, lesson.start, lesson.length, code("R", lesson.room)))
    write_csv(data / "subject.csv", (
        "subject_id", "subject_name", "theory", "practice", "credit", "ห้องเรียน", "เรียนรวม", "เวลาเรียน", "คาบต่อเนื่อง",
    ), subjects)
    write_csv(data / "teach.csv", ("teacher_id", "subject_id"), teach)
    write_csv(data / "register.csv", ("group_id", "subject_id"), register)

    prob = load(folder)
    parsed = apply_rules(prob, rules)
    for cid, tid in expected_teachers.items():
        course = prob.courses[cid]
        if tid not in course.candidates:
            raise ValueError(f"Ineligible planted teacher {tid} for {cid}")
        course.teacher_id = tid
    if uniqueness:
        cfg = prob.config
        open_slots = {(d, p) for d in range(cfg.days) for p in range(cfg.periods)
                      if not cfg.is_break(p) and (d, p) not in cfg.blocked}
        if open_slots != WEEK or cfg.group_max_per_day != 8 or any(
            teacher.max_per_day != 8 or teacher.max_per_week is not None
            for teacher in prob.teachers.values()
        ):
            raise ValueError("Imported calendar disagrees with uniqueness model")
        for placement, lesson in zip(placements, lessons):
            course = prob.courses[placement.course_id]
            teacher = prob.teachers[course.teacher_id]
            pin = (lesson.day, lesson.start) if lesson.pin else None
            if (course.pin != pin or course.candidates != [teacher.id]
                    or teacher.unavailable != WEEK - teacher_slots[lesson.teachers[0]]
                    or [r.id for r in prob.compatible_rooms(course)] != [placement.room_id]):
                raise ValueError(f"Imported uniqueness model disagrees for {course.id}")
    result = check_solution(prob, placements)
    if not result["ok"]:
        raise ValueError(json.dumps(result, ensure_ascii=False))
    (folder / "witness.csv").write_bytes(official.to_output_csv(prob, placements))
    dump_json(folder / "witness.json", {"teachers": expected_teachers,
                                      "placements": [asdict(p) for p in placements]})
    summary = {
        "groups": len(sizes), "rooms": len(rooms), "teachers": teacher_count,
        "subjects": len(lessons), "registrations": len(prob.courses),
        "periods": sum(c.periods for c in prob.courses.values()),
        "long_blocks": sum(item.length >= 3 for item in lessons),
        "joint_subjects": sum(len(item.groups) > 1 for item in lessons),
        "thai_rules": parsed, "witness_ok": result["ok"], "witness_conflicts": result["conflicts"],
    }
    if number == 1:
        summary["lab_periods"] = sum(item.length for item in lessons if item.room < 2)
        summary["lab_available"] = sum(40 - len(prob.rooms[code("R", r)].unavailable) for r in (0, 1))
    if number == 2:
        summary["teacher_load_vs_available"] = {
            code("T", t): [len(busy[t]), 40 - len(prob.teachers[code("T", t)].unavailable)]
            for t in range(teacher_count)
        }
    if uniqueness:
        summary["uniqueness"] = uniqueness
    dump_json(folder / "validation.json", summary)
    write_prompt(number, folder, rules, summary)
    print(f"problem_{number}: {summary['periods']} periods, {len(parsed)} Thai rules, witness OK", flush=True)
    return folder, rules


def load(folder):
    files = [(path.name, path.read_bytes()) for path in sorted((folder / "data").glob("*.csv"))]
    prob, issues = auto_load(files)
    important = [i.message for i in issues if i.level in {"fix", "warn", "error"}]
    if len(files) != 8 or important or prob.source_format != "official" or prob.skipped:
        raise ValueError(f"Invalid upload for {folder.name}: {important}, skipped={prob.skipped}")
    return prob


def apply_rules(prob, rules):
    records, receipts = [], []
    for text, expected in rules:
        actions, followup = rules_th.parse(prob, text)
        if followup or len(actions) != 1:
            raise ValueError(f"Thai parse failed: {text} → {actions}, {followup}")
        action, error = conditions.validate(prob, actions[0])
        if not action:
            raise ValueError(f"Invalid rule: {text} → {error}")
        actual = {k: action.get(k) for k in expected}
        if "slots" in actual:
            actual["slots"], bad = parse_slots(actual["slots"], prob.config)
            if bad:
                raise ValueError(f"Bad slots: {bad}")
        if "day" in actual:
            actual["day"] = conditions.day_index(actual["day"])
        if actual != expected:
            raise ValueError(f"Different effect: {text} → {actual}, expected {expected}")
        applied, errors = conditions.apply_conditions(prob, [actions[0]], records)
        if len(applied) != 1 or errors:
            raise ValueError(f"Could not apply rule: {text} → {errors}")
        receipts.append({"text": text, "action": action})
    return receipts


def check_solution(prob, placements):
    result = verify(prob, placements)
    expected = {(u.course_id, u.index): u.length for u in prob.units()}
    actual = {(p.course_id, p.index): p.length for p in placements}
    same_shape = len(actual) == len(placements) and expected == actual
    joint = defaultdict(set)
    for p in placements:
        course = prob.courses[p.course_id]
        if course.joint:
            joint[course.joint, p.index].add((p.day, p.start, p.length, p.room_id))
    joint_same_room = all(len(places) == 1 for places in joint.values())
    result["ok"] &= same_shape and joint_same_room
    result["correct_block_lengths"] = same_shape
    result["joint_same_room"] = joint_same_room
    return result


def write_prompt(number, folder, rules, summary):
    introductions = {
        1: "แล็บเครือข่ายมี 2 ห้อง ความจุ 34 และ 28 ที่นั่งตามลำดับ ทั้งสองห้องใช้เฉพาะวิชาเครือข่ายตามประเภทห้องในไฟล์",
        2: "ให้ใช้รหัสครูใน teach.csv และช่วงเวลาในคอลัมน์ “เวลาไม่ว่าง” ของ teacher.csv เป็นข้อบังคับ เช่น จ.1-4 คือวันจันทร์คาบ 1 ถึง 4 และเครื่องหมายอัฒภาคคั่นหลายช่วง คอลัมน์ max_per_day จำกัดคาบสอนรายวันเฉพาะแถวที่ระบุตัวเลข",
        3: "วิชาที่ระบุ “เรียนรวม” ให้ทุกกลุ่มที่ลงทะเบียนเริ่มพร้อมกัน เรียนในห้องเดียวกัน และใช้ครูคนละคนจากรายชื่อที่สอนวิชานั้นได้ ห้องต้องจุนักเรียนรวมทุกกลุ่ม นับการใช้ห้องเป็นหนึ่งบล็อกและนับคาบเรียนให้ทุกกลุ่ม",
        4: "จัดตารางฉบับใช้งานโดยใช้ประกาศทุกบรรทัดพร้อมกัน เงื่อนไขปรับจำนวนคาบของวิชามีผลแทนผลรวม theory + practice ในไฟล์ของวิชานั้น ส่วนความยาวบล็อกยังอิงคอลัมน์คาบต่อเนื่อง คาบที่เริ่มเวลา 17:00 ถือว่าใช้งานไม่ได้",
        5: "เชื่อมข้อมูลด้วยรหัสครู รหัสกลุ่ม รหัสวิชา และรหัสห้อง ชื่อที่เหมือนกันอาจเป็นคนละรายการ ให้ตัดช่องว่างหัวท้ายของเซลล์และอ่านค่าจำนวนเต็มที่เขียนแบบ 24.0 เป็น 24 โดยคงรหัสเดิมไว้ เวลาที่ระบุใน subject.csv คือเวลาเริ่มบล็อก คอลัมน์ “เวลาไม่ว่าง” ระบุวันและเลขคาบ เช่น จ.1 คือวันจันทร์คาบ 1 โดยคั่นหลายช่วงด้วยเครื่องหมายอัฒภาค",
    }
    text = [
        f"# Lucky Challenge {number} · {TITLES[number - 1]}",
        "",
        f"จัดตารางเรียนวันจันทร์ถึงวันศุกร์ให้ครบ {summary['periods']} คาบกลุ่ม จากไฟล์ CSV ทั้ง 8 ไฟล์ คาบละ 60 นาที พักเที่ยงคาบ 5 (12:00–13:00) กลุ่มละไม่เกิน 8 คาบต่อวัน",
        "",
        "ครูและกลุ่มเรียนห้ามมีสองคาบพร้อมกัน ห้องใช้ได้ครั้งละหนึ่งบล็อก โดยวิชาเรียนรวมถือเป็นบล็อกเดียว ให้ใช้ห้องประเภทตรงกับวิชาและจุผู้เรียนครบ จำนวนคาบของวิชาเท่ากับ theory + practice และให้วางตามความยาวที่กำหนดในคอลัมน์ “คาบต่อเนื่อง” ในห้องเดียวโดยไม่ข้ามพัก",
        "",
        introductions[number],
    ]
    if rules:
        text += ["", "## ประกาศเพิ่มเติม", ""]
        text.extend(f"- {line}" for line, _ in rules)
    text += ["", "ส่งตารางหนึ่งแถวต่อกลุ่มต่อคาบ ระบุรหัสกลุ่ม รหัสช่วงเวลา วัน คาบ รหัสวิชา รหัสครู และรหัสห้อง", ""]
    (folder / "โจทย์.md").write_text("\n".join(text), encoding="utf-8")


def benchmark(folder, rules, pilot):
    budgets = (12,) if pilot else (30, 60)
    seeds = SEEDS[:1] if pilot else SEEDS
    rows = []
    for limit in budgets:
        for seed in seeds:
            prob = load(folder)
            apply_rules(prob, rules)
            started = perf_counter()
            result = run_agent(prob, method="cpsat", seed=seed, time_limit=limit, quick=True)
            verified = check_solution(prob, result.placements)
            notes = next(row["notes"] for row in result.comparison if row["method"] == "cpsat")
            stages = [note for note in notes if note.startswith(("A=", "B="))]
            greedy = next(row for row in result.comparison if row["method"] == "greedy")
            row = {
                "budget_seconds": limit, "seed": seed, "seconds": round(perf_counter() - started, 3),
                "placed": result.metrics["placed_periods"], "demand": result.metrics["demand_periods"],
                "conflicts": verified["conflicts"], "verified": verified["ok"], "stages": stages,
                "greedy_placed": greedy["placed"],
                "block_lengths_ok": verified["correct_block_lengths"], "joint_same_room": verified["joint_same_room"],
            }
            rows.append(row)
            print(folder.name, json.dumps(row), flush=True)
            dump_json(folder / ("pilot.json" if pilot else "benchmark.json"), rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--problem", type=int, choices=range(1, 6), action="append")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--pilot", action="store_true")
    modes.add_argument("--benchmark", action="store_true")
    args = parser.parse_args()
    for number in args.problem or range(1, 6):
        folder, rules = generate(number)
        if args.benchmark or args.pilot:
            benchmark(folder, rules, args.pilot)


if __name__ == "__main__":
    main()
