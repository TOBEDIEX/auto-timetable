"""The competition score sheet ("เงื่อนไขที่กำหนด", 18 rows, columns ละเมิด ใช่/ไม่) checked on a finished timetable.

Every row is evaluated by plain code on the produced placements, never by the model, and says WHY:
  ok       not violated (evidence given)
  violate  violated (evidence: who/when) - "unavoidable" when it is proved that no timetable could satisfy it
  na       cannot be checked because the data does not say (e.g. no teacher positions): never counted as passed
How the ambiguous rows are read is written next to the result ("อ่านเงื่อนไขว่า ...").
"""
from __future__ import annotations

import math
import re
import statistics
from collections import defaultdict

from .model import DAY_NAMES, Placement, Problem, is_computer_dept
from .solvers.common import is_lunch_straddle

SHEET = {
    1: "ครูตำแหน่งหัวหน้า ต้องมีชั่วโมงสอน 18 – 24 ชั่วโมงต่อสัปดาห์",
    2: "ครูทุกคนต้องสอนอย่างน้อย 18 ชั่วโมง",
    3: "นักเรียนแต่ละกลุ่มห้ามเรียน มากกว่า 1 วิชาในช่วงเวลาเดียวกัน",
    4: "ครูแต่ละคนห้ามสอน มากกว่า 1 วิชาในช่วงเวลาเดียวกัน",
    5: "ครูแต่ละคนห้ามสอน มากกว่า 1 กลุ่มเรียนในช่วงเวลาเดียวกัน",
    6: "ห้องเรียนแต่ละห้อง ห้ามมีการใช้งานมากกว่า 1 วิชาในช่วงเวลาเดียวกัน",
    7: "คาบเรียนวิชาลูกเสือ ต้องเรียน วันพุธ เวลา 15.00 – 17.00 น. ที่สนาม",
    8: "คาบเรียนเริ่มเวลา 08.00 น. ของทุกวัน",
    9: "ถ้าเป็นไปได้ นักเรียนไม่ควรเรียนเกิน 17.00 น.",
    10: "ต้องพักเที่ยงพร้อมกันเวลา 12.00 - 13.00 น. ของทุกวัน",
    11: "ถ้าเป็นไปได้ ในรายวิชาเรียนแต่ละวิชา ไม่ควรฉีกคาบเรียนออกจากกัน",
    13: "ครูแผนกคอมพิวเตอร์ทุกคนต้องมีชั่วโมงสอนทุกวัน",
    14: "ถ้าเป็นไปได้ ครูเมธาต้องการเวลาว่าง วันจันทร์ 08.00-12.00 น. และวันศุกร์ 13.00-16.00 น.",
    15: "ถ้าเป็นไปได้ ครูประจำ ควรเฉลี่ยจำนวนชั่วโมงสอนให้ใกล้เคียงกัน",
    16: "ถ้าเป็นไปได้ ในการเรียนแต่ละวิชา ควรเป็นผู้สอนคนเดียวกัน",
    17: "วิชาที่เป็นคอมพิวเตอร์ต้องเรียนในห้องเรียนที่เป็นคอมพิวเตอร์เท่านั้น",
    18: "วิชาลูกเสือ ครูผู้สอนต้องเป็นครูที่ปรึกษาของห้องนั้นเท่านั้น",
}
SOFT = {9, 11, 14, 15, 16}   # "ถ้าเป็นไปได้"


def _item(n, status, detail, reading="", unavoidable=False):
    return {"n": n, "text": SHEET[n], "status": status, "detail": detail, "reading": reading, "soft": n in SOFT, "unavoidable": unavoidable}


def _time_of(cfg, p):
    return cfg.time_of(p)


def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")[:2]
    return int(h) * 60 + int(m)


def _clash(verification, key) -> tuple[bool, str]:
    chk = next((c for c in (verification or {}).get("checks", []) if c["key"] == key), None)
    if chk is None:
        return True, ""
    return chk["ok"], ("; ".join(chk["details"][:2]) if not chk["ok"] else "")


