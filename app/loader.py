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
from collections import defaultdict
from functools import lru_cache
from dataclasses import dataclass, asdict
from typing import Optional

from .model import (Config, Course, Group, Problem, Room, Student, Teacher,
                    DAY_NAMES, DAY_SHORT, DEFAULT_TIMES)


@dataclass
class Issue:
    level: str  # "error" | "warn" | "fix" (lenient mode: value was repaired automatically)
    file: str
    row: int  # 1-based sheet row incl. header; 0 = whole file
    message: str
    hint: str = ""
    kind: str = ""  # groups similar fixes together in the UI

    def to_dict(self):
        return asdict(self)


# canonical field -> accepted header names (lower-cased, spaces stripped)
ALIASES = {
    "teachers": {
        "id": ["id", "teacher_id", "รหัสครู", "รหัส", "รหัสผู้สอน", "รหัสอาจารย์"],
        "name": ["name", "teacher_name", "ชื่อ", "ชื่อครู", "ชื่อผู้สอน", "ชื่อสกุล", "ครู", "อาจารย์", "ผู้สอน"],
        "max_per_day": ["max_per_day", "max_hours_per_day", "ชั่วโมงสอนสูงสุด", "คาบสูงสุดต่อวัน", "สอนสูงสุดต่อวัน"],
        "unavailable": ["unavailable", "ไม่ว่าง", "เวลาไม่สะดวก", "เวลาที่ไม่ว่าง"],
        # optional: what the printed forms and the score sheet need (position, department, weekly hours)
        "role": ["role", "position", "ตำแหน่ง"],
        "dept": ["department", "dept", "แผนก"],
        "every_day": ["every_day", "teach_every_day", "สอนทุกวัน", "ต้องสอนทุกวัน", "ทุกวัน"],
        "min_per_week": ["min_per_week", "min_hours", "ชั่วโมงสอนต่ำสุด", "ชั่วโมงขั้นต่ำ"],
        "max_per_week": ["max_per_week", "max_hours", "ชั่วโมงสอนสูงสุดต่อสัปดาห์", "ชั่วโมงสูงสุดต่อสัปดาห์"],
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
        "advisor": ["advisor", "advisors", "ครูที่ปรึกษา", "ที่ปรึกษา"],
    },
    "courses": {
        "id": ["id", "course_id", "รหัสรายวิชา", "รหัสวิชา", "รหัส", "code", "course_code"],
        "subject": ["subject", "name", "ชื่อวิชา", "รายวิชา", "วิชา", "ชื่อรายวิชา", "course_name"],
        "group_id": ["group_id", "group", "รหัสกลุ่ม", "กลุ่มเรียน", "กลุ่ม", "ชั้นเรียน", "ห้องเรียน", "class", "classroom"],
        "teacher_id": ["teacher_id", "teacher", "รหัสครู", "ครู", "ครูผู้สอน", "ผู้สอน", "อาจารย์", "อาจารย์ผู้สอน", "lecturer", "instructor"],
        "periods": ["periods", "hours", "จำนวนคาบ", "คาบต่อสัปดาห์", "ชั่วโมงต่อสัปดาห์", "จำนวนคาบต่อสัปดาห์", "คาบ", "ชั่วโมง", "ชม", "hrs", "จำนวนชั่วโมง"],
        "room_type": ["room_type", "type", "ประเภทห้อง", "ห้องที่ต้องใช้", "ห้อง", "roomtype", "ประเภท"],
        "block": ["block", "consecutive", "คาบต่อเนื่อง", "คาบติดกัน", "จำนวนคาบติดกัน"],
        # optional: a locked time ("พ.8;พ.9" or "วันพุธ 15.00-17.00") and a joint class (several groups meet together)
        "fixed_time": ["fixed_time", "เวลาเรียน", "เวลาที่กำหนด", "ล็อกเวลา", "เวลาล็อก"],
        "joint": ["joint", "เรียนรวม", "กลุ่มเรียนรวม"],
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
    "teachers": ["id", "name", "max_per_day", "unavailable", "role", "department", "min_per_week", "max_per_week", "every_day"],
    "rooms": ["id", "name", "capacity", "type"],
    "groups": ["id", "name", "size", "advisor"],
    "courses": ["id", "subject", "group_id", "teacher_id", "periods", "room_type", "block", "fixed_time", "joint"],
    "students": ["id", "name", "group_id"],
}
TEMPLATE_EXAMPLE = {
    "teachers": [["T01", "ครูสมศรี", "6", "จ.1;จ.2;ศ", "หัวหน้าแผนก", "คอมพิวเตอร์", "18", "24", "1"], ["T02", "ครูวิชัย", "6", "", "ครูประจำ", "สามัญ", "", "", ""]],
    "rooms": [["R01", "ห้อง 201", "40", "ทั่วไป"], ["L01", "LAB1", "30", "แล็บ"]],
    "groups": [["G01", "ปวส.1/1", "28", "ครูสมศรี"], ["G02", "ปวส.1/2", "26", "ครูวิชัย"]],
    "courses": [["C001", "การเขียนโปรแกรม", "G01", "T01", "4", "แล็บ", "2", "", ""],
                ["C002", "คณิตศาสตร์", "G01", "T02", "3", "ทั่วไป", "1", "", ""],
                ["C003", "ลูกเสือ", "G01", "T01", "2", "สนาม", "2", "พ.8;พ.9", ""]],
    "students": [["S0001", "นักเรียนตัวอย่าง", "G01"]],
}


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", str(s or "").strip().lower())


def _fz(s: str) -> str:
    """Aggressive normalisation for fuzzy header matching (drops spaces and punctuation)."""
    return _fz_text(str(s or ""))


@lru_cache(maxsize=50000)
def _fz_text(s: str) -> str:
    return re.sub(r"[\s_\-\.\(\)\[\]:/\\,*#]+", "", s.strip().lower())


@lru_cache(maxsize=200000)
def _alike(h: str, fa: str) -> float:
    """How alike two texts are (difflib); 0 when their lengths alone already rule out the 0.8 the caller asks for."""
    if 2 * min(len(h), len(fa)) < 0.8 * (len(h) + len(fa)):
        return 0.0
    return difflib.SequenceMatcher(None, h, fa).ratio()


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
                    elif passno == 3 and len(fa) >= 4 and _alike(h, fa) >= 0.8:
                        sc = _alike(h, fa)
                    else:
                        continue
                    if sc > best_score:
                        best, best_score = i, sc
            if best is not None:
                result[canon] = best
                used.add(best)
    return result


def _header_score(table: str, headers: list[str]) -> int:
    return _header_score_of(table, tuple(headers))


@lru_cache(maxsize=20000)
def _header_score_of(table: str, headers: tuple) -> int:   # the same first rows are asked about again and again (every table kind, every page)
    m = _map_headers(table, list(headers))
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
                    if not cfg.is_break(p):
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
                if not cfg.is_break(p):
                    slots.add((d, p))
        else:
            p = int(per_s) - 1
            if 0 <= p < cfg.periods:
                if not cfg.is_break(p):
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


def _infer_columns(table: str, headers: list[str], rows: list, cmap: dict) -> list[str]:
    """Lenient mode: guess still-missing required columns from the *content* of unmapped columns.
    Mutates cmap, returns the list of fields guessed."""
    guessed = []
    used = set(cmap.values())
    sample = rows[:200]

    def col(i):
        return [_cellstr(r[i]) for r in sample if i < len(r) and _cellstr(r[i])]

    def small_ints(vals, lo=1, hi=120):
        ok = [v for v in vals if _to_int(v) is not None and lo <= _to_int(v) <= hi]
        return len(vals) > 0 and len(ok) >= 0.8 * len(vals)

    for f in REQUIRED[table]:
        if f in cmap:
            continue
        cands = [i for i in range(len(headers)) if i not in used]
        pick = None
        if f == "id":
            for i in cands:
                v = col(i)
                if v and len(set(v)) == len(v):
                    pick = i
                    break
        elif f in ("periods", "capacity", "size"):
            lo, hi = (1, 40) if f == "periods" else (1, 400)
            for i in cands:
                if small_ints(col(i), lo, hi):
                    pick = i
                    break
        if pick is not None:
            cmap[f] = pick
            used.add(pick)
            guessed.append(f)
    return guessed


def _fixed_start(text: str, cfg: Config):
    """A locked time as written in the file -> ((day, first period 0-based), None), or (None, why not).
    Accepts the slot notation of the unavailable column ("พ.8;พ.9") and plain words ("วันพุธ 15.00-17.00")."""
    from . import rules_th
    from .conditions import day_index
    slots, bad = parse_slots(text, cfg)
    if slots and not bad:
        days = {d for d, _ in slots}
        ps = sorted(p for _, p in slots)
        if len(days) != 1:
            return None, "ต้องอยู่ในวันเดียวกัน"
        if any(b - a != 1 and not any(cfg.is_break(x) for x in range(a + 1, b)) for a, b in zip(ps, ps[1:])):
            return None, "ต้องเป็นคาบที่ติดกัน"
        return (next(iter(days)), ps[0]), None
    dd, pp = rules_th.parse_days(text), rules_th.parse_periods(text, cfg)
    di = day_index(dd[0]) if dd and dd[0] != "ทุกวัน" else None
    if di is not None and pp:
        return (di, pp["from"] - 1), None
    return None, "ไม่พบวันและเวลาที่ชัดเจน"


def _read_extras(prob: Problem, issues: list, fname_of, teacher_extra: list, pins: list, advisor_text: dict) -> None:
    """What the sheets said beyond the plain columns: say it, and turn identical locked times into joint classes."""
    def info(kind, msg, file=""):
        issues.append(Issue("info", file, 0, msg, "", kind))

    daily = [t.name for t in prob.teachers.values() if t.every_day]
    if daily:
        info("every_day_read", f"อ่านครูที่ต้องสอนทุกวัน {len(daily)} คน ({', '.join(daily[:4])}{' …' if len(daily) > 4 else ''}) ตามที่ไฟล์ระบุ", fname_of("teachers"))
    if teacher_extra:
        info("teacher_columns", f"อ่านข้อมูลเพิ่มของครู (ตำแหน่ง/แผนก/ชั่วโมงสอนต่อสัปดาห์) {len(teacher_extra)} คน", fname_of("teachers"))
    for gid, text in advisor_text.items():     # the class advisor, by teacher id or by name
        ids = []
        for part in re.split(r"[;,/|]+", text):
            part = part.strip()
            t = prob.teachers.get(part) or next((x for x in prob.teachers.values() if x.name.strip() == part), None)
            if t is not None and t.id not in ids:
                ids.append(t.id)
        g = prob.groups.get(gid)
        if g is not None:
            g.advisors, g.advisor_text = ids, text
    if advisor_text:
        info("advisors_read", f"อ่านครูที่ปรึกษาของกลุ่ม {len(advisor_text)} กลุ่ม", fname_of("groups"))
    if pins:
        info("fixed_time_read", f"อ่านเวลาที่ล็อกไว้ของ {len(pins)} รายวิชา ({', '.join(sorted(set(pins))[:4])})", fname_of("courses"))
    # several groups that must meet at the same locked time with the same length are ONE joint class (one shared room, teachers differ)
    by = defaultdict(list)
    for c in prob.courses.values():
        if c.pin is not None and not c.joint:
            by[(c.subject, c.pin, c.periods, c.block, c.room_type)].append(c)
    made = []
    for (subject, *_), cs in by.items():
        if len({c.group_id for c in cs}) >= 2 and len({c.teacher_id for c in cs}) == len(cs):
            for c in cs:
                c.joint = "J:" + subject
            made.append(f"{subject} ({len(cs)} กลุ่ม)")
    explicit = defaultdict(set)
    for c in prob.courses.values():
        if c.joint and not any(c.subject == m.split(" (")[0] for m in made):
            explicit[c.joint].add(c.group_id)
    if explicit:
        info("joint_read", "อ่านวิชาเรียนรวมจากไฟล์ (หลายกลุ่มเรียนพร้อมกัน เวลาเดียวกัน ห้องเดียวกัน ครูต่างคนกัน): "
             + ", ".join(f"{tag.split(':', 1)[-1]} {len(gs)} กลุ่ม" for tag, gs in explicit.items()), fname_of("courses"))
    if made:
        info("joint_inferred", "ล็อกเวลาเดียวกันและคาบเท่ากัน ระบบจัดเป็นวิชาเรียนรวม (เวลาเดียวกัน ห้องเดียวกัน ครูต่างคนกัน): " + ", ".join(made), fname_of("courses"))


def build_problem(tables: dict, cfg: Optional[Config] = None, mapping: Optional[dict] = None, lenient: bool = False):
    """tables: {table: (filename, headers, rows, first_row)}.
    mapping: optional {table: {canonical_field: header_text}} chosen by the user.
    lenient: never block on a bad value - apply a default/skip, and record it as a 'fix'.
    Returns (problem, issues, unmapped)."""
    issues: list[Issue] = []
    unmapped: list[dict] = []
    mapping = mapping or {}
    prob = Problem(config=cfg or Config())
    teacher_extra: list[str] = []      # teachers whose position / department / weekly hours were read
    pins: list[str] = []               # courses given a locked time
    advisor_text: dict = {}            # group id -> the advisor as written

    def bad(kind, fname, n, msg, hint=""):
        issues.append(Issue("fix" if lenient else "error", fname, n, msg, hint, kind))

    for table in TABLES:
        if table not in tables:
            if table in ("teachers", "groups"):
                continue  # can be derived from courses (see below)
            if table == "courses" or (table == "rooms" and not lenient):
                issues.append(Issue("error", FILE_NAMES[table], 0, f"ไม่พบไฟล์/ชีต {table}",
                                    "อัปโหลดไฟล์นี้หรือใช้ไฟล์แม่แบบ"))
            continue
        fname, headers, rows, first_row = tables[table]
        headers = [_cellstr(h) for h in headers]
        cmap = _map_headers(table, headers, mapping.get(table))
        missing = [f for f in REQUIRED[table] if f not in cmap]
        if missing and lenient:
            guessed = _infer_columns(table, headers, rows, cmap)
            for f in guessed:
                issues.append(Issue("fix", fname, first_row - 1,
                                    f"กำหนดคอลัมน์ '{headers[cmap[f]]}' เป็น {f} จากเนื้อหา", "", "guess_column"))
            missing = [f for f in REQUIRED[table] if f not in cmap]
            for f in missing:
                issues.append(Issue("fix", fname, first_row - 1, f"ไม่พบคอลัมน์ {f} ใช้ค่าเริ่มต้นแทน", "", "missing_column"))
            missing = []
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
                if lenient:
                    rid = cell(row, "name") or cell(row, "subject") or f"{table[0].upper()}{n}"
                    bad("gen_id", fname, n, f"แถว {n} ไม่มีรหัส ใช้ '{rid}' แทน")
                else:
                    bad("", fname, n, "ไม่มีรหัส (id)", "ใส่รหัสที่ไม่ซ้ำกัน")
                    continue
            if rid in seen:
                if lenient and table == "courses":
                    new_id = f"{rid}_{n}"
                    bad("dup_id", fname, n, f"รหัสวิชา {rid} ซ้ำ เก็บทั้งสองแถว (แถวนี้ใช้รหัส {new_id})")
                    rid = new_id
                elif lenient:
                    bad("dup_id", fname, n, f"รหัส {rid} ซ้ำ ใช้แถวแรก ข้ามแถวนี้")
                    continue
                else:
                    bad("", fname, n, f"รหัส {rid} ซ้ำในไฟล์เดียวกัน", "เปลี่ยนรหัสหรือลบแถวซ้ำ")
                    continue
            seen.add(rid)

            if table == "teachers":
                mpd = _to_int(cell(row, "max_per_day"), prob.config.usable_periods)
                if mpd is None or mpd <= 0:
                    bad("default_value", fname, n, f"ชั่วโมงสอนสูงสุด/วัน ของ {rid} ไม่ถูกต้อง"
                        + (f" ใช้ {prob.config.usable_periods}" if lenient else ""), "ใส่จำนวนเต็มบวก เช่น 6")
                    mpd = prob.config.usable_periods
                un, bad_tokens = parse_slots(cell(row, "unavailable"), prob.config)
                for b_ in bad_tokens:
                    bad("bad_slot", fname, n, f"อ่านเวลาไม่ว่าง '{b_}' ของ {rid} ไม่ได้" + (" ข้ามไป" if lenient else ""),
                        "ใช้รูปแบบ จ.1;อ.2;พ.1-3 หรือ ศ (ทั้งวัน)")
                prob.teachers[rid] = t_ = Teacher(rid, cell(row, "name") or rid, mpd, un, n)
                t_.role, t_.dept = cell(row, "role"), cell(row, "dept")
                lo_, hi_ = _to_int(cell(row, "min_per_week")), _to_int(cell(row, "max_per_week"))
                t_.min_per_week, t_.max_per_week = (lo_ if lo_ and lo_ > 0 else None), (hi_ if hi_ and hi_ > 0 else None)
                t_.every_day = str(cell(row, "every_day") or "").strip().lower() in ("1", "true", "yes", "y", "t", "ใช่", "ทุกวัน", "x", "✓")
                if t_.role or t_.dept or t_.min_per_week or t_.max_per_week:
                    teacher_extra.append(t_.name)
            elif table == "rooms":
                cap = _to_int(cell(row, "capacity"))
                if cap is None or cap <= 0:
                    bad("default_value", fname, n, f"ความจุห้อง {rid} ไม่ถูกต้อง" + (" ใช้ 40" if lenient else ""), "เช่น 40")
                    if not lenient:
                        continue
                    cap = 40
                prob.rooms[rid] = Room(rid, cell(row, "name") or rid, cap, cell(row, "type") or "ทั่วไป", n)
            elif table == "groups":
                size = _to_int(cell(row, "size"))
                if size is None or size <= 0:
                    bad("default_value", fname, n, f"จำนวนนักเรียนกลุ่ม {rid} ไม่ถูกต้อง" + (" ใช้ 30" if lenient else ""), "เช่น 30")
                    if not lenient:
                        continue
                    size = 30
                prob.groups[rid] = Group(rid, cell(row, "name") or rid, size, n)
                if cell(row, "advisor"):
                    advisor_text[rid] = cell(row, "advisor")
            elif table == "courses":
                per = _to_int(cell(row, "periods"))
                blk = _to_int(cell(row, "block"), 1)
                if per is None or per <= 0:
                    bad("default_value", fname, n, f"จำนวนคาบของวิชา {rid} ไม่ถูกต้อง" + (" ใช้ 2 คาบ" if lenient else ""), "เช่น 3")
                    if not lenient:
                        continue
                    per = 2
                if blk is None or blk <= 0:
                    bad("default_value", fname, n, f"จำนวนคาบติดกันของวิชา {rid} ไม่ถูกต้อง" + (" ใช้ 1" if lenient else ""), "ใช้ 1, 2 หรือ 3")
                    if not lenient:
                        continue
                    blk = 1
                prob.courses[rid] = c_ = Course(rid, cell(row, "subject") or rid, cell(row, "group_id"),
                                                cell(row, "teacher_id"), per, cell(row, "room_type") or "ทั่วไป", blk, n)
                if cell(row, "fixed_time") and cell(row, "fixed_time") not in ("-", "–"):
                    start, err = _fixed_start(cell(row, "fixed_time"), prob.config)
                    if start is None:
                        bad("bad_slot", fname, n, f"อ่านเวลาล็อกของวิชา {c_.subject} ({rid}) '{cell(row, 'fixed_time')}' ไม่ได้ ({err}) ข้ามการล็อก",
                            "ใช้รูปแบบ พ.8;พ.9 หรือ วันพุธ 15.00-17.00")
                    else:
                        c_.pin = start
                        pins.append(c_.subject)
                if cell(row, "joint").strip().lower() in ("1", "y", "yes", "true", "t", "ใช่", "รวม", "เรียนรวม", "x", "✓"):
                    c_.joint = "J:" + c_.subject
            elif table == "students":
                prob.students[rid] = Student(rid, cell(row, "name") or rid, cell(row, "group_id"), n)

    _resolve_references(prob, tables, issues)
    _read_extras(prob, issues, fname_of=lambda t: tables[t][0] if t in tables else "", teacher_extra=teacher_extra, pins=pins, advisor_text=advisor_text)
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
                            "ตัวอย่าง: " + ", ".join(sorted(fixed_t)[:3]), "name_to_id"))
    if fixed_g:
        issues.append(Issue("warn", "courses", 0, f"แปลงชื่อกลุ่มเรียนเป็นรหัสให้อัตโนมัติ {len(fixed_g)} ชื่อ",
                            "ตัวอย่าง: " + ", ".join(sorted(fixed_g)[:3]), "name_to_id"))
    for tid, row in made_t.items():
        prob.teachers[tid] = Teacher(tid, tid, prob.config.usable_periods, set(), 0)
    if made_t:
        issues.append(Issue("warn", "teachers", 0,
                            f"ไม่มีไฟล์ครู: สร้างครู {len(made_t)} คนจากคอลัมน์ครูในรายวิชา (เพดานสอน {prob.config.usable_periods} คาบ/วัน ไม่มีเวลาไม่ว่าง)",
                            "ถ้ามีข้อมูลเวลาไม่ว่างหรือเพดานสอน ให้เพิ่มไฟล์ teachers", "derived_table"))
    for gid, row in made_g.items():
        prob.groups[gid] = Group(gid, gid, 30, 0)
    if made_g:
        issues.append(Issue("warn", "groups", 0,
                            f"ไม่มีไฟล์กลุ่มเรียน: สร้างกลุ่ม {len(made_g)} กลุ่มจากรายวิชา สมมติกลุ่มละ 30 คน",
                            "ถ้ามีจำนวนนักเรียนจริง ให้เพิ่มไฟล์ groups เพื่อให้ตรวจความจุห้องถูกต้อง", "derived_table"))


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
    if not grid:
        return
    raw.setdefault("_grids", []).append((label, grid))
    table = _table_from_name(name_hint) or detect_table(grid)
    if table is None:
        raw.setdefault("_unknown", []).append((label, grid))
        issues.append(Issue("warn", label, 0, "ไม่รู้ว่าไฟล์/ชีตนี้คือข้อมูลอะไร",
                            "ตั้งชื่อ teachers, rooms, groups, courses, students หรือใช้หัวคอลัมน์ตามแม่แบบ", "unknown_sheet"))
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


