"""Import CSV / Excel / JSON into a Problem, collecting row-level issues.

Headers are matched through aliases (Thai or English), so a slightly different
template from the organisers can still be read without code changes.
"""
from __future__ import annotations

import csv
import difflib
import io
import json
import re
from dataclasses import dataclass, asdict
from typing import Optional

from .model import (Config, Course, Group, Problem, Room, Student, Teacher,
                    DAY_NAMES, DAY_SHORT, DEFAULT_TIMES)


@dataclass
class Issue:
    level: str  # "error" | "warn"
    file: str
    row: int  # 1-based sheet row incl. header; 0 = whole file
    message: str
    hint: str = ""

    def to_dict(self):
        return asdict(self)


# canonical field -> accepted header names (lower-cased, spaces stripped)
ALIASES = {
    "teachers": {
        "id": ["id", "teacher_id", "รหัสครู", "รหัส", "รหัสผู้สอน"],
        "name": ["name", "teacher_name", "ชื่อ", "ชื่อครู", "ชื่อผู้สอน"],
        "max_per_day": ["max_per_day", "max_hours_per_day", "ชั่วโมงสอนสูงสุด", "คาบสูงสุดต่อวัน", "สอนสูงสุดต่อวัน"],
        "unavailable": ["unavailable", "ไม่ว่าง", "เวลาไม่สะดวก", "เวลาที่ไม่ว่าง"],
    },
    "rooms": {
        "id": ["id", "room_id", "รหัสห้อง", "รหัส"],
        "name": ["name", "room_name", "ชื่อห้อง", "ชื่อ"],
        "capacity": ["capacity", "ความจุ", "ขนาด", "จำนวนที่นั่ง"],
        "type": ["type", "room_type", "ประเภท", "ประเภทห้อง"],
    },
    "groups": {
        "id": ["id", "group_id", "รหัสกลุ่ม", "รหัสกลุ่มเรียน", "รหัส"],
        "name": ["name", "group_name", "ชื่อกลุ่ม", "กลุ่มเรียน", "ชื่อ"],
        "size": ["size", "students", "จำนวนนักเรียน", "จำนวน", "จำนวนคน"],
    },
    "courses": {
        "id": ["id", "course_id", "รหัสรายวิชา", "รหัสวิชา", "รหัส"],
        "subject": ["subject", "name", "ชื่อวิชา", "รายวิชา", "วิชา"],
        "group_id": ["group_id", "group", "รหัสกลุ่ม", "กลุ่มเรียน", "กลุ่ม"],
        "teacher_id": ["teacher_id", "teacher", "รหัสครู", "ครู", "ครูผู้สอน"],
        "periods": ["periods", "hours", "จำนวนคาบ", "คาบต่อสัปดาห์", "ชั่วโมงต่อสัปดาห์", "จำนวนคาบต่อสัปดาห์"],
        "room_type": ["room_type", "type", "ประเภทห้อง", "ห้องที่ต้องใช้"],
        "block": ["block", "consecutive", "คาบต่อเนื่อง", "คาบติดกัน", "จำนวนคาบติดกัน"],
    },
    "students": {
        "id": ["id", "student_id", "รหัสนักเรียน", "รหัสนักศึกษา", "รหัส"],
        "name": ["name", "ชื่อ", "ชื่อนักเรียน", "ชื่อนักศึกษา"],
        "group_id": ["group_id", "group", "รหัสกลุ่ม", "กลุ่มเรียน", "กลุ่ม"],
    },
}
REQUIRED = {
    "teachers": ["id", "name"],
    "rooms": ["id", "capacity"],
    "groups": ["id", "size"],
    "courses": ["id", "group_id", "teacher_id", "periods"],
    "students": ["id", "group_id"],
}
TABLES = ["teachers", "rooms", "groups", "courses", "students"]
FILE_NAMES = {t: f"{t}.csv" for t in TABLES}

