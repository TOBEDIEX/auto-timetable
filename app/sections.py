"""The "sections" competition workbook: one .xlsx whose sheets are timeslots, teachers, teacher_unavailability, rooms, subjects,
groups, sections, students, extra_enrollments. Each section is already decided (subject, teacher, groups, room type, block
pattern), so the job is only to find a day, a start period and a room for every block.

`load` reads it into a Problem. Nothing is guessed: a value that cannot be trusted is reported, and a section that cannot be
used is left out and listed (the timetable is then visibly incomplete). `rows_csv` writes the required result file and `check`
judges that file against the workbook alone (H1-H12 and the S wishes), sharing no logic with the solver.
"""
from __future__ import annotations

import csv
import io
import re
from collections import Counter, defaultdict

from . import severity
from .loader import Issue
from .model import Config, Course, Group, Problem, Room, Student, Teacher

FORMAT = "sections"
NEEDED = ("timeslots", "teachers", "rooms", "sections", "groups")
KNOWN = NEEDED + ("teacher_unavailability", "subjects", "students", "extra_enrollments")
HEADER = ["section_id", "meeting_no", "day", "start_period", "length", "room_id"]
_DAYS = {"monday": "จันทร์", "tuesday": "อังคาร", "wednesday": "พุธ", "thursday": "พฤหัสบดี", "friday": "ศุกร์", "saturday": "เสาร์", "sunday": "อาทิตย์"}


def _text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _num(v):
    s = _text(v)
    return int(s) if re.fullmatch(r"-?\d+", s) else None


def _split(v) -> list:
    return [x.strip() for x in re.split(r"[;,]", _text(v)) if x.strip()]


def tables(files) -> tuple[str, dict] | None:
    """(file name, {sheet: [(row number, {column: text})]}) of the first workbook in this shape, or None."""
    import openpyxl
    for name, data in files:
        if not name.lower().endswith((".xlsx", ".xlsm")):
            continue
        try:
            wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            names = {ws.title.strip().lower(): ws for ws in wb.worksheets}
            if not all(n in names for n in NEEDED):
                continue
            out = {}
            for key in KNOWN:
                ws = names.get(key)
                grid = [[_text(c) for c in r] for r in ws.iter_rows(values_only=True)] if ws is not None else []
                head = [h.lower() for h in grid[0]] if grid else []
                out[key] = [(i + 2, dict(zip(head, r))) for i, r in enumerate(grid[1:]) if any(r)]
            if out["sections"] and "block_pattern" in out["sections"][0][1]:
                return name, out
        except Exception:
            continue
    return None


def detect(files) -> bool:
    return tables(files) is not None