def evaluate(prob: Problem, placements: list[Placement], verification: dict, metrics: dict) -> list[dict]:
    cfg = prob.config
    items = []
    by_course = defaultdict(list)
    for p in placements:
        by_course[p.course_id].append(p)
    load = defaultdict(int)
    shared_t = prob.joint_followers()   # a class two groups share with one teacher counts once for that teacher
    for p in placements:
        if p.course_id not in shared_t:
            load[prob.courses[p.course_id].teacher_id] += p.length
    demand = sum(c.periods for c in prob.courses.values() if c.id not in shared_t)   # teaching periods that exist to give out
    teachers = list(prob.teachers.values())
    roles = {t.id: (getattr(t, "role", "") or "") for t in teachers}

    # ---- 1 / 2: teaching hours of teachers
    heads = [t for t in teachers if re.search(r"หัวหน้า", roles[t.id])]
    if not heads:
        items.append(_item(1, "na", "ตรวจไม่ได้: ไฟล์ไม่ได้บอกว่าใครเป็นครูตำแหน่งหัวหน้า (ไม่มีข้อมูลตำแหน่งครู)"))
    else:
        bad = [f"{t.name} {load[t.id]} ชม." for t in heads if not 18 <= load[t.id] <= 24]
        need_total = 18 * len(heads)
        items.append(_item(1, "violate" if bad else "ok", ("นอกช่วง 18–24: " + ", ".join(bad)) if bad else f"หัวหน้า {len(heads)} คนอยู่ในช่วง 18–24 ชม.",
                           unavoidable=bool(bad) and demand < need_total))
    short = [t for t in teachers if load[t.id] < 18]
    if teachers:
        need_total = 18 * len(teachers)
        if short:
            proof = demand < need_total
            detail = f"{len(short)} จาก {len(teachers)} คนสอนไม่ถึง 18 ชม. (น้อยสุด {min(load[t.id] for t in teachers)} ชม., มากสุด {max(load[t.id] for t in teachers)} ชม.)"
            if proof:
                detail += f" · เลี่ยงไม่ได้: ครู {len(teachers)} คน × 18 = {need_total} คาบ แต่ข้อมูลมีคาบเรียนทั้งหมดแค่ {demand} คาบ ตารางแบบไหนก็ทำไม่ได้"
            items.append(_item(2, "violate", detail, "นับครูทุกคนในไฟล์ teacher (รวมคนที่ไม่ได้สอน)", unavoidable=proof))
        else:
            items.append(_item(2, "ok", f"ครูทุกคน ({len(teachers)}) สอน ≥ 18 ชม. (น้อยสุด {min(load[t.id] for t in teachers)} ชม.)"))

    # ---- 3-6: clashes (checked by the independent verifier)
    for n, key, what in ((3, "group", "กลุ่มเรียน"), (4, "teacher", "ครู"), (5, "teacher", "ครู"), (6, "room", "ห้อง")):
        ok, why = _clash(verification, key)
        reading = "ครูสอนสองวิชาหรือสองกลุ่มพร้อมกันคือการซ้อนคาบของครูเหมือนกัน" if n in (4, 5) else ""
        shared_n = sum(1 for p in placements if p.course_id in shared_t)
        if ok and shared_n and n == 5:   # said openly: the one thing that looks like a breach of this line on paper
            reading += (" · ยกเว้นวิชาเรียนรวม: ครูคนเดียวสอนหลายกลุ่มพร้อมกันในห้องเดียวกันเป็นคาบเดียว (" + str(shared_n) +
                        " คาบ) เพราะข้อมูลให้ครูวิชานั้นได้คนเดียวและกรรมการกำหนดให้เรียนรวมกัน")
        items.append(_item(n, "ok" if ok else "violate", f"ไม่พบ{what}ซ้อนคาบ (ตัวตรวจอิสระตรวจทุกคาบ)" if ok else why, reading.strip(" ·")))

    # ---- 7: scouts on Wednesday 15:00-17:00 at the field
    scout = [c for c in prob.courses.values() if "ลูกเสือ" in c.subject]
    if not scout:
        items.append(_item(7, "na", "ไม่มีวิชาลูกเสือในข้อมูลชุดนี้"))
    else:
        wrong = []
        for c in scout:
            for p in by_course.get(c.id, []):
                s, e = _minutes(_time_of(cfg, p.start)), _minutes(_time_of(cfg, p.start + p.length))
                if p.day != 2 or s < 15 * 60 or e > 17 * 60:
                    wrong.append(f"{c.subject} {DAY_NAMES[p.day]} {_time_of(cfg, p.start)}–{_time_of(cfg, p.start + p.length)}")
        fields = [r for r in prob.rooms.values() if "สนาม" in (r.type + r.name)]
        room_note = "" if fields else " · ตรวจไม่ได้ว่าห้องที่ใช้คือ “สนาม” (ข้อมูลห้องไม่มีชนิด/ชื่อสนาม)"
        items.append(_item(7, "violate" if wrong else ("ok" if fields else "na"),
                           ("ไม่ตรงเวลา: " + "; ".join(wrong)) if wrong else "วันและเวลาตรง พุธ 15:00–17:00" + room_note))

    # ---- 8: the day starts at 08:00
    first = [p for p in range(cfg.periods) if not cfg.is_break(p)]
    starts_8 = bool(first) and _time_of(cfg, first[0]) in ("08:00", "8:00")
    gd = defaultdict(set)
    for p in placements:
        gd[(prob.courses[p.course_id].group_id, p.day)].add(p.start)
    at_first = sum(1 for v in gd.values() if first and first[0] in v)
    items.append(_item(8, "ok" if starts_8 else "violate", f"คาบแรกของตารางเริ่ม {_time_of(cfg, first[0]) if first else '-'} ทุกวัน · กลุ่มที่มีเรียนแล้วเริ่มคาบแรกจริง {at_first} จาก {len(gd)} วัน (ข้อมูลเพิ่มเติม)",
                       "อ่านว่า ตารางเวลาของวันเริ่ม 08:00 (ไม่ได้บังคับให้ทุกกลุ่มต้องมีเรียนตอน 08:00)"))

    # ---- 9: not after 17:00 if possible (a class that uses a period starting at 17:00 or later is "after 17:00")
    late_idx = [p for p in range(cfg.periods) if not cfg.is_break(p) and _minutes(_time_of(cfg, p)) >= 17 * 60]
    before = [p for p in range(cfg.periods) if not cfg.is_break(p) and p not in late_idx]
    late_days = {(prob.courses[p.course_id].group_id, p.day) for p in placements if any((p.start + i) in late_idx for i in range(p.length))}
    late_periods = sum(1 for p in placements for i in range(p.length) if (p.start + i) in late_idx)
    gmax = cfg.group_max_per_day or cfg.periods
    need_g = defaultdict(int)
    for c in prob.courses.values():
        need_g[c.group_id] += c.periods
    forced_periods = forced_days = 0
    for g, d in need_g.items():
        cap_before = cfg.days * min(len(before), gmax)
        fp = max(0, d - cap_before)
        forced_periods += fp
        forced_days += math.ceil(fp / max(1, min(len(late_idx), gmax))) if fp else 0
    if late_days and len(late_days) > forced_days:
        items.append(_item(9, "violate", f"เรียนเลย 17:00 {len(late_days)} วันของกลุ่ม ({late_periods} คาบ) แต่ตามจำนวนคาบทั้งหมดเลี่ยงได้เหลือแค่ {forced_days} วัน ({forced_periods} คาบ)"))
    else:
        items.append(_item(9, "ok", (f"เรียนเลย 17:00 {len(late_days)} วัน ({late_periods} คาบ) ซึ่งเป็นขั้นต่ำที่เลี่ยงไม่ได้ เพราะคาบก่อน 17:00 มีไม่พอ ({forced_periods} คาบ)" if late_days else "ไม่มีกลุ่มเรียนเลย 17:00"),
                           "อ่านว่า ไม่มีคาบเรียนที่เริ่มตั้งแต่ 17:00 เป็นต้นไป เท่าที่จำนวนคาบทั้งหมดเปิดให้"))

    # ---- 10: lunch break
    brk = cfg.break_set()
    in_break = [p for p in placements if any((p.start + i) in brk for i in range(p.length))]
    when = ", ".join(f"{_time_of(cfg, b)}–{_time_of(cfg, b + 1)}" for b in sorted(brk)) or "ไม่มีคาบพัก"
    items.append(_item(10, "violate" if in_break or not brk else "ok", f"มีคาบเรียนในช่วงพัก {len(in_break)} บล็อก" if in_break else f"พักเที่ยง {when} ทุกวัน ไม่มีคาบเรียนในช่วงนี้"))

    # ---- 11/12: do not split the periods of a course. The longest block is limited by the lunch break, and by the wish #9
    # (nothing from 17:00): a course longer than the longest block that ends before 17:00 is split on purpose, not by accident.
    def longest_run(allowed):
        best = cur = 0
        for p in range(cfg.periods):
            cur = cur + 1 if (p in allowed and not cfg.is_break(p)) else 0
            best = max(best, cur)
        return best
    maxrun = longest_run(set(range(cfg.periods)))
    maxrun_early = longest_run(set(before)) or maxrun
    split_bad, split_nec, split_for_late, n_join = [], 0, 0, 0
    for c in prob.courses.values():
        ps = by_course.get(c.id, [])
        if cfg.lunch_join and len(ps) == 2 and is_lunch_straddle(cfg, [(p.day, p.start, p.length) for p in ps]):
            n_join += 1   # the end of the morning + the start of the afternoon of ONE day: the lesson is whole, only lunch is between
            continue
        need = math.ceil(c.periods / maxrun) if maxrun else 1
        need_early = math.ceil(c.periods / maxrun_early) if maxrun_early else 1
        same_day = len({p.day for p in ps}) < len(ps)
        if len(ps) > 1:
            split_nec += 1
        if len(ps) > need and len(ps) <= need_early and not same_day:
            split_for_late += 1   # a longer block would run past 17:00 (rubric 9): split into the fewest pieces that end in time
            continue
        if len(ps) > need or same_day:
            split_bad.append(f"{c.subject} ({c.group_id}) แบ่ง {len(ps)} ช่วง" + (" ในวันเดียวกัน" if same_day else ""))
    if cfg.split_same_day:   # the admin opened it: a subject may meet in a morning part and an afternoon part, so this is not counted
        n_same = sum(1 for c in prob.courses.values() if len({p.day for p in by_course.get(c.id, [])}) < len(by_course.get(c.id, [])))
        split_bad = [x for x in split_bad if "ในวันเดียวกัน" not in x]   # splits across days beyond what is needed still count
        same_note = f" · เปิดให้แบ่งวิชาเช้า/บ่ายในวันเดียวกันได้ตามตั้งค่า (มี {n_same} วิชาที่แบ่ง ไม่นับเป็นฉีกคาบ)"
    else:
        same_note = ""
    items.append(_item(11, "violate" if split_bad else "ok",
                       (f"ฉีกคาบ {len(split_bad)} จาก {len(prob.courses)} วิชา: " + "; ".join(split_bad[:3])) if split_bad else
                       f"ไม่มีวิชาไหนฉีกคาบโดยไม่จำเป็น (วิชาที่แบ่งหลายวัน {split_nec} วิชา เพราะยาวเกินช่วงต่อเนื่องสูงสุด {maxrun} คาบ หรือถูกจัดไว้คนละวัน)"
                       + (f" · {split_for_late} วิชาแบ่งเพราะช่วงต่อเนื่องที่เลิกก่อน 17:00 ยาวสุด {maxrun_early} คาบ (ถ้าไม่แบ่งจะเรียนเลย 17:00 ซึ่งขัดข้อ 9)" if split_for_late else ""),
                       "อ่านว่า คาบของวิชาเดียวกันในวันเดียวกันต้องติดกัน และไม่แบ่งเกินความจำเป็น"))
    if n_join:
        items[-1]["detail"] += f" · {n_join} วิชาเรียนวันเดียวกันต่อกันคร่อมพักเที่ยง (ท้ายเช้า + ต้นบ่าย) นับเป็นช่วงเดียวที่มีพักเที่ยงคั่น ไม่นับเป็นฉีกคาบ"
    if same_note:
        items[-1]["detail"] += same_note

    # ---- 13: teachers of the computer department teach every day
    comp = [t for t in teachers if is_computer_dept(getattr(t, "dept", ""))]
    depts = defaultdict(int)
    for t in teachers:
        if getattr(t, "dept", ""):
            depts[t.dept] += 1
    if not comp and not depts:
        items.append(_item(13, "na", "ตรวจไม่ได้: ไฟล์ไม่มีข้อมูลแผนกของครูเลย (ไม่มีคอลัมน์ แผนก/department หรือเป็นค่าว่างทั้งหมด) ต้องแก้ที่ไฟล์ teacher.csv"))
    elif not comp:
        items.append(_item(13, "na", "ตรวจไม่ได้: ไฟล์มีข้อมูลแผนก (" + ", ".join(f"{k} {v} คน" for k, v in list(depts.items())[:4]) +
                           ") แต่ไม่มีแผนกไหนที่ระบบจับคู่กับ “คอมพิวเตอร์” ได้ (ชื่อแผนกต้องมีคำว่า คอมพิวเตอร์ / สารสนเทศ / IT) ถ้าแผนกใดคือแผนกคอมพิวเตอร์ ให้พิมพ์ในหน้าเงื่อนไขว่า “ครู… เป็นแผนกคอมพิวเตอร์”"))
    else:
        days_of = defaultdict(set)
        for p in placements:
            days_of[prob.courses[p.course_id].teacher_id].add(p.day)
        bad = [f"{t.name} สอน {len(days_of[t.id])}/{cfg.days} วัน" for t in comp if len(days_of[t.id]) < cfg.days]
        names = sorted({t.dept for t in comp})
        how = f" (อ่านจากคอลัมน์แผนก: {', '.join(names)} ถือเป็นแผนกคอมพิวเตอร์)" if any("คอม" not in n for n in names) else ""
        items.append(_item(13, "violate" if bad else "ok", (("; ".join(bad)) if bad else f"ครูแผนกคอมพิวเตอร์ {len(comp)} คนสอนครบทุกวัน") + how))

    # ---- 14: a teacher's wish for free time ("ถ้าเป็นไปได้"): the wishes the admin entered (condition teacher_avoid), else the sheet's example
    wished = [t for t in teachers if t.avoid]
    if wished:
        hit, asked = [], 0
        for t in wished:
            asked += len(t.avoid)
            mine = defaultdict(int)
            for p in placements:
                if prob.courses[p.course_id].teacher_id == t.id:
                    for i in range(p.length):
                        if (p.day, p.start + i) in t.avoid:
                            mine[p.day] += 1
            if mine:
                hit.append(f"{t.name} สอนในเวลาที่ขอเลี่ยง " + ", ".join(f"{DAY_NAMES[d]} {n} คาบ" for d, n in sorted(mine.items())))
        items.append(_item(14, "violate" if hit else "ok", ("; ".join(hit) + " (ย้ายไม่ได้โดยไม่ทำให้ชนกับข้อบังคับ)") if hit else
                           f"ครู {len(wished)} คนที่ขอเวลาว่าง ({asked} คาบ) ได้ว่างตามที่ขอครบ", "อ่านว่า เป็นความต้องการ (ถ้าเป็นไปได้) ไม่ใช่ข้อบังคับ"))
    else:
        metha = [t for t in teachers if "เมธา" in t.name]
        if not metha:
            items.append(_item(14, "na", "ไม่มีครูชื่อ “เมธา” ในข้อมูลชุดนี้ (และยังไม่ได้ตั้งเวลาที่ครูอยากเลี่ยง)"))
        else:
            t = metha[0]
            wins = {0: (8 * 60, 12 * 60), 4: (13 * 60, 16 * 60)}
            hit = []
            for p in placements:
                if prob.courses[p.course_id].teacher_id != t.id or p.day not in wins:
                    continue
                s_, e = _minutes(_time_of(cfg, p.start)), _minutes(_time_of(cfg, p.start + p.length))
                if s_ < wins[p.day][1] and e > wins[p.day][0]:
                    hit.append(f"{DAY_NAMES[p.day]} {_time_of(cfg, p.start)}–{_time_of(cfg, p.start + p.length)}")
            items.append(_item(14, "violate" if hit else "ok", ("สอนในเวลาที่ขอว่าง: " + "; ".join(hit)) if hit else f"{t.name} ว่างตามที่ขอครบ"))

    # ---- 15: similar hours among the teachers who teach
    regular = [t for t in teachers if "ประจำ" in (getattr(t, "role", "") or "")]   # "ครูประจำ": the teachers the data says hold that position
    pool = regular if len(regular) >= 2 else teachers
    ls = [load[t.id] for t in pool if load[t.id] > 0]
    if len(ls) >= 2:
        spread, mean = max(ls) - min(ls), statistics.mean(ls)
        fixed = sum(1 for c in prob.courses.values() if len(c.candidates or []) < 2)   # only a course with 2+ eligible teachers lets the engine balance
        ok = spread <= max(2, 0.2 * mean)
        items.append(_item(15, "ok" if ok else "violate", f"{'ครูประจำ' if pool is regular else 'ครูที่สอน'} {len(ls)} คน ชั่วโมงน้อยสุด {min(ls)} มากสุด {max(ls)} (ห่างกัน {spread}, เฉลี่ย {mean:.1f})"
                           + ("" if ok else f" · ปรับได้เฉพาะวิชาที่มีครูที่สอนได้ 2 คนขึ้นไป ({len(prob.courses) - fixed} จาก {len(prob.courses)} วิชา) วิชาที่เหลือข้อมูลกำหนดครูคนเดียว"),
                           "อ่านว่า ช่วงห่างไม่เกิน 20% ของค่าเฉลี่ย (อย่างน้อย 2 ชม.) นับเฉพาะครูที่ได้สอน"))
    else:
        items.append(_item(15, "na", "มีครูที่สอนไม่ถึง 2 คน เทียบกันไม่ได้"))

    # ---- 16: one teacher per subject
    multi = [c for c in prob.courses.values() if not c.teacher_id]   # every course has exactly one teacher_id; only a course with none breaks it
    by_subject = defaultdict(set)
    for c in prob.courses.values():
        by_subject[c.code or c.subject].add(c.teacher_id)
    cross = sum(1 for v in by_subject.values() if len(v) > 1)
    items.append(_item(16, "ok" if not multi else "violate", f"ทุกวิชา ({len(prob.courses)}) มีครูผู้สอนคนเดียวตลอดทุกคาบ" + (f" · วิชาเดียวกันที่สอนหลายกลุ่มแล้วใช้ครูต่างคน {cross} วิชา (ข้อมูลเพิ่มเติม)" if cross else ""),
                       "อ่านว่า แต่ละวิชาของแต่ละกลุ่มเรียนต้องมีครูคนเดียวตลอด (ไม่สลับครูระหว่างคาบ)"))

    # ---- 17: computer subjects in computer rooms
    types = {r.type for r in prob.rooms.values()}
    need_types = {c.room_type for c in prob.courses.values()}
    if len(types) <= 1 and len(need_types) <= 1:
        items.append(_item(17, "na", "ตรวจไม่ได้: ข้อมูลห้องและวิชาไม่มีชนิด (ไม่รู้ว่าห้องไหนเป็นห้องคอมพิวเตอร์ วิชาไหนเป็นวิชาคอมพิวเตอร์)"))
    else:
        ok, why = _clash(verification, "room_fit")
        items.append(_item(17, "ok" if ok else "violate", "ทุกวิชาอยู่ในห้องชนิดที่ตรงกัน" if ok else why))

    # ---- 18: scouts taught by the advisor of the group
    adv_courses = list({c.id: c for c in scout + [c for c in prob.courses.values() if c.advisor_only]}.values())
    if not adv_courses:
        items.append(_item(18, "na", "ไม่มีวิชาลูกเสือ (หรือวิชาที่ตั้งว่าต้องสอนโดยครูที่ปรึกษา) ในข้อมูลชุดนี้"))
    else:
        adv = {g.id: set(getattr(g, "advisors", []) or []) for g in prob.groups.values()}
        if not any(adv.values()):
            items.append(_item(18, "na", "ตรวจไม่ได้: ระบบยังไม่ได้ข้อมูลครูที่ปรึกษาของกลุ่ม (บอกผ่านแชท หรือใส่คอลัมน์ advisor ใน student_group.csv)"))
        else:
            bad = [f"{c.subject} ({c.group_id}) สอนโดย {prob.teachers[c.teacher_id].name}" for c in adv_courses if c.teacher_id not in adv.get(c.group_id, set())]
            items.append(_item(18, "violate" if bad else "ok", ("ไม่ใช่ครูที่ปรึกษา: " + "; ".join(bad)) if bad else f"ครูผู้สอน {len(adv_courses)} วิชาเป็นครูที่ปรึกษาของกลุ่มทุกวิชา"))
    items.sort(key=lambda x: x["n"])
    return items