TEMPLATE_HEADERS = {
    "teachers": ["id", "name", "max_per_day", "unavailable"],
    "rooms": ["id", "name", "capacity", "type"],
    "groups": ["id", "name", "size"],
    "courses": ["id", "subject", "group_id", "teacher_id", "periods", "room_type", "block"],
    "students": ["id", "name", "group_id"],
}
TEMPLATE_EXAMPLE = {
    "teachers": [["T01", "ครูสมศรี", "6", "จ.1;จ.2;ศ"], ["T02", "ครูวิชัย", "6", ""]],
    "rooms": [["R01", "ห้อง 201", "40", "ทั่วไป"], ["L01", "LAB1", "30", "แล็บ"]],
    "groups": [["G01", "ปวส.1/1", "28"], ["G02", "ปวส.1/2", "26"]],
    "courses": [["C001", "การเขียนโปรแกรม", "G01", "T01", "4", "แล็บ", "2"],
                ["C002", "คณิตศาสตร์", "G01", "T02", "3", "ทั่วไป", "1"]],
    "students": [["S0001", "นักเรียนตัวอย่าง", "G01"]],
}


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", str(s or "").strip().lower())


def _fz(s: str) -> str:
    """Aggressive normalisation for fuzzy header matching (drops spaces and punctuation)."""
    return re.sub(r"[\s_\-\.\(\)\[\]:/\\,*#]+", "", str(s or "").strip().lower())


def _map_headers(table: str, headers: list[str], override: Optional[dict] = None) -> dict:
    """canonical field -> column index.  Three passes (exact, contains, fuzzy) so that
    slightly different real-world headers still map, and one column maps to one field."""
    result: dict = {}
    used: set = set()
    fz = [_fz(h) for h in headers]
    if override:
        for canon, hdr in override.items():
            if canon in ALIASES[table] and hdr in headers:
                result[canon] = headers.index(hdr)
                used.add(result[canon])
    fields = [f for f in ALIASES[table] if f not in result]
    for passno in (1, 2, 3):
        for canon in fields:
            if canon in result:
                continue
            best, best_score = None, 0.0
            for i, h in enumerate(fz):
                if i in used or not h:
                    continue
                for a in ALIASES[table][canon]:
                    fa = _fz(a)
                    if passno == 1 and h == fa:
                        sc = 1.0
                    elif passno == 2 and len(fa) >= 4 and (fa in h or (len(h) >= 4 and h in fa)):
                        sc = 0.9
                    elif passno == 3 and len(fa) >= 4 and difflib.SequenceMatcher(None, h, fa).ratio() >= 0.8:
                        sc = difflib.SequenceMatcher(None, h, fa).ratio()
                    else:
                        continue
                    if sc > best_score:
                        best, best_score = i, sc
            if best is not None:
                result[canon] = best
                used.add(best)
    return result


def _header_score(table: str, headers: list[str]) -> int:
    m = _map_headers(table, headers)
    return sum(2 if f in REQUIRED[table] else 1 for f in m)


def find_header_row(table: str, grid: list[list]) -> int:
    """Real files often have a title above the header; pick the row that looks most like one."""
    best_i, best = 0, -1
    for i, row in enumerate(grid[:15]):
        cells = [str(c) if c is not None else "" for c in row]
        if sum(1 for c in cells if c.strip()) < 2:
            continue
        sc = _header_score(table, cells)
        if sc > best:
            best_i, best = i, sc
    return best_i


def detect_table(grid: list[list]) -> Optional[str]:
    """Guess which table a sheet/file holds from its header content."""
    best_t, best = None, 3
    for t in TABLES:
        if not grid:
            continue
        i = find_header_row(t, grid)
        cells = [str(c) if c is not None else "" for c in grid[i]]
        sc = _header_score(t, cells)
        if sc > best:
            best_t, best = t, sc
    return best_t


_DAY_LOOKUP = {}
for i, n in enumerate(DAY_NAMES):
    _DAY_LOOKUP[_norm(n)] = i
for i, n in enumerate(DAY_SHORT):
    _DAY_LOOKUP[_norm(n)] = i
    _DAY_LOOKUP[_norm(n.rstrip("."))] = i
for i, n in enumerate(["mon", "tue", "wed", "thu", "fri", "sat", "sun"]):
    _DAY_LOOKUP[n] = i