def load(files) -> tuple[Problem, list]:
    fname, t = tables(files)
    issues: list = []
    findings: list = []

    def note(sheet, row, message, fix, code="sections_value", level="warn", kind="sections"):
        issues.append(Issue(level, f"{fname}:{sheet}", row, message, fix, kind))
        findings.append(severity.mark({"level": "error" if severity.weight_of(code, level=level) >= severity.SERIOUS_AT else "warn", "stage": 1,
                                       "file": f"{sheet} แถว {row}", "message": message, "fix": fix}, code))

    def rows_by(sheet, key):
        out: dict = {}
        for row, r in t[sheet]:
            k = r.get(key, "")
            if not k:
                note(sheet, row, f"ไม่มี {key} จึงข้ามแถว", f"เติม {key}")
            elif k in out:
                note(sheet, row, f"{key} {k} ซ้ำ ใช้แถวแรก (แถว {out[k][0]})", "ลบหรือเปลี่ยนรหัสแถวที่ซ้ำ", "dup_rows")
            else:
                out[k] = (row, r)
        return out

    # ---- time grid: periods 1..N of the file, with lunch put in as a break period so that no block can cross it
    slots, order = {}, {}
    times: dict = {}
    for row, r in t["timeslots"]:
        d, p = r.get("day", ""), _num(r.get("period"))
        if not d or p is None:
            note("timeslots", row, "วันหรือคาบอ่านไม่ได้", "แก้ให้เป็นชื่อวันและเลขคาบ")
            continue
        order.setdefault(d, _num(r.get("day_order")) or len(order) + 1)
        times[p] = r.get("time", "")
        slots[(d, p)] = _num(r.get("is_available")) != 0
    days = sorted(order, key=order.get)
    nums = sorted(times)
    if not days or nums != list(range(1, len(nums) + 1)):
        note("timeslots", 0, "เลขคาบต้องเรียง 1, 2, 3 ... ต่อกัน", "แก้ชีต timeslots", "core_missing", "error")
        nums = list(range(1, (max(times) if times else 0) + 1))
    spans = {p: times.get(p, "").split("-") for p in nums}
    lunch = [p for p in nums[:-1] if len(spans[p]) == 2 and len(spans[p + 1]) == 2 and spans[p][1].strip() != spans[p + 1][0].strip()]
    starts, breaks, index = [], [], {}
    for p in nums:
        index[p] = len(starts)
        starts.append(spans[p][0].strip() or f"{7 + p:02d}:00")
        if p in lunch:
            breaks.append(len(starts) + 1)
            starts.append(spans[p][1].strip())
    cfg = Config(days=len(days), periods=len(starts), break_after=breaks, period_times=starts, day_labels=days)
    cfg.blocked = {(di, index[p]) for di, d in enumerate(days) for p in nums if not slots.get((d, p), False)}
    prob = Problem(config=cfg, source_format=FORMAT)

    for tid, (row, r) in rows_by("teachers", "teacher_id").items():
        day_cap, week_cap = _num(r.get("max_periods_per_day")), _num(r.get("max_periods_per_week"))
        if day_cap is None or day_cap <= 0:
            note("teachers", row, f"ครู {tid}: เพดานคาบต่อวันอ่านไม่ได้ ไม่จำกัด", "ใส่ตัวเลข")
            day_cap = len(nums)
        if week_cap is not None and week_cap <= 0:
            note("teachers", row, f"ครู {tid}: เพดานคาบต่อสัปดาห์ไม่ถูกต้อง ไม่จำกัด", "ใส่ตัวเลข")
            week_cap = None
        prob.teachers[tid] = Teacher(tid, r.get("teacher_name") or tid, day_cap, set(), row, week_cap, r.get("department", ""))

    seen = set()
    for row, r in t["teacher_unavailability"]:
        tid, d, p = r.get("teacher_id", ""), r.get("day", ""), _num(r.get("period"))
        if d.lower() in _DAYS:
            note("teacher_unavailability", row, f"วันเขียนเป็น {d} อ่านเป็น {_DAYS[d.lower()]}", "ตรวจว่าเป็นวันที่ตั้งใจหรือไม่")
            d = _DAYS[d.lower()]
        if tid not in prob.teachers or d not in days or p not in index:
            note("teacher_unavailability", row, f"ครู/วัน/คาบ ไม่มีในข้อมูล ({tid} {d} {p}) ข้ามแถว", "แก้แถวนี้", "link_unknown_ref")
            continue
        if (tid, d, p) in seen:
            note("teacher_unavailability", row, f"แถวซ้ำ {tid} {d} คาบ {p}", "ลบแถวซ้ำ", "dup_rows")
        seen.add((tid, d, p))
        prob.teachers[tid].unavailable.add((days.index(d), index[p]))

    for rid, (row, r) in rows_by("rooms", "room_id").items():
        cap = _num(r.get("capacity"))
        if cap is None or cap <= 0:
            note("rooms", row, f"ห้อง {rid} ไม่มีความจุที่ใช้ได้ จึงยังไม่จัดวิชาลงห้องนี้", "ใส่ความจุห้อง", "room_no_capacity")
            cap = 0
        prob.rooms[rid] = Room(rid, r.get("room_name") or rid, cap, r.get("room_type") or "ทั่วไป", row)

    students = rows_by("students", "student_id")
    in_group = Counter(r.get("group_id", "") for _row, r in students.values())
    for gid, (row, r) in rows_by("groups", "group_id").items():
        size = _num(r.get("size"))
        if size is None or size <= 0:
            note("groups", row, f"กลุ่ม {gid} จำนวนนักศึกษา “{r.get('size', '')}” ไม่ถูกต้อง ใช้จำนวนจากรายชื่อ {in_group[gid]} คน", "แก้จำนวนในชีต groups")
            size = in_group[gid]
        prob.groups[gid] = Group(gid, r.get("group_name") or gid, size, row)
    for sid, (row, r) in students.items():
        if r.get("group_id") not in prob.groups:
            note("students", row, f"นักศึกษา {sid} อยู่กลุ่มที่ไม่มี ({r.get('group_id')})", "แก้รหัสกลุ่ม", "link_unknown_ref")
            continue
        prob.students[sid] = Student(sid, r.get("student_name") or sid, r["group_id"], row)

    sections = rows_by("sections", "section_id")
    extras: dict = defaultdict(set)
    extra_count: Counter = Counter()
    for row, r in t["extra_enrollments"]:
        st, sec = r.get("student_id", ""), r.get("section_id", "")
        if st not in prob.students or sec not in sections:
            note("extra_enrollments", row, f"นักศึกษา {st} หรือตอนเรียน {sec} ไม่มีในข้อมูล", "แก้แถวนี้", "link_unknown_ref")
            continue
        if sec not in extras[st]:
            extra_count[sec] += 1
        extras[st].add(sec)

    subjects = rows_by("subjects", "subject_id") if t["subjects"] else {}
    of_section: dict = {}
    for sid, (row, r) in sections.items():
        why = []
        gids = _split(r.get("group_ids"))
        if not gids or any(g not in prob.groups for g in gids):
            why.append(f"กลุ่ม “{r.get('group_ids', '')}” ไม่มีในชีต groups")
        tid = r.get("teacher_id", "")
        if tid not in prob.teachers:
            why.append(f"ครู {tid or '(ว่าง)'} ไม่มีในชีต teachers")
        periods = _num(r.get("periods_per_week"))
        pieces = [_num(x) for x in r.get("block_pattern", "").split("+")]
        if periods is None or periods <= 0 or any(x is None or x <= 0 for x in pieces):
            why.append("จำนวนคาบหรือ block_pattern อ่านไม่ได้")
        elif sum(pieces) != periods:
            why.append(f"block_pattern {r.get('block_pattern')} รวมได้ {sum(pieces)} คาบ แต่ periods_per_week เป็น {periods}")
        total = _num(r.get("total_students"))
        rtype = r.get("required_room_type", "")
        if not why:
            expect = sum(prob.groups[g].size for g in gids) + extra_count[sid]
            if total is None or total <= 0:
                note("sections", row, f"{sid}: total_students อ่านไม่ได้ ใช้ {expect} คนจากข้อมูลกลุ่ม", "ใส่จำนวน")
                total = expect
            elif total != expect:
                note("sections", row, f"{sid}: total_students = {total} แต่กลุ่ม {', '.join(gids)} รวมผู้ลงทะเบียนข้ามกลุ่มได้ {expect} คน (ระบบยึดค่าในไฟล์)", "ตรวจจำนวนนักศึกษา")
            if not any(x.type == rtype and x.capacity >= total for x in prob.rooms.values()):
                why.append(f"ไม่มีห้องประเภท {rtype} ที่จุ {total} คน")
        if why:
            message = f"ตอนเรียน {sid} จัดไม่ได้: " + "; ".join(why)
            prob.skipped.append(message)
            note("sections", row, message, "แก้แถวนี้แล้วอัปโหลดใหม่", "section_skipped")
            continue
        sub = subjects.get(r.get("subject_id", ""), (0, {}))[1]
        joint = f"JS:{sid}" if len(gids) > 1 else ""
        for g in gids:
            cid = f"{sid}@{g}" if joint else sid
            prob.courses[cid] = Course(cid, r.get("subject_name") or sub.get("subject_name") or r.get("subject_id", ""), g, tid, periods,
                                       rtype, max(pieces), row, code=r.get("subject_id", ""), joint=joint,
                                       theory=_num(sub.get("theory")), practice=_num(sub.get("practice")), credit=_num(sub.get("credits")),
                                       section=sid, pieces=list(pieces), head=total)
        of_section[sid] = [f"{sid}@{g}" if joint else sid for g in gids]

    for st, secs in sorted(extras.items()):   # H4: the home group's sections and the extra ones must never overlap
        home = prob.students[st].group_id
        mine = {s for s, cids in of_section.items() if any(prob.courses[c].group_id == home for c in cids)} | (secs & set(of_section))
        prob.clashes.append([st, sorted(of_section[s][0] for s in mine)])

    for level_note in (f"อ่านชุดตอนเรียน {len(of_section)} ตอน จาก {len(sections)} ตอน · นักศึกษาลงข้ามกลุ่ม {len(extras)} คน",):
        issues.append(Issue("info", fname, 0, level_note, "", "sections_read"))
    prob.meta = {**prob.meta}
    prob.extra_findings = findings
    return prob, issues


