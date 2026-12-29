"""The master-data pages: teachers, groups, subjects, rooms ... listed in plain Thai with an add / edit / delete form each.

There is no second copy of the data: every table here is one of the uploaded files (the college's own files stay the single source of
truth), found by its header, and a change is written back into that file and the whole data set is read again, exactly like the
file editor of the check page. This module only works out *which* file holds what, what each column is called, and who uses whom.
"""
from __future__ import annotations

import re
from typing import Optional

from . import loader, official, sources

# the competition's seven files: the table each one is, and the column that holds the table's own code
OFFICIAL_ROLE = {"teacher": "teachers", "room": "rooms", "student_group": "groups", "subject": "subjects", "teach": "teach", "register": "register"}
OFFICIAL_OWN = {"teachers": "teacher_id", "rooms": "room_id", "groups": "group_id", "subjects": "subject_id", "sections": "section_id"}
OFFICIAL_NAME = {"teachers": "teacher_name", "rooms": "room_name", "groups": "group_name", "subjects": "subject_name"}

TITLE = {"sections": "ตอนเรียน (วิชา · ครู · กลุ่ม)", "teachers": "ครู", "rooms": "ห้องเรียน", "groups": "กลุ่มเรียน", "subjects": "รายวิชา", "courses": "รายการสอน (วิชา · กลุ่ม · ครู)", "students": "นักเรียน",
         "teach": "ครูที่สอนแต่ละวิชา", "register": "วิชาที่แต่ละกลุ่มลงทะเบียน"}
HINT = {"sections": "แต่ละแถวคือ วิชาหนึ่งที่ครูคนหนึ่งสอนให้กลุ่มหนึ่งหรือหลายกลุ่มพร้อมกัน", "teachers": "ครูทุกคนในวิทยาลัย", "rooms": "ห้องเรียน ห้องปฏิบัติการ และสนาม", "groups": "กลุ่มเรียน/ห้องของนักเรียน พร้อมครูที่ปรึกษา",
        "subjects": "รายวิชาในหลักสูตร", "courses": "แต่ละแถวคือ วิชาหนึ่งของกลุ่มหนึ่ง ที่ครูคนหนึ่งสอน", "students": "รายชื่อนักเรียนรายคน",
        "teach": "ครูคนไหนสอนวิชาอะไรได้ ระบบใช้เลือกครูให้เมื่อวิชานั้นไม่ได้ระบุครู", "register": "กลุ่มเรียนแต่ละกลุ่มต้องเรียนวิชาอะไรบ้าง"}
ORDER = ["groups", "teachers", "subjects", "rooms", "courses", "sections", "register", "teach", "students"]
ENTITY = ("teachers", "rooms", "groups", "subjects", "courses", "sections", "students")   # roles that have a code of their own
OWN_LABEL = {"sections": "รหัสตอนเรียน", "teachers": "รหัสครู", "rooms": "รหัสห้อง", "groups": "รหัสกลุ่ม", "subjects": "รหัสวิชา", "courses": "รหัสรายการ", "students": "รหัสนักเรียน"}
NAME_LABEL = {"teachers": "ชื่อครู", "rooms": "ชื่อห้อง", "groups": "ชื่อกลุ่ม", "subjects": "ชื่อวิชา", "students": "ชื่อ-สกุล"}
LABEL = {"max_periods_per_day": "สอนสูงสุดต่อวัน (คาบ)", "max_periods_per_week": "สอนไม่เกิน/สัปดาห์", "level": "ระดับชั้น", "building": "อาคาร",
         "periods_per_week": "คาบต่อสัปดาห์", "credits": "หน่วยกิต", "block_pattern": "แบ่งช่วงคาบ", "required_room_type": "ประเภทห้องที่ใช้",
         "total_students": "จำนวนนักเรียนรวม", "group_ids": "กลุ่มเรียน (คั่นด้วย ;)",
         "capacity": "ความจุ (ที่นั่ง)", "type": "ประเภทห้อง", "size": "จำนวนนักเรียน", "student_count": "จำนวนนักเรียน", "advisor": "ครูที่ปรึกษา",
         "subject": "ชื่อวิชา", "group_id": "กลุ่มเรียน", "teacher_id": "ครู", "subject_id": "วิชา", "periods": "คาบต่อสัปดาห์", "room_type": "ประเภทห้องที่ใช้",
         "block": "คาบติดกัน", "fixed_time": "ล็อกเวลา", "joint": "เรียนรวมกับ", "max_per_day": "สอนสูงสุดต่อวัน (คาบ)", "unavailable": "เวลาที่ไม่ว่าง",
         "role": "ตำแหน่ง", "dept": "แผนก", "every_day": "ต้องสอนทุกวัน", "min_per_week": "สอนอย่างน้อย/สัปดาห์", "max_per_week": "สอนไม่เกิน/สัปดาห์",
         "theory": "ทฤษฎี (ชม.)", "practice": "ปฏิบัติ (ชม.)", "credit": "หน่วยกิต",
         # the competition's own column names
         "group_code": "รหัสกลุ่มตามทะเบียน", "advisor_name": "ครูที่ปรึกษา", "department": "แผนก", "room_type": "ประเภทห้อง",
         "theory_hours": "ทฤษฎี (ชม.)", "practice_hours": "ปฏิบัติ (ชม.)"}