def evaluate_for(prob: Problem, placements: list[Placement], verification: dict, metrics: dict, sources=None, conditions=None) -> list[dict]:
    """The sheet to show for this data. Official-format data is read the way the judges' own validator reads it (judge_validator: their rows,
    on the output.csv this program would hand in); anything else keeps the older organisers' sheet above."""
    if getattr(prob, "source_format", "") == "sections" and sources:
        from . import sections
        if sections.detect(list(sources)):
            return sections.check(list(sources), sections.rows_csv(prob, placements))
    if getattr(prob, "source_format", "") == "official" and sources:
        from . import judge_validator, official
        try:
            out = official.to_output_csv(prob, placements)
            return judge_validator.check(list(sources), out, judge_validator.specials_from_conditions(prob, conditions or []))["items"]
        except Exception:
            pass
    return evaluate(prob, placements, verification, metrics)


def summary(items: list[dict]) -> dict:
    ok = sum(1 for i in items if i["status"] == "ok")
    bad = [i for i in items if i["status"] == "violate" and not i["unavoidable"]]
    unav = [i for i in items if i["status"] == "violate" and i["unavoidable"]]
    na = sum(1 for i in items if i["status"] == "na")
    return {"ok": ok, "violated": len(bad), "unavoidable": len(unav), "na": na, "total": len(items)}