def auto_load(files: list[tuple[str, bytes]]):
    """Lenient end-to-end load: parse, repair, never block. Returns (problem, issues)."""
    from .autofix import autofix
    from . import sections
    if sections.detect(files):   # the sections workbook: nothing is repaired or guessed, what is wrong is reported
        return sections.load(files)
    try:  # the organisers' 7-CSV format first: it is the most specific
        from . import official
        off = official.build(files)
    except Exception as e:
        off = None
    if off is not None:
        prob, issues = off
        autofix(prob, issues)
        from .assign import assign_teachers
        st = assign_teachers(prob, seed=0)
        if st["free"]:
            issues.append(Issue("info", "teach.csv", 0,   # a decision the system makes (several teachers may teach it), not a repair
                                f"เลือกครูให้ {st['assigned']}/{st['free']} รายวิชาจาก teach.csv ครูที่แน่นที่สุดใช้เวลาว่างไป {st['max_util']}%",
                                "", "teacher_assigned"))
        return prob, issues
    raw, cfg, read_issues = read_files(files)
    # a read-time "error" (broken file) only means that file was skipped
    for i in read_issues:
        if i.level == "error":
            i.level, i.kind = "warn", "unreadable_file"
    unknown = raw.pop("_unknown", [])
    grids = raw.pop("_grids", [])
    rel = None
    try:
        from . import relational
        rel = relational.build(grids) if grids else None
    except Exception as e:  # never let the specialised importer break the generic one
        read_issues.append(Issue("warn", "relational", 0, f"อ่านแบบหลายชีตเชื่อมกันไม่สำเร็จ ({type(e).__name__}) ใช้แบบทั่วไปแทน", "", "relational_failed"))
    if rel is not None:
        prob, issues = rel
        prob.config = prob.config
        autofix(prob, issues)
        from .assign import assign_teachers
        st = assign_teachers(prob, seed=0)
        if st["free"]:
            issues.append(Issue("info", "ครูที่สอนได้", 0,
                                f"เลือกครูให้ {st['assigned']}/{st['free']} รายวิชา ภาระสูงสุด {st['max_util']}% ของเพดาน"
                                + (f" · เกินเพดาน {st['overloaded']} จุด" if st["overloaded"] else ""), "", "teacher_assigned"))
        return prob, [i for i in read_issues if i.kind == "unreadable_file"] + issues
    if "courses" not in raw and unknown:
        # last resort: the biggest sheet we could not classify is probably the course list,
        # but only if it looks like a table (several columns and rows), never for stray text
        label, grid = max(unknown, key=lambda x: len(x[1]) * (len(x[1][0]) if x[1] else 0))
        width = max((len(r) for r in grid), default=0)
        if width >= 3 and len(grid) >= 3:
            h = find_header_row("courses", grid)
            raw["courses"] = (label, grid[h], grid[h + 1:], h + 2)
            read_issues.append(Issue("fix", label, 0, "ไม่ทราบชนิดชีต: ใช้เป็นรายวิชา", "", "guess_sheet"))
    prob, issues, _un = build_problem(raw, cfg, None, lenient=True)
    autofix(prob, issues)
    return prob, read_issues + issues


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
    for key in ("break_after", "break_periods", "lunch", "พัก", "คาบพัก"):
        if key in kv:
            cfg.break_after = [int(x) for x in re.findall(r"\d+", str(kv[key]))]
            break
    if kv.get("start") and re.match(r"^\d{1,2}:\d{2}", str(kv["start"])):
        cfg.start = str(kv["start"])[:5]
    if _to_int(kv.get("minutes")):
        cfg.minutes = _to_int(kv["minutes"])
    for key in ("group_max_per_day", "เพดานคาบต่อวัน", "คาบสูงสุดต่อวัน"):   # the same keys as the competition's settings table
        if _to_int(kv.get(key)) and _to_int(kv[key]) >= 1:
            cfg.group_max_per_day = _to_int(kv[key])
            break
    for key in ("max_block", "คาบติดกันสูงสุด", "เรียนติดกันสูงสุด"):
        if _to_int(kv.get(key)) and _to_int(kv[key]) >= 1:
            cfg.max_block = _to_int(kv[key])
            break
    return cfg