NUMERIC = {"max_periods_per_day", "max_periods_per_week", "periods_per_week", "credits", "total_students", "capacity", "size", "student_count", "periods", "block", "max_per_day", "min_per_week", "max_per_week", "theory", "practice", "credit", "theory_hours", "practice_hours"}
HELP = {"unavailable": "เช่น จ.1;จ.2;ศ (ใช้ ; คั่น)", "fixed_time": "เช่น พ.8;พ.9 (เว้นว่างถ้าให้ระบบจัดเอง)", "joint": "ชื่อเดียวกันของวิชาที่เรียนรวมกัน", "every_day": "ใส่ 1 ถ้าใช่",
        "type": "เช่น ทั่วไป แล็บ สนาม", "room_type": "เช่น ทั่วไป แล็บ สนาม"}


class InUse(sources.SourceError):
    def __init__(self, used: int):
        super().__init__(f"ยังถูกใช้อยู่ใน {used} รายการ")
        self.used = used


def _fz(s) -> str:
    return re.sub(r"\s+", "", str(s or "")).strip().lower()


def role_of(name: str, data: bytes, grid: list) -> Optional[str]:
    k = official.kind_of(name, data)
    if k in OFFICIAL_ROLE:
        return OFFICIAL_ROLE[k]
    if not grid:
        return None
    heads = {_fz(h) for h in grid[sources.header_row(grid)]}   # the "sections" workbook: its sheets are known by their exact column names
    if {"section_id", "teacher_id", "group_ids"} <= heads:
        return "sections"
    if {"subject_id", "subject_name"} <= heads and not heads & {"section_id", "teacher_id", "group_id"}:
        return "subjects"
    return loader.detect_table(grid)


def _columns(role: str, headers: list) -> list[dict]:
    """One entry per header cell: what the column is called, whether it holds the table's own code, whether it points at another table."""
    off = role in OFFICIAL_OWN or role in ("teach", "register", "sections")
    canon: dict = {}
    if role in loader.TABLES and not (off and any(h in headers for h in ("teacher_id", "room_id", "group_id", "subject_id"))):
        canon = {i: c for c, i in loader._map_headers(role, [str(h) for h in headers]).items()}
    cols = []
    for i, h in enumerate(headers):
        h = str(h or "").strip()
        key = canon.get(i) or _fz(h)
        own = (key == "id" and role in ENTITY) or (off and role in OFFICIAL_OWN and h == OFFICIAL_OWN[role])
        name = (key == "name" or (role == "courses" and key == "subject")) or (off and role in OFFICIAL_NAME and h == OFFICIAL_NAME[role])
        ref = None
        if not own:
            if key in ("advisor", "advisor_name"):
                ref = "teachers"
            elif key == "teacher_id" and role != "teachers":
                ref = "teachers"
            elif key == "group_id" and role != "groups":
                ref = "groups"
            elif key == "subject_id" and role != "subjects":
                ref = "subjects"
        if own:
            label = OWN_LABEL.get(role, h)
        elif name and role in NAME_LABEL:
            label = NAME_LABEL[role]
        else:
            label = ("ประเภทห้อง" if role == "rooms" and key in ("type", "room_type") else LABEL.get(key)) or h or f"คอลัมน์ {i + 1}"
        cols.append({"i": i, "header": h, "label": label, "own": bool(own), "name": bool(name), "ref": ref, "many": "groups" if key == "group_ids" else None, "num": key in NUMERIC, "help": HELP.get(key, ""),
                     "free": key in ("advisor", "advisor_name")})
    return cols


