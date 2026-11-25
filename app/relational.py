"""Importer for *relational* college workbooks: one sheet per entity, linked by codes.

Typical sheets (names and header wording may vary; sheets are recognised by their headers):
  ภาคเรียน, วันและคาบเรียน (period grid), ห้องเรียน, ครูผู้สอน, กลุ่มเรียน, นักเรียน,
  รายวิชา (catalogue), แผนการเรียน (study plan = what each group must take),
  ครูที่สอนได้ (eligible teachers per course), ลงทะเบียน, เวลาครูไม่สะดวก, เวลาห้องไม่ว่าง, เงื่อนไข.

The study plan is the real list of things to schedule. Teachers are often left blank there:
the engine must pick one from the eligibility sheet (see assign.py).
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Optional

from .loader import Issue, _DAY_LOOKUP, _cellstr, _fz, _norm, _to_int
from .model import Config, Course, Group, Problem, Room, Student, Teacher


def _hdr(grid: list[list]) -> tuple[int, list[str]]:
    """Header row = first row with at least 2 non-empty cells."""
    for i, r in enumerate(grid[:10]):
        cells = [_cellstr(c) for c in r]
        if sum(1 for c in cells if c) >= 2:
            return i, cells
    return 0, [_cellstr(c) for c in (grid[0] if grid else [])]


def _find(headers: list[str], *needles: str, avoid: tuple = ()) -> Optional[int]:
    """Index of the first header containing all `needles` (normalised) and none of `avoid`."""
    for i, h in enumerate(headers):
        f = _fz(h)
        if all(_fz(n) in f for n in needles) and not any(_fz(a) in f for a in avoid):
            return i
    return None


def _kind(headers: list[str]) -> Optional[str]:
    """Classify a sheet from its header wording."""
    h = headers
    has = lambda *n, **k: _find(h, *n, **k) is not None
    if has("กลุ่ม") and has("วิชา") and has("คาบ") and (has("สัปดาห์") or has("ต่อสัปดาห์")):
        return "plan"
    if has("นักเรียน") and (has("แผนการเรียน") or (has("วิชา") and has("ภาคเรียน"))) and not has("กลุ่ม"):
        return "enroll"
    if has("ครู") and has("วัน") and has("คาบเริ่ม") and has("คาบสิ้นสุด"):
        return "teacher_unavail"
    if has("ห้อง") and has("วัน") and has("คาบเริ่ม") and has("คาบสิ้นสุด"):
        return "room_unavail"
    if has("วัน") and has("คาบ") and has("เริ่ม") and has("สิ้นสุด") and has("อนุญาต"):
        return "grid"
    if has("วันเรียน") and (has("นาที") or has("คาบ")):
        return "term"
    if has("เงื่อนไข") and has("ค่า"):
        return "constraints"
    if has("ห้อง") and has("ความจุ"):
        return "rooms"
    if has("รหัสครู") and (has("สูงสุดต่อวัน") or has("ชื่อครู") or has("ความถนัด")):
        return "teachers"
    if has("กลุ่ม") and (has("จำนวนผู้เรียน") or has("จำนวนนักเรียน")):
        return "groups"
    if has("รหัสนักเรียน") and has("กลุ่ม"):
        return "students"
    if has("วิชา") and has("ชื่อวิชา"):
        return "catalogue"
    if len(h) == 2 and has("วิชา") and has("ครู"):
        return "eligible"
    return None


def classify(grids: list[tuple[str, list]]) -> dict:
    """label -> (kind, header_index, headers, rows). Only sheets that clearly fit are returned."""
    out = {}
    for label, grid in grids:
        if not grid:
            continue
        hi, headers = _hdr(grid)
        k = _kind(headers)
        if k:
            out[label] = (k, hi, headers, grid[hi + 1:])
    return out


def looks_relational(found: dict) -> bool:
    kinds = {v[0] for v in found.values()}
    return "plan" in kinds and ("groups" in kinds or "eligible" in kinds or "rooms" in kinds)


def _day_index(text, days: int) -> Optional[int]:
    d = _DAY_LOOKUP.get(_norm(text))
    return d if d is not None and d < days else None


def build(grids: list[tuple[str, list]]) -> Optional[tuple[Problem, list[Issue]]]:
    found = classify(grids)
    if not looks_relational(found):
        return None
    issues: list[Issue] = []

    def fix(kind, msg, file="", hint=""):
        issues.append(Issue("fix", file, 0, msg, hint, kind))

    by_kind: dict = defaultdict(list)
    for label, (k, hi, headers, rows) in found.items():
        by_kind[k].append((label, hi, headers, rows))
    first = lambda k: by_kind[k][0] if by_kind.get(k) else None

    # ---------------- time grid ------------------------------------------------------------
    cfg = Config()
    term = first("term")
    if term:
        _, _, h, rows = term
        r0 = rows[0] if rows else []
        di, mi = _find(h, "วันเรียน"), _find(h, "นาที")
        if di is not None and _to_int(r0[di] if di < len(r0) else None):
            cfg.days = max(1, min(7, _to_int(r0[di])))
        if mi is not None and _to_int(r0[mi] if mi < len(r0) else None):
            cfg.minutes = _to_int(r0[mi])
    g = first("grid")
    if g:
        _, _, h, rows = g
        di, pi, si, ei, ai = _find(h, "วัน", avoid=("ลำดับ",)), _find(h, "คาบ"), _find(h, "เริ่ม"), _find(h, "สิ้นสุด"), _find(h, "อนุญาต")
        periods, allowed, starts = 0, defaultdict(set), {}
        n_days = set()
        for r in rows:
            p = _to_int(r[pi]) if pi is not None and pi < len(r) else None
            if not p:
                continue
            periods = max(periods, p)
            dname = _cellstr(r[di]) if di is not None and di < len(r) else ""
            n_days.add(dname)
            ok = _cellstr(r[ai]) in ("ใช่", "yes", "Yes", "Y", "true", "True", "1") if ai is not None and ai < len(r) else True
            if ok:
                allowed[p].add(dname)
            if si is not None and si < len(r) and p == 1 and not starts.get(1):
                starts[1] = _cellstr(r[si])
        if periods:
            cfg.periods = periods
            ndays = max(1, len(n_days))
            cfg.days = min(cfg.days, ndays) if term else ndays
            # a period that is blocked on at least half of the days is treated as a break (e.g. lunch)
            cfg.break_after = sorted(p for p in range(1, periods + 1) if len(allowed[p]) * 2 < ndays)
            if starts.get(1) and re.match(r"^\d{1,2}:\d{2}", starts[1]):
                cfg.start = starts[1][:5]
            uneven = [p for p in range(1, periods + 1) if 0 < len(allowed[p]) < ndays and p not in cfg.break_after]
            if uneven:
                fix("grid_uneven", f"คาบ {uneven} ไม่เปิดให้จัดบางวัน: ระบบใช้ตารางคาบแบบเดียวกันทุกวัน", g[0])
    prob = Problem(config=cfg)
    day_names = {}  # normalised thai day text -> index
    for k, v in _DAY_LOOKUP.items():
        if v < cfg.days:
            day_names[k] = v

    def slot_set(day_text, a, b):
        d = day_names.get(_norm(day_text))
        if d is None or a is None:
            return set()
        b = b if b is not None else a
        return {(d, p - 1) for p in range(max(1, a), min(cfg.periods, b) + 1) if not cfg.is_break(p - 1)}

    # ---------------- rooms ------------------------------------------------------------------
    if first("rooms"):
        label, _, h, rows = first("rooms")
        ix = dict(id=_find(h, "รหัสห้อง"), name=_find(h, "ชื่อห้อง"), type=_find(h, "ประเภท"), cap=_find(h, "ความจุ"),
                  dept=_find(h, "แผนก"), bld=_find(h, "อาคาร"))
        for n, r in enumerate(rows, start=2):
            get = lambda k: _cellstr(r[ix[k]]) if ix[k] is not None and ix[k] < len(r) else ""
            rid = get("id")
            if not rid:
                continue
            cap = _to_int(get("cap")) or 40
            name = get("name") or rid
            prob.rooms[rid] = Room(rid, name, cap, get("type") or "ทั่วไป", n, set(), get("dept"))
    # ---------------- teachers ---------------------------------------------------------------
    if first("teachers"):
        label, _, h, rows = first("teachers")
        ix = dict(id=_find(h, "รหัสครู"), name=_find(h, "ชื่อ"), day=_find(h, "ต่อวัน"), week=_find(h, "ต่อสัปดาห์"),
                  dept=_find(h, "แผนก"))
        for n, r in enumerate(rows, start=2):
            get = lambda k: _cellstr(r[ix[k]]) if ix[k] is not None and ix[k] < len(r) else ""
            tid = get("id")
            if not tid:
                continue
            prob.teachers[tid] = Teacher(tid, get("name") or tid, _to_int(get("day")) or cfg.usable_periods, set(), n,
                                         _to_int(get("week")), get("dept"))
    # ---------------- groups / students ------------------------------------------------------
    if first("groups"):
        label, _, h, rows = first("groups")
        ix = dict(id=_find(h, "รหัสกลุ่ม"), name=_find(h, "ชื่อกลุ่ม"), size=_find(h, "จำนวน"))
        for n, r in enumerate(rows, start=2):
            get = lambda k: _cellstr(r[ix[k]]) if ix[k] is not None and ix[k] < len(r) else ""
            gid = get("id")
            if gid:
                prob.groups[gid] = Group(gid, get("name") or gid, _to_int(get("size")) or 30, n)
    if first("students"):
        label, _, h, rows = first("students")
        ix = dict(id=_find(h, "รหัสนักเรียน"), name=_find(h, "ชื่อ", avoid=("รหัส",)), grp=_find(h, "รหัสกลุ่ม"))
        for n, r in enumerate(rows, start=2):
            get = lambda k: _cellstr(r[ix[k]]) if ix[k] is not None and ix[k] < len(r) else ""
            sid = get("id")
            if sid and get("grp"):
                prob.students[sid] = Student(sid, get("name") or sid, get("grp"), n)

    # ---------------- unavailability -----------------------------------------------------------
    for label, _, h, rows in by_kind.get("teacher_unavail", []):
        ix = dict(who=_find(h, "รหัสครู"), day=_find(h, "วัน"), a=_find(h, "คาบเริ่ม"), b=_find(h, "คาบสิ้นสุด"))
        n_ok = 0
        for r in rows:
            g_ = lambda k: r[ix[k]] if ix[k] is not None and ix[k] < len(r) else None
            t = prob.teachers.get(_cellstr(g_("who")))
            if t is None:
                continue
            s = slot_set(_cellstr(g_("day")), _to_int(g_("a")), _to_int(g_("b")))
            t.unavailable |= s
            n_ok += bool(s)
        fix("unavail_loaded", f"อ่านเวลาครูไม่สะดวก {n_ok} รายการ", label)
    for label, _, h, rows in by_kind.get("room_unavail", []):
        ix = dict(who=_find(h, "รหัสห้อง"), day=_find(h, "วัน"), a=_find(h, "คาบเริ่ม"), b=_find(h, "คาบสิ้นสุด"))
        for r in rows:
            g_ = lambda k: r[ix[k]] if ix[k] is not None and ix[k] < len(r) else None
            room = prob.rooms.get(_cellstr(g_("who")))
            if room is not None:
                room.unavailable |= slot_set(_cellstr(g_("day")), _to_int(g_("a")), _to_int(g_("b")))

    # ---------------- catalogue + eligibility --------------------------------------------------
    names = {}
    if first("catalogue"):
        _, _, h, rows = first("catalogue")
        ci, ni = _find(h, "รหัสวิชา"), _find(h, "ชื่อวิชา")
        for r in rows:
            if ci is not None and ni is not None and ci < len(r) and ni < len(r) and _cellstr(r[ci]):
                names[_cellstr(r[ci])] = _cellstr(r[ni])
    elig = defaultdict(list)
    if first("eligible"):
        _, _, h, rows = first("eligible")
        ci, ti = _find(h, "วิชา"), _find(h, "ครู")
        for r in rows:
            if ci is not None and ti is not None and max(ci, ti) < len(r):
                c, t = _cellstr(r[ci]), _cellstr(r[ti])
                if c and t in prob.teachers and t not in elig[c]:
                    elig[c].append(t)

    # ---------------- plan = the things to schedule ---------------------------------------------
    label, _, h, rows = first("plan")
    ix = dict(id=_find(h, "รหัสแผน"), grp=_find(h, "รหัสกลุ่ม"), course=_find(h, "รหัสวิชา"),
              per=_find(h, "จำนวนคาบ"), rtype=_find(h, "ประเภทห้อง"), block=_find(h, "ติดกัน"), teacher=_find(h, "ครู"))
    if ix["id"] is None:
        ix["id"] = 0
    seen = Counter()
    n_assigned = 0
    for n, r in enumerate(rows, start=2):
        get = lambda k: _cellstr(r[ix[k]]) if ix[k] is not None and ix[k] < len(r) else ""
        pid = get("id") or f"P{n}"
        if not get("course") and not get("grp"):
            continue
        seen[pid] += 1
        if seen[pid] > 1:
            pid = f"{pid}_{n}"
        per = _to_int(get("per")) or 2
        blk = _to_int(get("block")) or 1
        code = get("course")
        tid = get("teacher")
        cands = [t for t in elig.get(code, [])] if code else []
        c = Course(pid, names.get(code) or code or pid, get("grp"), tid if tid in prob.teachers else "", per,
                   get("rtype") or "ทั่วไป", min(blk, per), n, code, cands, False)
        if tid and tid not in prob.teachers:
            fix("teacher_unknown", f"แผน {pid}: ไม่พบครู {tid} ให้ระบบเลือกเอง", label)
        if not c.teacher_id and not cands:
            c.candidates = []  # autofix will give a placeholder teacher
        prob.courses[pid] = c
        n_assigned += bool(c.teacher_id)
    free = sum(1 for c in prob.courses.values() if not c.teacher_id and c.candidates)
    fix("plan_loaded", f"อ่านแผนการเรียน {len(prob.courses)} รายการ ({sum(c.periods for c in prob.courses.values())} คาบ/สัปดาห์)", label)
    if free:
        fix("teacher_choice", f"{free} รายการยังไม่กำหนดครู: ระบบเลือกครูจากรายชื่อที่สอนได้ให้อัตโนมัติ", label)

    # ---------------- soft weights from the constraints sheet ------------------------------------
    if first("constraints"):
        _, _, h, rows = first("constraints")
        ni, vi = _find(h, "ชื่อเงื่อนไข") if _find(h, "ชื่อเงื่อนไข") is not None else _find(h, "เงื่อนไข", avoid=("รหัส",)), _find(h, "ค่า")
        ti = _find(h, "ประเภท")
        for r in rows:
            if ni is None or vi is None or max(ni, vi) >= len(r):
                continue
            name, val = _cellstr(r[ni]), _to_int(r[vi])
            soft = ti is not None and ti < len(r) and "ยืดหยุ่น" in _cellstr(r[ti])
            if not soft or val is None:
                continue
            if "ว่าง" in name and "กลุ่ม" in name:
                prob.weights_hint["group_gaps"] = max(0, min(20, val))
            elif "ว่าง" in name and "ครู" in name:
                prob.weights_hint["teacher_gaps"] = max(0, min(20, val))
            elif "กระจาย" in name:
                prob.notes.append(f"เงื่อนไข '{name}' (น้ำหนัก {val}) ยังไม่รองรับ")
        if prob.weights_hint:
            fix("weights_loaded", "ใช้น้ำหนักเงื่อนไขเสริมจากไฟล์: " + ", ".join(f"{k}={v}" for k, v in prob.weights_hint.items()), "เงื่อนไข")

    # ---------------- students: does anyone take a different set than their group? ---------------
    if first("enroll") and prob.students:
        _, _, h, rows = first("enroll")
        si, pi = _find(h, "รหัสนักเรียน"), _find(h, "รหัสแผนการเรียน")
        if si is not None and pi is not None:
            plan_of_group = defaultdict(set)
            for c in prob.courses.values():
                plan_of_group[c.group_id].add(c.id)
            taken = defaultdict(set)
            for r in rows:
                if max(si, pi) < len(r):
                    taken[_cellstr(r[si])].add(_cellstr(r[pi]))
            odd = sum(1 for sid, s in prob.students.items() if taken.get(sid) and taken[sid] != plan_of_group.get(s.group_id, set()))
            if odd:
                prob.notes.append(f"นักเรียน {odd} คนลงทะเบียนต่างจากแผนของกลุ่ม: ตรวจซ้อนระดับกลุ่มเท่านั้น (ยังไม่ตรวจระดับบุคคล)")
                fix("enroll_differs", f"นักเรียน {odd} คนเรียนต่างจากแผนของกลุ่ม (ตรวจเฉพาะระดับกลุ่ม)", "ลงทะเบียน")
            else:
                fix("enroll_ok", f"ตรวจการลงทะเบียน {len(taken)} คน: ตรงกับแผนของกลุ่มทั้งหมด จึงตรวจซ้อนระดับกลุ่มได้ครอบคลุม", "ลงทะเบียน")
    return prob, issues