def _raw_from_json(data: bytes, fname: str):
    try:
        doc = json.loads(_decode(data))
    except Exception as e:
        return {}, Config(), [Issue("error", fname, 0, f"อ่าน JSON ไม่ได้: {e}", "ตรวจเครื่องหมาย , และ \" ให้ครบ")]
    cfgd = doc.get("config", {}) or {}
    cfg = Config(
        days=int(cfgd.get("days", 5)), periods=int(cfgd.get("periods", 12)),
        break_after=list(cfgd.get("break_after", cfgd.get("break_periods", [5]))),
        start=str(cfgd.get("start", "08:00")), minutes=int(cfgd.get("minutes", 60)),
        period_times=list(cfgd["period_times"]) if cfgd.get("period_times") else None,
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
    ws.append(["periods", 12])
    ws.append(["start", "08:00"])
    ws.append(["minutes", 60])
    ws.append(["break_periods", "5"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def template_json() -> str:
    doc = {"config": {"days": 5, "periods": 12, "break_after": [5], "start": "08:00", "minutes": 60}}
    for t in TABLES:
        doc[t] = [dict(zip(TEMPLATE_HEADERS[t], r)) for r in TEMPLATE_EXAMPLE[t]]
    return json.dumps(doc, ensure_ascii=False, indent=2)