def tables(files: list) -> list[dict]:
    """Every editable table among the uploaded files, in a fixed order, with its columns."""
    out, seen = [], set()
    for idx, (name, data) in enumerate(files):
        if not sources.editable(name):
            continue
        try:
            sheets = sources.sheets_of(name, data)
        except Exception:
            continue
        for sh in sheets:
            try:
                grid = sources.read_grid(name, data, sh)
            except Exception:
                continue
            role = role_of(name, data, grid)
            if not role or role in seen:   # the first file of a kind is the one the system reads
                continue
            head = sources.header_row(grid)
            headers = grid[head] if grid else []
            cols = _columns(role, headers)
            n = sum(1 for i, r in enumerate(grid) if i > head and any(str(c).strip() for c in r))
            seen.add(role)
            out.append({"key": f"{idx}:{sh}", "role": role, "title": TITLE[role], "hint": HINT[role], "file": name + (f" › {sh}" if sh else ""), "idx": idx, "sheet": sh,
                        "count": n, "head": head, "columns": cols, "version": sources.version(data)})
    if "sections" in seen:   # that workbook states its classes in one sheet; whatever else looked like a list of classes is a read-me
        out = [t for t in out if t["role"] != "courses"]
    out.sort(key=lambda t: ORDER.index(t["role"]) if t["role"] in ORDER else 99)
    return out


def _data_rows(grid: list, head: int, ncols: int):
    for i, r in enumerate(grid):
        if i <= head or not any(str(c).strip() for c in r):
            continue
        yield i, [str(c) for c in (list(r) + [""] * ncols)[:ncols]]


def _entity_options(files: list, tabs: list[dict]) -> dict:
    """role -> [{"id", "label"}] for the tables other tables point at (a teacher list for the advisor box ...)."""
    opts: dict = {}
    for t in tabs:
        if t["role"] not in ("teachers", "groups", "subjects"):
            continue
        name, data = files[t["idx"]]
        grid = sources.read_grid(name, data, t["sheet"])
        own = next((c["i"] for c in t["columns"] if c["own"]), 0)
        nm = next((c["i"] for c in t["columns"] if c["name"]), None)
        lst = []
        for _i, r in _data_rows(grid, t["head"], len(t["columns"])):
            code = r[own].strip()
            if code:
                lst.append({"id": code, "label": r[nm].strip() if nm is not None and r[nm].strip() else ""})
        opts[t["role"]] = lst
    return opts


def usage(files: list, tabs: list[dict]) -> dict:
    """role -> {value: how many rows of other tables point at it}; a teacher is also found by name (an advisor written as a name)."""
    use: dict = {"teachers": {}, "groups": {}, "subjects": {}}
    for t in tabs:
        refs = [c for c in t["columns"] if c["ref"] or c["many"]]
        if not refs:
            continue
        name, data = files[t["idx"]]
        grid = sources.read_grid(name, data, t["sheet"])
        for _i, r in _data_rows(grid, t["head"], len(t["columns"])):
            for c in refs:
                for v in ([x.strip() for x in re.split(r"[;,|]", r[c["i"]])] if c["many"] else [r[c["i"]].strip()]):
                    if v:
                        d = use[c["ref"] or c["many"]]
                        d[v] = d.get(v, 0) + 1
    return use


def _used(use: dict, role: str, r: list, own: Optional[int], nm: Optional[int]) -> int:
    """How many rows of other tables point at this row (by its code, or by its name when a teacher is written as a name)."""
    if own is None or role not in use:
        return 0
    d = use[role]
    code, name = r[own].strip(), (r[nm].strip() if nm is not None else "")
    return d.get(code, 0) + (d.get(name, 0) if name and name != code else 0)


def next_code(codes: list) -> str:
    """The code the next new row would naturally have (G05 -> G06, T014 -> T015); '' when the existing codes show no pattern."""
    pats = [re.fullmatch(r"(\D*)(\d+)", c.strip()) for c in codes if c.strip()]
    pats = [m for m in pats if m]
    if not pats:
        return ""
    prefix = max({m.group(1) for m in pats}, key=lambda p: sum(1 for m in pats if m.group(1) == p))
    same = [m for m in pats if m.group(1) == prefix]
    width = max(len(m.group(2)) for m in same)
    return prefix + str(max(int(m.group(2)) for m in same) + 1).zfill(width)


def rows(files: list, key: str, q: str, offset: int, limit: int) -> dict:
    tabs = tables(files)
    t = next((x for x in tabs if x["key"] == key), None)
    if not t:
        raise sources.SourceError("ไม่พบตารางนี้ในไฟล์ของวิทยาลัย")
    name, data = files[t["idx"]]
    grid = sources.read_grid(name, data, t["sheet"])
    cols = t["columns"]
    use = usage(files, tabs) if t["role"] in ("teachers", "groups", "subjects") else {}
    own = next((c["i"] for c in cols if c["own"]), None)
    nm = next((c["i"] for c in cols if c["name"]), None)
    q = q.strip().lower()
    hit = []
    for i, r in _data_rows(grid, t["head"], len(cols)):
        if q and not any(q in c.lower() for c in r):
            continue
        hit.append({"r": i, "cells": r, "used": _used(use, t["role"], r, own, nm)})
    need = {c["ref"] for c in cols if c["ref"]}
    opts = {k: v for k, v in _entity_options(files, tabs).items() if k in need}
    codes = [r[own].strip() for _i, r in _data_rows(grid, t["head"], len(cols))] if own is not None and t["role"] in ENTITY else []
    return {**{k: t[k] for k in ("key", "role", "title", "hint", "file", "idx", "sheet", "columns", "version")}, "next_code": next_code(codes), "total": len(hit), "offset": offset,
            "rows": hit[offset:offset + limit], "refs": opts}