def parse_slots(text: str, cfg: Config) -> tuple[set, list[str]]:
    """'จ.1;จ.2;ศ' -> {(0,0),(0,1),(4,0..P-1)}.  Returns (slots, bad_tokens)."""
    slots: set = set()
    bad: list[str] = []
    for tok in re.split(r"[;,|/]+", str(text or "")):
        tok = tok.strip()
        if not tok:
            continue
        rng = re.match(r"^(.*?)[\s:_]*(\d+)\s*-\s*(\d+)$", tok)
        if rng:
            d = _DAY_LOOKUP.get(_norm(rng.group(1)))
            a, b = int(rng.group(2)), int(rng.group(3))
            if d is None or d >= cfg.days or a < 1 or b < a or b > cfg.periods:
                bad.append(tok)
            else:
                for p in range(a - 1, b):
                    slots.add((d, p))
            continue
        m = re.match(r"^(.*?)[\s\-:_]*(\d+)?$", tok)
        day_s, per_s = (m.group(1), m.group(2)) if m else (tok, None)
        d = _DAY_LOOKUP.get(_norm(day_s)) if day_s else None
        if d is None or d >= cfg.days:
            bad.append(tok)
            continue
        if per_s is None:
            for p in range(cfg.periods):
                slots.add((d, p))
        else:
            p = int(per_s) - 1
            if 0 <= p < cfg.periods:
                slots.add((d, p))
            else:
                bad.append(tok)
    return slots, bad


def _to_int(v, default: Optional[int] = None) -> Optional[int]:
    try:
        s = str(v).strip()
        if s == "":
            return default
        return int(float(s))
    except (ValueError, TypeError):
        return None