def file_report(files, prob) -> list:
    fname, t = tables(files)
    idx = next(i for i, (n, _d) in enumerate(files) if n == fname)
    out = []
    for key in KNOWN:
        notes = [f.get("message") for f in getattr(prob, "extra_findings", []) if f["file"].split(" แถว ")[0] == key]
        out.append({"file": f"{fname} › {key}", "kind": key, "rows": len(t[key]), "status": "warn" if notes else "ok", "notes": notes[:20], "size": 0,
                    "preview": None, "note_rows": [None] * len(notes[:20]), "idx": idx, "sheet": key})
    return out


# ---------------------------------------------------------------- result file
def rows_csv(prob: Problem, placements: list) -> bytes:
    """section_id, meeting_no, day, start_period, length, room_id - one row per block (a joint section is one row)."""
    cfg = prob.config
    rows = {}
    for p in placements:
        c = prob.courses[p.course_id]
        rows[(c.section, p.index + 1)] = [c.section, p.index + 1, cfg.day_labels[p.day], cfg.rank(p.start) + 1, p.length, p.room_id]
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(HEADER)
    w.writerows(rows[k] for k in sorted(rows))
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


# ---------------------------------------------------------------- judging the result file against the workbook alone
RULES = {
    1: "H1 ครู 1 คนสอนได้ไม่เกิน 1 ตอนเรียนในคาบเดียวกัน", 2: "H2 ห้อง 1 ห้องใช้ได้ไม่เกิน 1 ตอนเรียนในคาบเดียวกัน",
    3: "H3 กลุ่มเรียนเรียนได้ไม่เกิน 1 ตอนเรียนในคาบเดียวกัน", 4: "H4 นักศึกษาที่ลงข้ามกลุ่มไม่มีคาบชนกัน",
    5: "H5 ประเภทห้องตรงกับที่ตอนเรียนต้องการ", 6: "H6 ความจุห้องพอกับจำนวนนักศึกษา", 7: "H7 ไม่จัดในคาบที่ครูไม่สะดวก",
    8: "H8 ไม่จัดในคาบที่ is_available = 0", 9: "H9 แต่ละช่วงเป็นคาบติดกันวันเดียวกัน ไม่คร่อมพักกลางวัน",
    10: "H10 ตอนเรียนที่มีหลายช่วงอยู่คนละวัน", 11: "H11 ครูสอนไม่เกินเพดานต่อวันและต่อสัปดาห์", 12: "H12 จัดครบทุกตอนเรียนและครบจำนวนคาบ",
    13: "S1 (ควร) กลุ่มเรียนมีคาบว่างคั่นกลางวันน้อยที่สุด", 14: "S2 (ควร) ภาระครูสม่ำเสมอแต่ละวัน", 15: "S3 (ควร) กลุ่มเรียนไม่เกิน 7 คาบต่อวัน",
}