def plan(files: list, body: dict) -> dict:
    """Check one add / edit / delete and turn it into the edit the file editor understands ({"set"|"delete"|"append"}). Raises SourceError (Thai)."""
    tabs = tables(files)
    t = next((x for x in tabs if x["key"] == str(body.get("key", ""))), None)
    if not t:
        raise sources.SourceError("ไม่พบตารางนี้ในไฟล์ของวิทยาลัย")
    name, data = files[t["idx"]]
    if body.get("version") != sources.version(data):
        raise sources.SourceError("ข้อมูลเปลี่ยนไปแล้วตั้งแต่เปิดดู โหลดหน้านี้ใหม่")
    grid = sources.read_grid(name, data, t["sheet"])
    cols, op = t["columns"], body.get("op")
    own = next((c for c in cols if c["own"]), None)
    existing = {i: r for i, r in _data_rows(grid, t["head"], len(cols))}
    if op == "delete":
        r = int(body.get("row", -1))
        if r not in existing:
            raise sources.SourceError("ไม่พบแถวที่จะลบ (ข้อมูลอาจเปลี่ยนไปแล้ว)")
        if own and t["role"] in ("teachers", "groups", "subjects") and not body.get("force"):
            nm = next((c["i"] for c in cols if c["name"]), None)
            used = _used(usage(files, tabs), t["role"], existing[r], own["i"], nm)
            if used:
                raise InUse(used)
        return {"delete": [r]}
    values = body.get("values") or {}
    if not isinstance(values, dict):
        raise sources.SourceError("ข้อมูลที่ส่งมาไม่ถูกต้อง")
    opts = _entity_options(files, tabs)
    clean: dict = {}
    for c in cols:
        v = str(values.get(str(c["i"]), values.get(c["i"], "")) if (str(c["i"]) in values or c["i"] in values) else "").strip()
        if len(v) > sources.MAX_CELL:
            raise sources.SourceError(f"“{c['label']}” ยาวเกินไป")
        if c["num"] and v and not re.fullmatch(r"\d+(\.\d+)?", v):
            raise sources.SourceError(f"“{c['label']}” ต้องเป็นตัวเลข")
        if c["ref"] and v:
            known = {o["id"] for o in opts.get(c["ref"], [])} | ({o["label"] for o in opts.get(c["ref"], []) if o["label"]} if c["free"] else set())   # an advisor may be written as a name
            if v not in known:
                raise sources.SourceError(f"“{c['label']}” ต้องเลือกจากรายการที่มีอยู่ ({v} ไม่มีในระบบ)")
        if c["many"] and v:
            known = {o["id"] for o in opts.get(c["many"], [])}
            gone = [x.strip() for x in re.split(r"[;,|]", v) if x.strip() and x.strip() not in known]
            if gone:
                raise sources.SourceError(f"“{c['label']}” มีรหัสที่ไม่มีในระบบ: {', '.join(gone)}")
        clean[c["i"]] = v
    if own and t["role"] in ENTITY:
        code = clean.get(own["i"], "")
        if op == "add":
            if not code:
                raise sources.SourceError(f"กรุณาใส่{own['label']}")
            if any(r[own["i"]].strip().lower() == code.lower() for r in existing.values()):
                raise sources.SourceError(f"{own['label']} {code} มีอยู่แล้ว ใช้รหัสอื่น")
    if op == "add":
        if not any(clean.values()):
            raise sources.SourceError("ยังไม่ได้กรอกข้อมูล")
        return {"append": [[clean.get(i, "") for i in range(len(cols))]]}
    if op == "edit":
        r = int(body.get("row", -1))
        if r not in existing:
            raise sources.SourceError("ไม่พบแถวที่จะแก้ (ข้อมูลอาจเปลี่ยนไปแล้ว)")
        sets = [[r, c["i"], clean[c["i"]]] for c in cols if not c["own"] and clean[c["i"]] != existing[r][c["i"]]]
        if not sets:
            raise sources.SourceError("ยังไม่ได้เปลี่ยนอะไร")
        return {"set": sets}
    raise sources.SourceError("คำสั่งไม่ถูกต้อง")