def _cellstr(v) -> str:
    """Excel gives numbers as floats (6700001.0); keep ids clean."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def build_problem(tables: dict, cfg: Optional[Config] = None, mapping: Optional[dict] = None):
    """tables: {table: (filename, headers, rows, first_row)}.
    mapping: optional {table: {canonical_field: header_text}} chosen by the user.
    Returns (problem, issues, unmapped)."""
    issues: list[Issue] = []
    unmapped: list[dict] = []
    mapping = mapping or {}
    prob = Problem(config=cfg or Config())

    for table in TABLES:
        if table not in tables:
            if table in ("teachers", "groups"):
                continue  # can be derived from courses (see below)
            if table in ("rooms", "courses"):
                issues.append(Issue("error", FILE_NAMES[table], 0, f"ไม่พบไฟล์/ชีต {table}",
                                    "อัปโหลดไฟล์นี้หรือใช้ไฟล์แม่แบบ"))
            continue
        fname, headers, rows, first_row = tables[table]
        headers = [_cellstr(h) for h in headers]
        cmap = _map_headers(table, headers, mapping.get(table))
        missing = [f for f in REQUIRED[table] if f not in cmap]
        if missing:
            issues.append(Issue("error", fname, first_row - 1, f"ไม่พบคอลัมน์ที่จำเป็น: {', '.join(missing)}",
                                f"หัวคอลัมน์ที่อ่านได้: {', '.join(h for h in headers if h)} · เลือกจับคู่คอลัมน์ด้านล่าง"))
            unmapped.append({"table": table, "file": fname, "missing": missing,
                             "fields": {f: ALIASES[table][f][0] for f in ALIASES[table]},
                             "headers": [h for h in headers if h]})
            continue

        def cell(row, field, default=""):
            i = cmap.get(field)
            if i is None or i >= len(row):
                return default
            return _cellstr(row[i]) if row[i] is not None else default

        seen = set()
        for n, row in enumerate(rows, start=first_row):
            if not any(_cellstr(c) for c in row if c is not None):
                continue
            rid = cell(row, "id")
            if not rid:
                issues.append(Issue("error", fname, n, "ไม่มีรหัส (id)", "ใส่รหัสที่ไม่ซ้ำกัน"))
                continue
            if rid in seen:
                issues.append(Issue("error", fname, n, f"รหัส {rid} ซ้ำในไฟล์เดียวกัน", "เปลี่ยนรหัสหรือลบแถวซ้ำ"))
                continue
            seen.add(rid)

            if table == "teachers":
                mpd = _to_int(cell(row, "max_per_day"), prob.config.periods)
                if mpd is None or mpd <= 0:
                    issues.append(Issue("error", fname, n, f"ชั่วโมงสอนสูงสุด/วัน ของ {rid} ไม่ถูกต้อง", "ใส่จำนวนเต็มบวก เช่น 6"))
                    mpd = prob.config.periods
                un, bad = parse_slots(cell(row, "unavailable"), prob.config)
                for b_ in bad:
                    issues.append(Issue("error", fname, n, f"อ่านเวลาไม่ว่าง '{b_}' ของ {rid} ไม่ได้",
                                        "ใช้รูปแบบ จ.1;อ.2;พ.1-3 หรือ ศ (ทั้งวัน)"))
                prob.teachers[rid] = Teacher(rid, cell(row, "name") or rid, mpd, un, n)
            elif table == "rooms":
                cap = _to_int(cell(row, "capacity"))
                if cap is None or cap <= 0:
                    issues.append(Issue("error", fname, n, f"ความจุห้อง {rid} ต้องเป็นจำนวนเต็มบวก", "เช่น 40"))
                    continue
                prob.rooms[rid] = Room(rid, cell(row, "name") or rid, cap, cell(row, "type") or "ทั่วไป", n)
            elif table == "groups":
                size = _to_int(cell(row, "size"))
                if size is None or size <= 0:
                    issues.append(Issue("error", fname, n, f"จำนวนนักเรียนกลุ่ม {rid} ต้องเป็นจำนวนเต็มบวก", "เช่น 30"))
                    continue
                prob.groups[rid] = Group(rid, cell(row, "name") or rid, size, n)
            elif table == "courses":
                per = _to_int(cell(row, "periods"))
                blk = _to_int(cell(row, "block"), 1)
                if per is None or per <= 0:
                    issues.append(Issue("error", fname, n, f"จำนวนคาบของวิชา {rid} ต้องเป็นจำนวนเต็มบวก", "เช่น 3"))
                    continue
                if blk is None or blk <= 0:
                    issues.append(Issue("error", fname, n, f"จำนวนคาบติดกันของวิชา {rid} ไม่ถูกต้อง", "ใช้ 1, 2 หรือ 3"))
                    continue
                prob.courses[rid] = Course(rid, cell(row, "subject") or rid, cell(row, "group_id"),
                                           cell(row, "teacher_id"), per, cell(row, "room_type") or "ทั่วไป", blk, n)
            elif table == "students":
                prob.students[rid] = Student(rid, cell(row, "name") or rid, cell(row, "group_id"), n)

    _resolve_references(prob, tables, issues)
    return prob, issues, unmapped


def _resolve_references(prob: Problem, tables: dict, issues: list[Issue]) -> None:
    """Real data often refers to teachers/groups by *name*, or has no teacher/group sheet.
    Resolve by name when unambiguous; derive missing master tables from courses."""
    by_name_t = {_fz(t.name): t.id for t in prob.teachers.values()}
    by_name_g = {_fz(g.name): g.id for g in prob.groups.values()}
    fixed_t, fixed_g = set(), set()
    made_t, made_g = {}, {}

    for c in prob.courses.values():
        if "teachers" not in tables:
            if c.teacher_id and c.teacher_id not in prob.teachers:
                made_t[c.teacher_id] = c.row
        elif c.teacher_id not in prob.teachers and _fz(c.teacher_id) in by_name_t:
            fixed_t.add(c.teacher_id)
            c.teacher_id = by_name_t[_fz(c.teacher_id)]
        if "groups" not in tables:
            if c.group_id and c.group_id not in prob.groups:
                made_g[c.group_id] = c.row
        elif c.group_id not in prob.groups and _fz(c.group_id) in by_name_g:
            fixed_g.add(c.group_id)
            c.group_id = by_name_g[_fz(c.group_id)]
    for s in prob.students.values():
        if "groups" in tables and s.group_id not in prob.groups and _fz(s.group_id) in by_name_g:
            s.group_id = by_name_g[_fz(s.group_id)]

    if fixed_t:
        issues.append(Issue("warn", "courses", 0, f"แปลงชื่อครูเป็นรหัสให้อัตโนมัติ {len(fixed_t)} ชื่อ",
                            "ตัวอย่าง: " + ", ".join(sorted(fixed_t)[:3])))
    if fixed_g:
        issues.append(Issue("warn", "courses", 0, f"แปลงชื่อกลุ่มเรียนเป็นรหัสให้อัตโนมัติ {len(fixed_g)} ชื่อ",
                            "ตัวอย่าง: " + ", ".join(sorted(fixed_g)[:3])))
    for tid, row in made_t.items():
        prob.teachers[tid] = Teacher(tid, tid, prob.config.periods, set(), 0)
    if made_t:
        issues.append(Issue("warn", "teachers", 0,
                            f"ไม่มีไฟล์ครู: สร้างครู {len(made_t)} คนจากคอลัมน์ครูในรายวิชา (เพดานสอน {prob.config.periods} คาบ/วัน ไม่มีเวลาไม่ว่าง)",
                            "ถ้ามีข้อมูลเวลาไม่ว่างหรือเพดานสอน ให้เพิ่มไฟล์ teachers"))
    for gid, row in made_g.items():
        prob.groups[gid] = Group(gid, gid, 30, 0)
    if made_g:
        issues.append(Issue("warn", "groups", 0,
                            f"ไม่มีไฟล์กลุ่มเรียน: สร้างกลุ่ม {len(made_g)} กลุ่มจากรายวิชา สมมติกลุ่มละ 30 คน",
                            "ถ้ามีจำนวนนักเรียนจริง ให้เพิ่มไฟล์ groups เพื่อให้ตรวจความจุห้องถูกต้อง"))


# ---- readers ------------------------------------------------------------

def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp874", "tis-620"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def read_csv_grid(data: bytes) -> list[list[str]]:
    text = _decode(data)
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
        delim = dialect.delimiter
    except csv.Error:
        delim = ","
    return [r for r in csv.reader(io.StringIO(text), delimiter=delim)]


def read_csv_bytes(data: bytes) -> tuple[list[str], list[list[str]]]:
    rows = read_csv_grid(data)
    if not rows:
        return [], []
    return rows[0], rows[1:]


def _table_from_name(name: str) -> Optional[str]:
    n = _norm(name).replace(".csv", "").replace(".xlsx", "")
    for t in TABLES:
        if t in n:
            return t
    thai = {"ครู": "teachers", "ผู้สอน": "teachers", "อาจารย์": "teachers", "ห้อง": "rooms", "กลุ่ม": "groups",
            "รายวิชา": "courses", "วิชา": "courses", "นักเรียน": "students", "นักศึกษา": "students"}
    for k, v in thai.items():
        if k in n:
            return v
    return None


def _add_grid(raw: dict, label: str, name_hint: str, grid: list[list], issues: list[Issue]) -> None:
    grid = [[_cellstr(c) for c in r] for r in grid]
    grid = [r for r in grid if any(r)] if len(grid) > 2000000 else grid
    if not grid:
        return
    table = _table_from_name(name_hint) or detect_table(grid)
    if table is None:
        issues.append(Issue("warn", label, 0, "ไม่รู้ว่าไฟล์/ชีตนี้คือข้อมูลอะไร ข้ามไป",
                            "ตั้งชื่อ teachers, rooms, groups, courses, students หรือใช้หัวคอลัมน์ตามแม่แบบ"))
        return
    if table in raw:
        issues.append(Issue("warn", label, 0, f"มี {table} มากกว่าหนึ่งไฟล์/ชีต ใช้อันแรก", ""))
        return
    h = find_header_row(table, grid)
    raw[table] = (label, grid[h], grid[h + 1:], h + 2)


def read_files(files: list[tuple[str, bytes]]):
    """Parse uploads into raw tables without interpreting them. -> (raw, cfg, issues)"""
    issues: list[Issue] = []
    raw: dict = {}
    cfg = Config()
    for fname, data in files:
        low = fname.lower()
        try:
            if low.endswith(".json"):
                r, c, i = _raw_from_json(data, fname)
                raw.update({k: v for k, v in r.items() if k not in raw})
                cfg = c
                issues += i
            elif low.endswith(".xlsx") or low.endswith(".xlsm"):
                import openpyxl
                wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
                for ws in wb.worksheets:
                    grid = [list(r) for r in ws.iter_rows(values_only=True)]
                    if _norm(ws.title) in ("config", "ตั้งค่า"):
                        cfg = _config_from_rows([[_cellstr(c) for c in r] for r in grid])
                        continue
                    _add_grid(raw, f"{fname}:{ws.title}", ws.title, grid, issues)
            elif low.endswith(".csv") or low.endswith(".txt") or low.endswith(".tsv"):
                _add_grid(raw, fname, fname, read_csv_grid(data), issues)
            else:
                issues.append(Issue("warn", fname, 0, "ชนิดไฟล์ไม่รองรับ", "ใช้ CSV, XLSX หรือ JSON"))
        except Exception as e:  # a broken file must give a message, not a 500
            issues.append(Issue("error", fname, 0, f"อ่านไฟล์ไม่ได้: {type(e).__name__}: {e}",
                                "ตรวจว่าไฟล์ไม่เสียและไม่ได้ตั้งรหัสผ่าน"))
    return raw, cfg, issues


def load_files_ex(files: list[tuple[str, bytes]], mapping: Optional[dict] = None):
    raw, cfg, issues = read_files(files)
    prob, more, unmapped = build_problem(raw, cfg, mapping)
    return prob, issues + more, raw, cfg, unmapped


def load_files(files: list[tuple[str, bytes]]) -> tuple[Problem, list[Issue]]:
    prob, issues, _raw, _cfg, _un = load_files_ex(files)
    return prob, issues


def load_xlsx(data: bytes, fname: str = "workbook.xlsx") -> tuple[Problem, list[Issue]]:
    return load_files([(fname, data)])


def _config_from_rows(rows) -> Config:
    cfg = Config()
    kv = {_norm(r[0]): r[1] for r in rows if len(r) >= 2}
    if _to_int(kv.get("days")):
        cfg.days = _to_int(kv["days"])
    if _to_int(kv.get("periods")):
        cfg.periods = _to_int(kv["periods"])
    if "break_after" in kv:
        cfg.break_after = [int(x) for x in re.findall(r"\d+", str(kv["break_after"]))]
    return cfg


def _raw_from_json(data: bytes, fname: str):
    try:
        doc = json.loads(_decode(data))
    except Exception as e:
        return {}, Config(), [Issue("error", fname, 0, f"อ่าน JSON ไม่ได้: {e}", "ตรวจเครื่องหมาย , และ \" ให้ครบ")]
    cfgd = doc.get("config", {}) or {}
    cfg = Config(
        days=int(cfgd.get("days", 5)), periods=int(cfgd.get("periods", 8)),
        break_after=list(cfgd.get("break_after", [4])),
        period_times=list(cfgd.get("period_times", DEFAULT_TIMES)),
    )
    raw = {}
    for t in TABLES:
        items = doc.get(t)
        if not isinstance(items, list):
            continue
        headers = list(TEMPLATE_HEADERS[t])
        rows = []
        for it in items:
            row = []
            for h in headers:
                v = it.get(h, "") if isinstance(it, dict) else ""
                if h == "unavailable" and isinstance(v, list):
                    v = ";".join(f"{DAY_SHORT[d]}{p + 1}" for d, p in v)
                row.append(_cellstr(v))
            rows.append(row)
        raw[t] = (fname + ":" + t, headers, rows, 2)
    return raw, cfg, []


def load_json(data: bytes, fname: str = "problem.json") -> tuple[Problem, list[Issue]]:
    raw, cfg, issues = _raw_from_json(data, fname)
    if issues:
        return Problem(), issues
    prob, more, _ = build_problem(raw, cfg)
    return prob, more


# ---- templates ----------------------------------------------------------

def template_csv(table: str) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(TEMPLATE_HEADERS[table])
    for r in TEMPLATE_EXAMPLE[table]:
        w.writerow(r)
    return "﻿" + buf.getvalue()


def template_xlsx() -> bytes:
    import openpyxl
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for t in TABLES:
        ws = wb.create_sheet(t)
        ws.append(TEMPLATE_HEADERS[t])
        for r in TEMPLATE_EXAMPLE[t]:
            ws.append(r)
    ws = wb.create_sheet("config")
    ws.append(["days", 5])
    ws.append(["periods", 8])
    ws.append(["break_after", "4"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def template_json() -> str:
    doc = {"config": {"days": 5, "periods": 8, "break_after": [4], "period_times": DEFAULT_TIMES}}
    for t in TABLES:
        doc[t] = [dict(zip(TEMPLATE_HEADERS[t], r)) for r in TEMPLATE_EXAMPLE[t]]
    return json.dumps(doc, ensure_ascii=False, indent=2)