def check(files: list, out: bytes) -> list:
    _fname, t = tables(files)
    rows = list(csv.DictReader(io.StringIO(out.decode("utf-8-sig"))))
    first = lambda sheet, key: {r[key]: r for _n, r in reversed(t[sheet]) if r.get(key)}
    sec, room, tea = first("sections", "section_id"), first("rooms", "room_id"), first("teachers", "teacher_id")
    english = lambda d: _DAYS.get(d.lower(), d)
    open_slot = {(r["day"], _num(r["period"])) for _n, r in t["timeslots"] if _num(r.get("is_available")) != 0}
    off = {(r.get("teacher_id"), english(r.get("day", "")), _num(r.get("period"))) for _n, r in t["teacher_unavailability"]}
    span = {_num(r["period"]): r.get("time", "").split("-") for _n, r in t["timeslots"]}
    bad: dict = defaultdict(list)
    cells, meet = [], defaultdict(list)
    for o in rows:
        s, r = sec.get(o["section_id"]), room.get(o["room_id"])
        if s is None or r is None:
            bad[12].append(f"{o['section_id']}/{o['room_id']} ไม่มีในข้อมูล")
            continue
        sid, d, a, n = o["section_id"], o["day"], int(o["start_period"]), int(o["length"])
        meet[sid].append((d, n))
        if r.get("room_type") != s.get("required_room_type"):
            bad[5].append(f"{sid} ใช้ {o['room_id']}")
        if (_num(r.get("capacity")) or 0) < (_num(s.get("total_students")) or 0):
            bad[6].append(f"{sid} ({s.get('total_students')} คน) ใช้ {o['room_id']} จุ {r.get('capacity') or 'ไม่ระบุ'}")
        for p in range(a, a + n):
            if p > a and (len(span.get(p - 1, [])) != 2 or len(span.get(p, [])) != 2 or span[p - 1][1].strip() != span[p][0].strip()):
                bad[9].append(f"{sid} {d} คาบ {p - 1}-{p}")
            if (d, p) not in open_slot:
                bad[8].append(f"{sid} {d} คาบ {p}")
            if (s.get("teacher_id"), d, p) in off:
                bad[7].append(f"{sid} {s.get('teacher_id')} {d} คาบ {p}")
            cells.append((sid, s.get("teacher_id"), o["room_id"], d, p))

    def clash(n, key):
        for k, c in Counter(key(x) for x in cells).items():
            if c > 1:
                bad[n].append(" ".join(str(v) for v in k))

    clash(1, lambda c: (c[1], c[3], c[4]))
    clash(2, lambda c: (c[2], c[3], c[4]))
    by_group = [(g, c[3], c[4]) for c in cells for g in _split(sec[c[0]].get("group_ids"))]
    for k, c in Counter(by_group).items():
        if c > 1:
            bad[3].append(f"{k[0]} {k[1]} คาบ {k[2]}")
    extra = defaultdict(set)
    for _n, r in t["extra_enrollments"]:
        extra[r.get("student_id")].add(r.get("section_id"))
    for _n, st in t["students"]:
        sid = st.get("student_id")
        if sid not in extra:
            continue
        mine = {k for k, s in sec.items() if st.get("group_id") in _split(s.get("group_ids"))} | extra[sid]
        for k, c in Counter((c[3], c[4]) for c in cells if c[0] in mine).items():
            if c > 1:
                bad[4].append(f"{sid} {k[0]} คาบ {k[1]}")
    for sid, s in sec.items():
        want = sorted(x for x in (_num(v) for v in s.get("block_pattern", "").split("+")) if x)
        got = meet.get(sid, [])
        if sorted(n for _d, n in got) != want or sum(want) != (_num(s.get("periods_per_week")) or 0):
            bad[12].append(f"{sid} ต้อง {s.get('block_pattern')} ({s.get('periods_per_week')} คาบ) ได้ {'+'.join(str(n) for _d, n in got) or 'ยังไม่ได้จัด'}")
        if len({d for d, _n2 in got}) != len(got):
            bad[10].append(sid)
    days = list(dict.fromkeys(r["day"] for _n, r in t["timeslots"]))
    spread = []
    for tid, v in tea.items():
        mine = [c for c in cells if c[1] == tid]
        per = Counter(c[3] for c in mine)
        if _num(v.get("max_periods_per_week")) and len(mine) > _num(v["max_periods_per_week"]):
            bad[11].append(f"{tid} {len(mine)} คาบ/สัปดาห์")
        bad[11] += [f"{tid} {d} {n} คาบ" for d, n in per.items() if _num(v.get("max_periods_per_day")) and n > _num(v["max_periods_per_day"])]
        if mine:
            spread.append(max(per[d] for d in days) - min(per[d] for d in days))
    week = defaultdict(set)
    for g, d, p in by_group:
        week[(g, d)].add(p)
    gaps = sum(max(v) - min(v) + 1 - len(v) for v in week.values())
    over = [f"{g} {d} {len(v)} คาบ" for (g, d), v in week.items() if len(v) > 7]

    items = []
    for n, text in RULES.items():
        if n <= 12:
            hit = bad.get(n, [])
            status, detail = ("violate", "; ".join(hit[:4]) + (f" และอีก {len(hit) - 4}" if len(hit) > 4 else "")) if hit else ("ok", "ไม่พบการละเมิด")
        elif n == 13:
            status, detail = ("ok" if not gaps else "violate"), f"คาบว่างคั่นรวมทุกกลุ่มทุกวัน {gaps} คาบ (พักกลางวันไม่นับ)"
        elif n == 14:
            avg = sum(spread) / len(spread) if spread else 0
            status, detail = "ok", f"ครูแต่ละคน วันมากสุดต่างจากวันน้อยสุดเฉลี่ย {avg:.1f} คาบ"
        else:
            status, detail = ("ok" if not over else "violate"), ("; ".join(over[:4]) if over else "ทุกกลุ่มไม่เกิน 7 คาบต่อวัน")
        items.append({"n": n, "text": text, "status": status, "detail": detail, "reading": "", "soft": n > 12, "unavoidable": False, "src": "sections"})
    return items
