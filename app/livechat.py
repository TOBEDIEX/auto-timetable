"""The live chat in the corner: one place to order any change of a college's timetable in plain Thai.

What the model may do is only PROPOSE commands (JSON). Every command is checked here against the real data, and everything the page shows
before the administrator presses the button comes from `simulate`: the same function that produces the change also produces the preview and
the what-if draft, so the card can never promise something else than what happens. Nothing in this module changes the live state.

Commands: every condition of conditions.py, plus
  data_edit         add / edit / delete a row of teachers, rooms, groups, subjects, sections, courses, register, teach (written into the college's files)
  block_move        move one block of the timetable
  teacher_leave     a teacher is away on one date: a substitute with the right to teach for each class, or the class is cancelled and owed
  remove_condition  take a condition away
  regenerate        make the whole timetable again
and the read-only ones, answered by code (never by the model): find_free, show_timetable, open_page, export_file.
"""
from __future__ import annotations

import copy
import difflib
import datetime as dt
import re
from typing import Callable, Optional

from . import assistant, conditions, editing, manage, plans, rules_th, sources, weeks
from .conditions import _strip_title, find_courses, find_group, find_room, find_teacher
from .loader import _fz
from .model import DAY_NAMES, Placement, Problem
from .privacy import Mask
from .verify import verify

CHANGES = ("data_edit", "block_move", "teacher_leave", "remove_condition", "regenerate")
READS = ("find_free", "show_timetable", "open_page", "export_file")
TABLES = ("teachers", "rooms", "groups", "subjects", "courses", "sections", "register", "teach")   # students are personal data: only on the data page
NOUN = {"teachers": "ครู", "rooms": "ห้อง", "groups": "กลุ่ม", "subjects": "วิชา", "courses": "รายการสอน", "sections": "ตอนเรียน",
        "register": "วิชาที่กลุ่มลงทะเบียน", "teach": "ครูที่สอนวิชา"}
PAGES = {"home": "หน้าแรก", "colleges": "วิทยาลัย", "upload": "อัปโหลด", "check": "ตรวจสอบ", "manage": "จัดการข้อมูล", "conditions": "เงื่อนไข",
         "generate": "จัดตาราง", "timetable": "ตารางสอน", "find": "ค้นหา", "report": "สรุปผล", "export": "ส่งออก", "manual": "คู่มือการใช้งาน", "admin": "ผู้ดูแลระบบ"}
MAX_COMMANDS = 20
TH = dt.timezone(dt.timedelta(hours=7))


class ChatError(Exception):
    """A command that cannot be done; the message is shown to the administrator (Thai). `choices` = answers the page offers as buttons."""

    def __init__(self, msg: str, choices: Optional[list] = None):
        super().__init__(msg)
        self.choices = choices or []


def today() -> dt.date:
    return dt.datetime.now(TH).date()


def th_date(d: dt.date) -> str:
    return f"{DAY_NAMES[d.weekday()] if d.weekday() < len(DAY_NAMES) else ''} {d.day}/{d.month}/{d.year + 543}".strip()


# ------------------------------------------------------------------ data: which row, which column
def _table(files: list, role: str) -> dict:
    t = next((x for x in manage.tables(files) if x["role"] == role), None)
    if role not in TABLES or t is None:
        raise ChatError(f"ข้อมูลชุดนี้ไม่มีตาราง{NOUN.get(role, '')}ให้แก้")
    return t


def _grid(files: list, t: dict) -> dict:
    name, data = files[t["idx"]]
    return {i: r for i, r in manage._data_rows(sources.read_grid(name, data, t["sheet"]), t["head"], len(t["columns"]))}


def _bare(s) -> str:
    return _fz(_strip_title(re.sub(r"^\s*(?:ห้อง|กลุ่ม|วิชา)(?:เรียน)?\s*", "", str(s or ""))))


def _match(items: list, ref) -> list:
    """items = [(anything, code, name)] -> those `ref` means: the exact code, else the exact name, else the names that contain it."""
    ref = str(ref or "").strip()
    if not ref:
        return []
    hits = [x for x in items if x[1].strip().lower() == ref.lower()]
    key = _bare(ref)
    hits = hits or [x for x in items if x[2].strip() == ref]
    hits = hits or [x for x in items if key and _bare(x[2]) == key]
    return hits or [x for x in items if len(key) >= 2 and key in _fz(x[2])]


def _own_name(t: dict) -> tuple:
    return next((c["i"] for c in t["columns"] if c["own"]), None), next((c["i"] for c in t["columns"] if c["name"]), None)


def _entities(files: list, role: str) -> list:
    t = _table(files, role)
    own, nm = _own_name(t)
    return [(i, r[own].strip(), r[nm].strip() if nm is not None else "") for i, r in _grid(files, t).items() if own is not None]


def _one(items: list, ref, noun: str) -> tuple:
    hits = _match(items, ref)
    if not hits:
        raise ChatError(f"ไม่พบ{noun} “{ref}” ในข้อมูล ตรวจตัวสะกดหรือใช้รหัสแทน")
    if len(hits) > 1:
        raise ChatError(f"“{ref}” ตรงกับ{noun} {len(hits)} รายการ หมายถึงรายการไหน", [f"{c} {n}".strip() for _i, c, n in hits[:6]])
    return hits[0]


def _column(t: dict, label: str) -> dict:
    k = _fz(label)
    cols = t["columns"]
    for test in (lambda c: k in (_fz(c["label"]), _fz(c["header"])), lambda c: c["name"] and k in ("ชื่อ", "name"), lambda c: c["own"] and k in ("รหัส", "code", "id"),
                 lambda c: bool(k) and (k in _fz(c["label"]) or _fz(re.sub(r"\(.*?\)", "", c["label"])) in k)):
        hits = [c for c in cols if test(c)]
        if len(hits) == 1:
            return hits[0]
    raise ChatError(f"ตาราง{NOUN[t['role']]}ไม่มีช่อง “{label}” ช่องที่แก้ได้คือ " + ", ".join(c["label"] for c in cols if not c["own"]))


def _value(files: list, col: dict, v) -> str:
    """The text that goes into the cell: a person / class / subject may be said by name, the file holds its code."""
    v = str("" if v is None else v).strip()
    if col["ref"] and v:
        return _one(_entities(files, col["ref"]), v, NOUN[col["ref"]])[1]
    if col.get("many") and v:
        return ";".join(_one(_entities(files, col["many"]), x, NOUN[col["many"]])[1] for x in re.split(r"[;,|]", v) if x.strip())
    if col["num"] and v:
        m = re.fullmatch(r"\D{0,12}(\d+(?:\.\d+)?)\D{0,12}", v)
        return m.group(1) if m else v
    return v


def _find_row(files: list, t: dict, a: dict) -> int:
    grid = _grid(files, t)
    own, nm = _own_name(t)
    if a.get("target") and own is not None:
        items = [(i, r[own].strip(), r[nm].strip() if nm is not None else "") for i, r in grid.items()]
        exact = [x for x in items if x[1].lower() == str(a["target"]).strip().lower()]
        if exact or not a.get("where"):
            return _one(items, a["target"], NOUN[t["role"]])[0]
    where = a.get("where") if isinstance(a.get("where"), dict) else {}
    want = []
    for kind, v in where.items():
        role = {"teacher": "teachers", "group": "groups", "subject": "subjects"}.get(kind)
        col = next((c for c in t["columns"] if role and role in (c["ref"], c.get("many"))), None)
        if col is None and kind == "subject":
            col = next((c for c in t["columns"] if c["name"]), None)
        if col is None:
            raise ChatError(f"ตาราง{NOUN[t['role']]}ระบุแถวด้วย {kind} ไม่ได้")
        want.append((col, _value(files, {**col, "many": None, "ref": col["ref"] or col.get("many")}, v)))
    if not want:
        raise ChatError(f"บอกด้วยว่าหมายถึง{NOUN[t['role']]}รายการไหน")
    hits = [i for i, r in grid.items() if all((v in [x.strip() for x in re.split(r"[;,|]", r[c["i"]])]) if (c["ref"] or c.get("many")) else _fz(v) in _fz(r[c["i"]]) for c, v in want)]
    if len(hits) != 1:
        raise ChatError(f"{'ไม่พบ' if not hits else f'พบ {len(hits)} '}รายการ{NOUN[t['role']]}ที่ตรงกับ " + " · ".join(v for _c, v in want) + ("" if not hits else " ระบุให้ชัดขึ้น เช่น บอกกลุ่มหรือรหัส"))
    return hits[0]


def _row_name(files: list, t: dict, r: list) -> str:
    own, nm = _own_name(t)
    if own is not None and (nm is not None or t["role"] not in ("sections", "courses")):
        noun, code, name = NOUN[t["role"]], r[own].strip(), r[nm].strip() if nm is not None else ""
        if name.startswith(noun):
            return name if code in name else f"{name} ({code})"
        return f"{noun} {code} {name}".strip()
    return NOUN[t["role"]] + " " + " · ".join(x for c in t["columns"] if (c["own"] or c["ref"]) and (x := r[c["i"]].strip()))


def _references(files: list, role: str, code: str, name: str) -> list:
    """Every row elsewhere that points at this one: [(table, row, column)]."""
    out = []
    for t in manage.tables(files):
        for c in t["columns"]:
            if role not in (c["ref"], c.get("many")):
                continue
            for i, r in _grid(files, t).items():
                vals = [x.strip() for x in re.split(r"[;,|]", r[c["i"]])] if c.get("many") else [r[c["i"]].strip()]
                if code in vals or (name and name in vals):
                    out.append((t, i, c, vals))
    return out


def edit_data(files: list, a: dict) -> tuple[list, dict]:
    """One checked add / edit / delete. Returns (the files after it, the command as shown on the card). Raises ChatError; changes nothing."""
    op, role = str(a.get("op", "")), str(a.get("table", ""))
    if op not in ("add", "edit", "delete"):
        raise ChatError("ต้องบอกว่าจะเพิ่ม แก้ หรือลบ")
    t = _table(files, role)
    cols, own, nm = t["columns"], *_own_name(t)
    raw = a.get("values") if isinstance(a.get("values"), dict) else {}
    vals = {}
    for k, v in raw.items():
        c = _column(t, k)
        vals[c["i"]] = _value(files, c, v)
    clean = {"action": "data_edit", "op": op, "table": role}
    label = {c["i"]: c["label"] for c in cols}
    also = []
    if op == "add":
        if own is not None and not vals.get(own):
            code = manage.next_code([c for _i, c, _n in _entities(files, role)])
            if not code:
                raise ChatError(f"บอก{label[own]}ของรายการใหม่ด้วย")
            vals[own] = code
        if nm is not None and role in ("teachers", "rooms", "groups", "subjects") and not vals.get(nm):
            raise ChatError(f"บอก{label[nm]}ด้วย")
        edits = _plan(files, t, {"op": "add", "values": vals})
        new = _apply(files, t, edits)
        row = [vals.get(i, "") for i in range(len(cols))]
        clean.update(values={label[i]: v for i, v in vals.items()}, text="เพิ่ม" + _row_name(files, t, row),
                     rows=[[label[i], "", v] for i, v in vals.items() if v])
        return new, clean
    i = _find_row(files, t, a)
    before = [str(x) for x in _grid(files, t)[i]]
    if a.get("before") and list(a["before"]) != before:
        raise ChatError("ข้อมูลแถวนี้ถูกแก้ไปแล้วหลังจากที่เสนอ สั่งใหม่อีกครั้ง")
    clean["before"] = before
    if own is not None:
        clean["target"] = before[own]
    else:
        clean["where"] = {k: before[c["i"]] for c in cols if c["ref"] for k in [{"teachers": "teacher", "groups": "group", "subjects": "subject"}[c["ref"]]]}
    name = _row_name(files, t, before)
    if op == "edit":
        if own is not None and own in vals and vals[own] != before[own]:
            raise ChatError(f"เปลี่ยน{label[own]}ไม่ได้ เพราะรายการอื่นอ้างถึงรหัสนี้อยู่ ให้แก้เฉพาะข้อมูลอื่น")
        vals.pop(own, None)
        if not vals:
            raise ChatError(f"บอกด้วยว่าจะแก้อะไรของ{name}")
        changed = {k: v for k, v in vals.items() if v != before[k]}
        if not changed:
            raise ChatError(f"{name} เป็นค่านี้อยู่แล้ว")
        full = {c["i"]: vals.get(c["i"], before[c["i"]]) for c in cols}
        bad = [c for c in cols if c["i"] not in changed]   # an old value the checker would refuse today must not block a change of another cell
        edits = _plan(files, t, {"op": "edit", "row": i, "values": full}, relax=[c["i"] for c in bad])
        clean.update(values={label[k]: v for k, v in changed.items()}, text=f"แก้{name}", rows=[[label[k], before[k], v] for k, v in changed.items()])
        new = _apply(files, t, edits)
        if nm is not None and nm in changed and before[nm]:   # cells elsewhere that hold the NAME (an advisor written as a name) follow the new name
            for rt, ri, c, many in _references(new, role, "\0", before[nm]):
                new = _apply(new, rt, {"set": [[ri, c["i"], ";".join(vals[nm] if x == before[nm] else x for x in many)]]})
                also.append(f"แก้ชื่อใน “{rt['title']}” ให้ตรงกัน")
            clean["also"] = list(dict.fromkeys(also))
        return new, clean
    refs = _references(files, role, before[own], before[nm] if nm is not None else "") if own is not None and role in ("teachers", "groups", "subjects") else []
    new = list(files)
    if refs:
        by_table: dict = {}
        for rt, ri, c, many in refs:
            e = by_table.setdefault(rt["key"], (rt, {"set": [], "delete": []}))[1]
            rest = [x for x in many if x not in (before[own], before[nm] if nm is not None else before[own])]
            if rt["role"] in ("register", "teach") or (c.get("many") and not rest) or (role != "teachers" and c["ref"]):
                e["delete"].append(ri)      # a row that says nothing without it
            else:
                e["set"].append([ri, c["i"], ";".join(rest)])   # an advisor, a class's teacher: the cell is emptied, the row stays
        for rt, e in by_table.values():
            e["delete"] = sorted(set(e["delete"]))
            e["set"] = [x for x in e["set"] if x[0] not in e["delete"]]
            if e["delete"]:
                also.append(f"ลบแถวที่อ้างถึงใน “{rt['title']}” {len(e['delete'])} แถว")
            if e["set"]:
                also.append(f"เอาออกจาก “{rt['title']}” {len(e['set'])} แถว")
        # the row itself may sit in the same file: rows are removed table by table, each table is another sheet or file, so row numbers stay valid
        for rt, e in by_table.values():
            new = _apply(new, rt, {k: v for k, v in e.items() if v})
    new = _apply(new, t, {"delete": [i]})
    clean.update(text=f"ลบ{name}", danger=True, also=also, rows=[[label[k], v, ""] for k, v in enumerate(before) if v])
    return new, clean


def _plan(files: list, t: dict, body: dict, relax: Optional[list] = None) -> dict:
    try:
        edits = manage.plan(files, {**body, "key": t["key"], "version": t["version"]})
    except sources.SourceError as e:
        if not relax:
            raise ChatError(str(e))
        old = _grid(files, t)[body["row"]]
        keep = {k: v for k, v in body["values"].items() if k not in relax}
        for k, v in keep.items():   # the changed cells alone, checked by the same rules
            c = t["columns"][k]
            if c["num"] and v and not re.fullmatch(r"\d+(\.\d+)?", v):
                raise ChatError(f"“{c['label']}” ต้องเป็นตัวเลข")
        edits = {"set": [[body["row"], k, v] for k, v in keep.items() if v != old[k]]}
    return edits


def _apply(files: list, t: dict, edits: dict) -> list:
    name, data = files[t["idx"]]
    try:
        new = sources.apply_edits(name, data, t["sheet"], edits)
    except sources.SourceError as e:
        raise ChatError(str(e))
    out = list(files)
    out[t["idx"]] = (name, new)
    return out


# ------------------------------------------------------------------ keep what still holds after the files were read again
def carry_over(old: Problem, prob: Problem, old_conds: list) -> tuple[list, list]:
    """Put the conditions and the chosen teachers back on freshly read data. Returns (conditions, texts of those that no longer fit)."""
    prob.defaults_off = list(old.defaults_off)
    conds: list = []
    lost: list = []
    for rec in old_conds:
        src = rec.get("src")
        if not src:
            if rec.get("action") != "groups_joint_common":   # a default: put back below
                lost.append(rec["text"])
            continue
        ok, _err = conditions.validate(prob, copy.deepcopy(src))
        if not ok:
            lost.append(rec["text"])
            continue
        recs, _skipped = conditions.apply_conditions(prob, [copy.deepcopy(src)], conds)
        if recs:
            recs[0]["id"] = rec["id"]
    conditions.default_conditions(prob, conds)
    for cid, c in prob.courses.items():
        o = old.courses.get(cid)
        if o is None:
            continue
        if c.candidates and o.teacher_id in c.candidates and o.teacher_id in prob.teachers:
            c.teacher_id, c.auto_teacher = o.teacher_id, o.auto_teacher
        if c.block_free and o.block_free and c.periods == o.periods:
            c.block, c.pieces = o.block, list(o.pieces)
    return conds, lost


def still_valid(old: Problem, prob: Problem, placements: list) -> list:
    """The blocks of the old timetable that are still right on the changed data (the rest must be placed again)."""
    keep = []
    for p in placements:
        o, c = old.courses.get(p.course_id), prob.courses.get(p.course_id)
        if o is None or c is None or (p.room_id and p.room_id not in prob.rooms) or c.teacher_id not in prob.teachers:
            continue
        if (o.periods, o.block, o.pieces, o.group_id) != (c.periods, c.block, c.pieces, c.group_id):
            continue
        keep.append(p)
    if verify(prob, keep)["conflicts"] <= verify(old, placements)["conflicts"] and all(_same_needs(old, prob, p) for p in keep):
        return keep
    k = 0
    while k < len(keep):   # one by one: a block that breaks a hard rule where it stands is taken out (with its joint partners)
        p = keep[k]
        try:
            _room, errs = editing.check_move(prob, keep, p, p.day, p.start, p.room_id)
        except (KeyError, IndexError):
            errs = ["?"]
        if errs:
            gone = {id(m) for m in editing._members(prob, keep, p)} | {id(p)}
            before = sum(1 for x in keep[:k] if id(x) in gone)
            keep = [x for x in keep if id(x) not in gone]
            k -= before
        else:
            k += 1
    return keep


def _same_needs(old: Problem, prob: Problem, p: Placement) -> bool:
    """Room kind and head-count of this block are what they were (so its room still fits without a new check)."""
    o, c = old.courses[p.course_id], prob.courses[p.course_id]
    r0, r1 = old.rooms.get(p.room_id), prob.rooms.get(p.room_id)
    g0, g1 = old.groups.get(o.group_id), prob.groups.get(c.group_id)
    return (o.room_type, o.head, r0 and (r0.type, r0.capacity), g0 and g0.need) == (c.room_type, c.head, r1 and (r1.type, r1.capacity), g1 and g1.need)


# ------------------------------------------------------------------ timetable commands
def _blocks(prob: Problem, placements: list, course_ids: set) -> list:
    seen, out = set(), []
    for p in sorted(placements, key=lambda p: (p.day, p.start)):
        if p.course_id not in course_ids or id(p) in seen:
            continue
        seen |= {id(m) for m in editing._members(prob, placements, p)}
        out.append(p)
    return out


def _span(cfg, day: int, start: int, length: int) -> str:
    return f"{DAY_NAMES[day]} คาบ {start + 1}" + (f"–{start + length}" if length > 1 else "") + f" ({cfg.time_of(start)}–{cfg.time_of(start + length)})"


def _day(v) -> int:
    d = conditions.day_index(v)
    if d is None:
        raise ChatError("บอกวันด้วย เช่น วันพุธ")
    return d


def move_block(prob: Problem, placements: list, a: dict) -> tuple[list, dict]:
    if not placements:
        raise ChatError("ยังไม่มีตารางให้ย้าย จัดตารางก่อน")
    cfg = prob.config
    if a.get("course_id"):
        pl = editing.find_unit(placements, str(a["course_id"]), int(a.get("index", 0)))
        if pl is None:
            raise ChatError("ไม่พบคาบนี้ในตารางแล้ว สั่งใหม่อีกครั้ง")
    else:
        cs = find_courses(prob, a.get("subject"), a.get("group") or None)
        if a.get("teacher"):
            t = find_teacher(prob, a["teacher"])
            cs = [c for c in cs if t and c.teacher_id == t.id]
        if not cs:
            raise ChatError(f"ไม่พบวิชา “{a.get('subject') or ''}”" + (f" ของกลุ่ม {a['group']}" if a.get("group") else "") + " ในตาราง")
        blocks = _blocks(prob, placements, {c.id for c in cs})
        if a.get("from_day"):
            fd = _day(a["from_day"])
            blocks = [b for b in blocks if b.day == fd]
        if not blocks:
            raise ChatError("ไม่พบคาบของวิชานี้ในวันที่บอก")
        if len(blocks) > 1:
            dest = f"ไปวัน{DAY_NAMES[_day(a.get('day'))]} คาบ {a.get('period')}"
            groups = {prob.courses[b.course_id].group_id for b in blocks}
            say = lambda b: (f"ย้ายวิชา{prob.courses[b.course_id].subject} กลุ่ม {prob.groups[prob.courses[b.course_id].group_id].name}"
                             + (f" จากวัน{DAY_NAMES[b.day]}" if len(blocks) > len(groups) else "") + " " + dest)
            raise ChatError(f"วิชานี้มี {len(blocks)} ช่วงในตาราง หมายถึงช่วงไหน", [say(b) for b in blocks[:8]])
        pl = blocks[0]
    c = prob.courses[pl.course_id]
    day = _day(a.get("day"))
    try:
        start = int(a.get("period")) - 1
    except (TypeError, ValueError):
        raise ChatError("บอกคาบที่จะย้ายไปด้วย เช่น คาบ 5")
    new, errs = editing.move(prob, placements, pl.course_id, pl.index, day, start, a.get("room_id") or None)
    g = prob.groups[c.group_id].name
    if errs:
        near = sorted(editing.options_for(prob, placements, pl), key=lambda o: (o[0] != day, abs(o[1] - start), o[0]))[:4]
        raise ChatError(f"ย้าย{c.subject} ({g}) ไปวัน{DAY_NAMES[day]} คาบ {start + 1} ไม่ได้: " + "; ".join(errs) + (" · เวลาที่ย้ายไปได้:" if near else ""),
                        [f"ย้ายวิชา{c.subject} กลุ่ม {g} จากวัน{DAY_NAMES[pl.day]} ไปวัน{DAY_NAMES[d]} คาบ {s + 1}" for d, s, _r in near])
    now = editing.find_unit(new, pl.course_id, pl.index)
    rname = lambda i: prob.rooms[i].name if i in prob.rooms else "–"
    rows = [["เวลา", _span(cfg, pl.day, pl.start, pl.length), _span(cfg, now.day, now.start, now.length)]]
    if now.room_id != pl.room_id:
        rows.append(["ห้อง", rname(pl.room_id), rname(now.room_id)])
    return new, {"action": "block_move", "course_id": pl.course_id, "index": pl.index, "day": DAY_NAMES[day], "period": start + 1,
                 "text": f"ย้าย {c.subject} ({g})", "rows": rows}


def plan_leave(prob: Problem, placements: list, items: list, a: dict) -> tuple[list, dict]:
    """Who stands in for each class of a teacher who is away on one date. Returns (the week changes, the command for the card)."""
    if not placements:
        raise ChatError("ยังไม่มีตาราง จึงยังหาครูสอนแทนไม่ได้ จัดตารางก่อน")
    t = find_teacher(prob, a.get("teacher"))
    if t is None:
        raise ChatError(f"ไม่พบครู “{a.get('teacher') or ''}” ในข้อมูล")
    try:
        d = dt.date.fromisoformat(str(a.get("date", ""))[:10])
        mon = weeks.monday_of(d.isoformat())
    except (ValueError, weeks.WeekError):
        raise ChatError("บอกวันที่ลาด้วย เช่น พรุ่งนี้ หรือ วันที่ 12/1")
    if d.weekday() >= prob.config.days:
        raise ChatError(f"{th_date(d)} ไม่มีเรียน")
    mine = [x for x in items if x["week"] == mon]
    cur, _rep = weeks.effective(prob, placements, mine)
    wp = weeks.week_problem(prob, mine)
    todo = [p for p in _blocks(wp, cur, {c.id for c in wp.courses.values() if c.teacher_id == t.id}) if p.day == d.weekday()]
    done, rows, added = [], [], list(items)
    for p in todo:
        c = wp.courses[p.course_id]
        what = f"คาบ {p.start + 1}" + (f"–{p.start + p.length}" if p.length > 1 else "") + f" {c.subject} ({wp.groups[c.group_id].name})"
        if weeks.SUB in p.course_id or p.index >= weeks.MAKEUP_BASE:
            rows.append([what, t.name, "แก้เองที่ตารางรายสัปดาห์ (คาบสอนแทนหรือคาบชดเชย)"])
            continue
        body, who = {"kind": "cancel", "week": mon, "course_id": p.course_id, "index": p.index, "note": "ครูลา"}, "ไม่มีครูที่มีสิทธิ์สอนว่าง: ยกเลิกคาบ และจดเป็นคาบค้างชดเชย"
        for cand in weeks.substitute_options(prob, placements, added, mon, p.course_id, p.index)["candidates"]:
            if cand["ok"] and cand["rights"]:
                body, who = {**body, "kind": "substitute", "teacher_id": cand["teacher_id"]}, f"{cand['name']} สอนแทน"
                break
        try:
            item = weeks.clean_item(prob, body, placements, added)
            weeks.add_change(prob, placements, added, item)
        except weeks.WeekError as e:
            rows.append([what, t.name, f"ทำอัตโนมัติไม่ได้: {e}"])
            continue
        added.append(item)
        done.append(item)
        rows.append([what, t.name, who])
    if not todo:
        raise ChatError(f"{t.name} ไม่มีคาบสอนใน{th_date(d)} ไม่ต้องแก้อะไร")
    return done, {"action": "teacher_leave", "teacher": t.id, "date": d.isoformat(), "text": f"{t.name} ลา {th_date(d)} ({len(todo)} ช่วง)", "rows": rows,
                  "plan": [[x["kind"], x["course_id"], x["index"], x.get("teacher_id", "")] for x in done]}


# ------------------------------------------------------------------ the one simulator
def _weekly_over(verdict: dict) -> list[str]:
    """The checker's lines about teachers over their weekly hours."""
    return [str(x) for c in verdict["checks"] if not c["ok"] for x in (c.get("details") or c.get("items") or []) if "คาบ/สัปดาห์ เกินเพดาน" in str(x)]


def simulate(state: dict, commands: list, ingest: Callable, edited: Optional[tuple] = None) -> dict:
    """Do the commands on a copy. `state`: problem, conditions, placements, files, week_items. `ingest(files)` reads files -> (problem, issues, report,
    findings) or raises. `edited` = (files, what was done): one change of the files already made by the data page. Returns everything the page needs to show and the caller needs to store. Raises ChatError on the first command that fails."""
    if edited:
        commands = []
    elif not commands or not isinstance(commands, list):
        raise ChatError("ไม่มีคำสั่งให้ทำ")
    if len(commands) > MAX_COMMANDS:
        raise ChatError(f"สั่งได้ครั้งละไม่เกิน {MAX_COMMANDS} ข้อ แบ่งสั่งเป็นรอบ")
    commands = [c for c in commands if isinstance(c, dict)]
    old: Problem = state["problem"]
    files, out, read = list(state["files"]), [], None
    data = [c for c in commands if c.get("action") == "data_edit"]
    for c in data:
        files, clean = edit_data(files, c)
        out.append(clean)
    if edited:
        files, data = list(edited[0]), [edited]
        out.append({"action": "data_edit", "text": edited[1]})
    lost: list = []
    over = False
    base = list(state["placements"])
    if data:
        read = ingest(files)
        prob = read[0]
        conds, lost = carry_over(old, prob, state["conditions"])
        placements = still_valid(old, prob, base)
        if placements:
            was, now = verify(old, base), verify(prob, placements)
            over = now["conflicts"] > was["conflicts"]   # no single block is wrong, but together they break a limit (a teacher's hours)
            told = set(_weekly_over(was))
            more = [x for x in _weekly_over(now) if x not in told]
            if more:   # moving periods cannot repair this one: say it before the button is pressed
                out[-1]["warn"] = " · ".join(more[:3]) + " ถ้าทำต่อจะมีคาบที่วางไม่ได้"
    else:
        prob, conds, placements = copy.deepcopy(old), copy.deepcopy(state["conditions"]), base
    loose = len(base) - len(placements)
    again, new_items, base_moves = loose > 0 or over, [], 0
    for c in commands:
        kind = c.get("action")
        if kind == "data_edit":
            continue
        if kind == "remove_condition":
            rec = next((x for x in conds if x["id"] == str(c.get("id", ""))), None)
            if rec is None:
                raise ChatError("ไม่พบเงื่อนไขที่จะยกเลิก")
            conditions.revert_condition(prob, rec)
            conds.remove(rec)
            if rec.get("action") == "groups_joint_common":
                off = "joint_other" if ":all:" in rec.get("key", "") else "joint_common"
                if off not in prob.defaults_off:
                    prob.defaults_off.append(off)
            again = True
            out.append({"action": kind, "id": rec["id"], "text": f"ยกเลิกเงื่อนไข: {rec['text']}"})
        elif kind == "block_move":
            placements, clean = move_block(prob, placements, c)
            base_moves += 1
            out.append(clean)
        elif kind == "teacher_leave":
            items, clean = plan_leave(prob, placements, state.get("week_items", []) + new_items, c)
            if c.get("plan") and [list(x) for x in c["plan"]] != clean["plan"]:
                raise ChatError("ตารางหรือครูว่างเปลี่ยนไปหลังจากที่เสนอ สั่งใหม่อีกครั้ง")
            new_items += items
            out.append(clean)
        elif kind == "regenerate":
            again = True
            out.append({"action": kind, "text": "จัดตารางใหม่ทั้งหมด (คาบเดิมอาจย้ายได้ทุกคาบ)", "fresh": True})
        else:
            clean, err = conditions.validate(prob, c)
            if not clean:
                raise ChatError(err or "ไม่รู้จักคำสั่งนี้")
            recs, _skipped = conditions.apply_conditions(prob, [clean], conds)
            if not recs:
                raise ChatError(clean["text"] + " มีอยู่แล้ว")
            again = True
            clean = {**clean, "text": clean["text"].replace("ครู ครู", "ครู").replace("ห้อง ห้อง", "ห้อง")}
            out.append({**clean, **({"warn": c["warn"]} if c.get("warn") else {})})
    if new_items and again:
        raise ChatError("การลาเป็นการแก้เฉพาะสัปดาห์ สั่งแยกจากการแก้ที่ต้องจัดตารางใหม่")
    want = lambda p: sum(c.periods for c in p.courses.values())
    miss0, miss = want(old) - sum(p.length for p in base), want(prob) - sum(p.length for p in placements)
    has = bool(base)
    return {"commands": out, "problem": prob, "conditions": conds, "placements": placements, "files": files if data else None, "read": read, "lost": lost,
            "week_items": new_items, "moves": base_moves, "loose": loose, "kept": len(placements), "blocks": len(base),
            "regenerate": has and (again or miss > max(0, miss0)), "fresh": any(c.get("fresh") for c in out), "demand": want(prob), "has_schedule": has}


# ------------------------------------------------------------------ questions answered by code
def _room_label(r) -> str:
    kind = KIND_TH.get(r.type, r.type)
    return r.name + (f" ({kind})" if kind and kind != "ทั่วไป" and kind not in r.name else "")


def find_free(prob: Problem, placements: list, a: dict) -> dict:
    cfg = prob.config
    day = _day(a.get("day"))
    if day >= cfg.days:
        raise ChatError("วันนั้นไม่มีเรียน")
    try:
        lo = int(a.get("from") or 1)
        hi = int(a.get("to") or (a.get("from") or cfg.periods))
    except (TypeError, ValueError):
        raise ChatError("บอกคาบเป็นตัวเลข")
    slots = {(day, p) for p in range(max(1, lo) - 1, min(cfg.periods, hi)) if not cfg.is_break(p)}
    if not slots:
        raise ChatError("ช่วงนั้นเป็นเวลาพัก")
    closed = slots & cfg.blocked
    slots -= closed
    note = f" (ไม่นับคาบ {', '.join(str(p + 1) for _d, p in sorted(closed))} ที่ปิดไม่ให้จัดเรียน)" if closed else ""
    if not slots:
        return {"text": f"วัน{DAY_NAMES[day]} คาบ {lo}" + (f"–{hi}" if hi > lo else "") + " ปิดไม่ให้จัดเรียนทั้งช่วง จึงใช้ห้องหรือนัดสอนในระบบไม่ได้", "list": []}
    busy = {}   # ("room" | "teacher", id) -> the asked slots it is taken in
    for p in placements:
        hit = slots & set(p.slots())
        if hit:
            for k in (("room", p.room_id), ("teacher", prob.courses[p.course_id].teacher_id)):
                busy.setdefault(k, set()).update(hit)

    def answer(noun, unit, items):   # items = [(shown name, slots it is not free in, id)]
        view = "teacher" if noun == "ครู" else "room"
        whole = [n for n, taken, _i in items if not slots & taken]
        spots = [{"view": view, "id": i} for _n, taken, i in items if (not slots & taken if whole or len(slots) == 1 else slots - taken)]
        more = {"spots": spots, "mark": {"day": day, "periods": sorted(p for _d, p in slots)}}   # the page opens these timetables with the free periods coloured
        if whole or len(slots) == 1:
            return {"text": f"{when} มี{noun}ว่าง {len(whole)} จาก {len(items)} {unit}{note}", "list": whole, **more}
        part = [f"{n}: ว่างคาบ " + ", ".join(str(q + 1) for _d, q in sorted(slots - taken)) for n, taken, _i in items if slots - taken]
        return {"text": f"{when} ไม่มี{noun}ที่ว่างตลอดช่วง" + (f" แต่ว่างบางคาบ {len(part)} {unit}" if part else "") + note, "list": part, **more}
    when = f"วัน{DAY_NAMES[day]} คาบ {lo}" + (f"–{hi}" if hi > lo else "")
    if a.get("what") == "teacher":
        return answer("ครู", "คน", [(t.name, busy.get(("teacher", t.id), set()) | t.unavailable, t.id) for t in prob.teachers.values()])
    kind = _fz(a.get("type") or "")
    rooms = [r for r in prob.rooms.values() if not kind or kind in _fz(r.type) or kind in _fz(r.name) or kind in _fz("ห้อง" + KIND_TH.get(r.type, ""))]
    return answer("ห้อง", "ห้อง", [(_room_label(r), busy.get(("room", r.id), set()) | r.unavailable, r.id) for r in rooms])


def _who(prob: Problem, a: dict) -> tuple[str, str, str]:
    """(view, id, name) of the teacher / group / room a question names."""
    for view, fn in (("teacher", find_teacher), ("group", find_group), ("room", find_room)):
        if a.get(view):
            x = fn(prob, a[view])
            if x is None:
                raise ChatError(f"ไม่พบ “{a[view]}” ในข้อมูล")
            return view, x.id, x.name
    raise ChatError("บอกชื่อครู กลุ่ม หรือห้องด้วย")


def show_timetable(prob: Problem, placements: list, a: dict) -> dict:
    view, xid, name = _who(prob, a)
    if not placements:
        raise ChatError("ยังไม่มีตาราง จัดตารางก่อน")
    want = _day(a["day"]) if a.get("day") else None
    pick = {"teacher": lambda p, c: c.teacher_id == xid, "group": lambda p, c: c.group_id == xid, "room": lambda p, c: p.room_id == xid}[view]
    mine = [p for p in placements if pick(p, prob.courses[p.course_id]) and (want is None or p.day == want)]
    lines, total = [], 0
    for p in _blocks(prob, mine, {p.course_id for p in mine}):
        c = prob.courses[p.course_id]
        total += p.length
        bits = [c.subject] + ([prob.groups[c.group_id].name] if view != "group" else []) + ([prob.teachers[c.teacher_id].name] if view != "teacher" and c.teacher_id in prob.teachers else []) \
            + ([prob.rooms[p.room_id].name] if view != "room" and p.room_id in prob.rooms else [])
        lines.append(f"{_span(prob.config, p.day, p.start, p.length)}: " + " · ".join(bits))
    when = f"วัน{DAY_NAMES[want]}" if want is not None else "สัปดาห์หนึ่ง"
    return {"text": f"{name} {when} มี {total} คาบ" if total else f"{name} {when} ไม่มีคาบ", "list": lines, "go": {"view": view, "id": xid}, "link": {"url": f"/api/export/pdf?view={view}&id={_q(xid)}", "label": "ดาวน์โหลด PDF"}}


def _q(s: str) -> str:
    from urllib.parse import quote
    return quote(str(s), safe="")


def read_only(prob: Problem, placements: list, a: dict) -> dict:
    kind = a.get("action")
    if kind == "find_free":
        return find_free(prob, placements, a)
    if kind == "show_timetable":
        return show_timetable(prob, placements, a)
    if kind == "open_page":
        page = str(a.get("page", ""))
        if page not in PAGES:
            raise ChatError("ไม่พบหน้านี้")
        return {"text": f"เปิดหน้า{PAGES[page]}ให้แล้ว", "open": page}
    if not placements:
        raise ChatError("ยังไม่มีตาราง จัดตารางก่อนจึงจะดาวน์โหลดได้")
    fmt = str(a.get("format") or "pdf").lower()
    if fmt in ("output", "official", "result", "csv"):
        f = {"official": ("official", "output.csv"), "sections": ("sections", "timetable_result.csv")}.get(prob.source_format, ("csv", "timetable.csv"))
        return {"text": f"ไฟล์ {f[1]} พร้อมแล้ว", "link": {"url": f"/api/export/{f[0]}", "label": f"ดาวน์โหลด {f[1]}"}}
    if fmt not in ("pdf", "xlsx"):
        raise ChatError("ส่งออกได้เป็น PDF, Excel หรือไฟล์ผลลัพธ์")
    if any(a.get(k) for k in ("teacher", "group", "room")):
        view, xid, name = _who(prob, a)
        return {"text": f"ตารางของ {name} พร้อมแล้ว", "link": {"url": f"/api/export/{fmt}?view={view}&id={_q(xid)}", "label": f"ดาวน์โหลด {fmt.upper()}"}}
    view = a.get("view") if a.get("view") in ("teacher", "group", "room") else "group"
    return {"text": f"ตารางของทุก{ {'teacher': 'ครู', 'group': 'กลุ่ม', 'room': 'ห้อง'}[view] }พร้อมแล้ว", "link": {"url": f"/api/export/{fmt}?view={view}", "label": f"ดาวน์โหลด {fmt.upper()}"}}


# ------------------------------------------------------------------ words -> commands, without a model
_LEAVE = r"(?:ขอ)?(?:ลาป่วย|ลากิจ|(?<!เว)(?<!ศา)ลา(?:(?![ก-ฮ])|(?=พรุ่ง|มะรืน|วัน|สัปดาห์|อาทิตย์|ทั้ง|ครึ่ง))|ลาวัน|ไม่มา|ไปราชการ|ไปอบรม|ป่วย)"
_MONTHS = ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."]
_MONTHS_FULL = ["มกราคม", "กุมภาพันธ์", "มีนาคม", "เมษายน", "พฤษภาคม", "มิถุนายน", "กรกฎาคม", "สิงหาคม", "กันยายน", "ตุลาคม", "พฤศจิกายน", "ธันวาคม"]


def parse_date(text: str, now: Optional[dt.date] = None) -> Optional[dt.date]:
    """One date said in Thai (วันนี้, พรุ่งนี้, วันจันทร์นี้, วันศุกร์หน้า, 12/1, 12 มกราคม). None when no single date is named."""
    now = now or today()
    if "มะรืน" in text:
        return now + dt.timedelta(days=2)
    if "พรุ่งนี้" in text:
        return now + dt.timedelta(days=1)
    if "วันนี้" in text:
        return now
    m = re.search(rules_th._DAY + r"\s*(นี้|หน้า|สัปดาห์หน้า|อาทิตย์หน้า|สัปดาห์นี้|อาทิตย์นี้)", text)
    if m:
        wd = rules_th._DAY_IDX[m.group(1)]
        if m.group(2) == "นี้":
            return now + dt.timedelta(days=(wd - now.weekday()) % 7)
        monday = now - dt.timedelta(days=now.weekday()) + dt.timedelta(days=0 if m.group(2).endswith("นี้") else 7)
        return monday + dt.timedelta(days=wd)
    day = month = year = None
    m = re.search(r"(?<![\d/])(\d{1,2})/(\d{1,2})(?:/(\d{4}|\d{2}))?(?![\d/])", text)
    if m and re.search(r"วันที่|" + _LEAVE, text):
        day, month, year = int(m.group(1)), int(m.group(2)), m.group(3)
    else:
        for i in range(12):
            m = re.search(r"(\d{1,2})\s*(?:" + re.escape(_MONTHS_FULL[i]) + "|" + re.escape(_MONTHS[i]) + r")\s*(\d{4})?", text)
            if m:
                day, month, year = int(m.group(1)), i + 1, m.group(2)
                break
    if day is None:
        m = re.search(r"วันที่\s*(\d{1,2})(?!\d)", text)
        if not m:
            return None
        day, month = int(m.group(1)), now.month
        if day < now.day:
            month = month % 12 + 1
    try:
        if year:
            y = int(year)
            y = y + 2500 - 543 if y < 100 else y - 543 if y > 2400 else y
            return dt.date(y, month, day)
        d = dt.date(now.year, month, day)
        return d if d >= now - dt.timedelta(days=60) else dt.date(now.year + 1, month, day)
    except ValueError:
        return None


_ROLE_WORD = {"ครู": "teachers", "อาจารย์": "teachers", "ห้อง": "rooms", "กลุ่ม": "groups", "วิชา": "subjects"}
_PAGE_WORD = [("จัดการข้อมูล", "manage"), ("เงื่อนไข", "conditions"), ("สรุป", "report"), ("รายงาน", "report"), ("ส่งออก", "export"), ("ค้นหา", "find"),
              ("คู่มือ", "manual"), ("ผู้ดูแล", "admin"), ("วิทยาลัย", "colleges"), ("อัปโหลด", "upload"), ("ตรวจสอบ", "check"), ("หน้าแรก", "home"), ("ตาราง", "timetable")]


_KIND_SAID = {"computer_lab": r"ห้อง\s*คอม", "electrical_lab": r"ห้อง\s*(?:ไฟฟ้า|ช่างไฟ|ปฏิบัติการไฟฟ้า)", "lecture": r"ห้อง\s*(?:ทฤษฎี|เรียนทฤษฎี|บรรยาย(?!รวม))", "hall": r"ห้อง\s*(?:ประชุม|บรรยายรวม)|หอประชุม"}
KIND_TH = {"computer_lab": "คอมพิวเตอร์", "electrical_lab": "ปฏิบัติการไฟฟ้า", "lecture": "ทฤษฎี", "hall": "บรรยายรวม"}   # the codes of the sections workbook


def _put_name(text: str, first: str, full: str) -> str:
    text = re.sub(r"\s*(?:ครู|อาจารย์|อ\.|พี่|คุณ)?\s*" + re.escape(first), lambda _m: f" ครู{full} ", text, count=1)
    return re.sub(r"\s+", " ", text).strip()


def _known_words(prob: Problem, text: str) -> str:
    """The names as the data has them: teachers by first name, rooms by their everyday name ("ห้องคอม 3")."""
    text = _full_names(prob, text)
    if not rules_th.find_rooms(prob, text):
        for kind, rx in _KIND_SAID.items():
            m = re.search(rx + r"[ก-๙]*\s*(\d+)", text)
            if not m:
                continue
            hits = [r for r in prob.rooms.values() if r.type == kind and (re.findall(r"\d+", r.name) or re.findall(r"\d+", str(r.id)) or [""])[-1].lstrip("0") == m.group(1).lstrip("0")]
            if len(hits) == 1:
                return re.sub(r"\s+", " ", text[:m.start()] + f"ห้อง {hits[0].id} " + text[m.end():]).strip()
    return text


def _full_names(prob: Problem, text: str) -> str:
    """"สมชาย ลาพรุ่งนี้" -> the teacher's name as the data has it, when that first name belongs to one teacher only."""
    first: dict = {}
    for t in prob.teachers.values():
        bare = _strip_title(t.name).split()
        if bare and len(bare[0]) >= 3:
            first.setdefault(bare[0], []).append(t)
    for n in sorted(first, key=len, reverse=True):
        if len(first[n]) != 1:   # a shared first name says nothing, a full name does
            for t in first[n]:
                bare, core = _strip_title(t.name), rules_th._title_free(t.name)
                if " " in bare and bare in text and "ครู" + core not in text:
                    text = re.sub(r"\s*(?:ครู|อาจารย์|อ\.|พี่|คุณ)?\s*" + re.escape(bare), lambda _m: " ครู" + core + " ", text, count=1)
                    text = re.sub(r"\s+", " ", text).strip()
            continue
        core = rules_th._title_free(first[n][0].name)   # the rules find a teacher as "ครู" + this
        bare = _strip_title(first[n][0].name)
        for said in (core, bare, n):
            if said in text:
                text = re.sub(r"\s*(?:ครู|อาจารย์|อ\.|พี่|คุณ)?\s*" + re.escape(said), lambda _m: " ครู" + core + " ", text, count=1)
                text = re.sub(r"\s+", " ", text).strip()
                break
    return text


def _same_first_name(prob: Problem, text: str) -> Optional[tuple]:
    """(the first name, the full names) when the text names a teacher by a first name that several teachers share."""
    by: dict = {}
    for t in prob.teachers.values():
        bare = _strip_title(t.name)
        if len(bare.split()) > 1:
            by.setdefault(bare.split()[0], []).append(bare)
    return next(((n, full) for n, full in by.items() if len(full) > 1 and len(n) >= 3 and n in text and not any(f in text for f in full)), None)


def parse_command(prob: Problem, files: list, conds: list, text: str, now: Optional[dt.date] = None) -> Optional[dict]:
    """The plain, unmistakable orders read by rules. {"actions": [...], "what_if"?} or {"ask", "choices"}; None = not one of them."""
    s = re.sub(r"\s+", " ", text).strip()
    s = re.sub(r"\s*(?:ให้หน่อย|ให้ที|หน่อย|ด้วย|ครับ|ค่ะ|คะ|นะ|ที)+\s*$", "", s).strip()
    m = re.match(r"(?:ถ้า|สมมติ(?:ว่า)?|ลองดูว่า)\s*(.+?)\s*(?:จะ)?(?:เป็นยังไง|เป็นอย่างไร|เกิดอะไรขึ้น|กระทบอะไร(?:บ้าง)?|ได้ไหม|ไหวไหม)\??$", s)
    if m:
        inner = parse_command(prob, files, conds, m.group(1), now)
        if inner is None:
            acts, _q2, _s = rules_th.parse_ex(prob, _known_words(prob, m.group(1)))
            inner = {"actions": acts} if acts else None
        return {**inner, "what_if": True} if inner else None
    parts = [p.strip() for p in re.split(_NEXT_ORDER, s) if p.strip()]
    if len(parts) > 1:
        got = [parse_command(prob, files, conds, p, now) for p in parts]
        if any(g and g.get("actions") and g["actions"][0].get("action") in CHANGES for g in got):   # (several plain conditions are read together by the older rules)
            acts: list = []
            for p, g in zip(parts, got):
                more = (g or {}).get("actions") or ([] if g else rules_th.parse_ex(prob, _known_words(prob, p))[0])
                if not more or any(x.get("action") in READS for x in more):
                    return g if g and g.get("ask") else {"ask": f"อ่านส่วนนี้ไม่ออก: “{p}” ลองสั่งทีละเรื่อง", "choices": [x for x in parts if x != p][:3]}
                acts += more
            return {"actions": acts}
    if re.search(r"(?:ลบ|เปลี่ยน|แก้|รีเซ็ต|ตั้ง).*(?:วิทยาลัย|รหัสผ่าน|บัญชีผู้ใช้|password)", s, re.I):
        return {"ask": "แชทนี้ลบวิทยาลัย หรือแก้บัญชีและรหัสผ่านไม่ได้ ทำได้ที่หน้า วิทยาลัย และหน้าตั้งค่าของผู้ดูแลระบบ"}
    if re.fullmatch(r"(?:ช่วย)?(?:จัดตาราง(?:สอน)?ใหม่|จัดใหม่(?:ทั้งหมด)?)", s):
        return {"actions": [{"action": "regenerate"}]}
    if re.fullmatch(r"(?:ช่วย)?(?:ย้อนกลับ|เลิกทำ|undo|เอาคืน|ยกเลิก(?:คำสั่ง)?ล่าสุด)", s, re.I):
        return {"undo": True}
    m = re.match(r"(?:เปิด|ไป(?:ที่)?)\s*(?:หน้า)\s*(.+)$", s)
    if m:
        page = next((p for w, p in _PAGE_WORD if w in m.group(1)), None)
        return {"actions": [{"action": "open_page", "page": page}]} if page else None
    m = re.match(r"(?:เปลี่ยน|แก้)(?:ไข)?\s*ชื่อ\s*(ครู|อาจารย์|ห้อง|กลุ่ม|วิชา)(?:เรียน)?\s*(.+?)\s*(?:เป็น|->|→)\s*(.+)$", s)
    if m:
        return {"actions": [{"action": "data_edit", "op": "edit", "table": _ROLE_WORD[m.group(1)], "target": m.group(2), "values": {"ชื่อ": m.group(3)}}]}
    m = re.match(r"(?:เปลี่ยน|แก้|ปรับ)(?:ไข)?\s*(.+?)\s*(?:ของ)?\s*(ครู|อาจารย์|ห้อง|กลุ่ม|วิชา)(?:เรียน)?\s*(.+?)\s*(?:เป็น|->|→)\s*(.+)$", s)
    if m:
        role = _ROLE_WORD[m.group(2)]
        try:
            _column(_table(files, role), m.group(1))
            return {"actions": [{"action": "data_edit", "op": "edit", "table": role, "target": m.group(3), "values": {m.group(1): m.group(4)}}]}
        except ChatError:
            pass
    m = re.match(r"ลบ\s*(ครู|อาจารย์|ห้อง|กลุ่ม|วิชา|ข้อมูล)(?:เรียน)?\s*(?:ทุก|ทั้งหมด)", s)
    if m:
        return {"ask": f"แชทนี้ไม่ลบ{m.group(1)}ทั้งหมดในคำสั่งเดียว บอกชื่อหรือรหัสที่จะลบทีละรายการได้", "need": True}
    m = re.match(r"(?:ช่วย)?(?:เปลี่ยน|แก้|ปรับ|เพิ่ม|ลด|ขยาย)(?:ไข)?\s*(?:ความจุ|จำนวนที่นั่ง|ที่นั่ง)\s*(?:ของ)?\s*(ห้อง(?:เรียน)?.*)?$", s)
    if m and not re.search(r"\d+\s*(?:คน|ที่|$)", s.split("เป็น")[-1] if "เป็น" in s else ""):
        rs = rules_th.find_rooms(prob, s)
        return {"ask": f"ให้{prob.rooms[rs[0][0]].name} จุกี่คนครับ เช่น แก้ความจุห้อง {rs[0][0]} เป็น 35" if len(rs) == 1 else "ห้องไหน และให้จุกี่คนครับ เช่น แก้ความจุห้อง " + next(iter(prob.rooms), "LR01") + " เป็น 35", "need": True}
    m = re.match(r"ลบ\s*(ครู|อาจารย์|ห้อง|กลุ่ม|วิชา)(?:เรียน)?\s*(.+)$", s)
    if m:
        return {"actions": [{"action": "data_edit", "op": "delete", "table": _ROLE_WORD[m.group(1)], "target": m.group(2)}]}
    m = re.match(r"เพิ่ม\s*(ครู|อาจารย์|ห้อง)(?:เรียน)?(?:ใหม่)?\s*(?:ชื่อ)?\s*(.+)$", s)
    if m:
        role, rest, vals = _ROLE_WORD[m.group(1)], m.group(2), {}
        c = re.search(r"รหัส\s*(\S+)", rest)
        if c:
            vals["รหัส"], rest = c.group(1), rest.replace(c.group(0), " ")
        c = re.search(r"(?:ความ)?จุ\s*(\d+)\s*(?:คน|ที่นั่ง)?", rest)
        if c and role == "rooms":
            vals["ความจุ"], rest = c.group(1), rest.replace(c.group(0), " ")
        c = re.search(r"\s*แผนก(?:วิชา)?\s*(.+)$", rest)
        if c and role == "teachers":
            rest = rest[:c.start()]
            try:
                _column(_table(files, role), "แผนก")
                vals["แผนก"] = c.group(1).strip()
            except ChatError:
                pass
        name = re.sub(r"\s+", " ", rest).strip()
        if name:
            vals["ชื่อ"] = ("ห้อง " + name) if role == "rooms" and re.fullmatch(r"[\w./-]+", name) and any(n.startswith("ห้อง") for _i, _c, n in _entities(files, role)) else name
            return {"actions": [{"action": "data_edit", "op": "add", "table": role, "values": vals}]}
    same = _same_first_name(prob, s)
    if same:
        return {"ask": f"มีครูชื่อ {same[0]} {len(same[1])} คน หมายถึงคนไหนครับ", "choices": [_put_name(s, same[0], n) for n in same[1][:6]]}
    s = _known_words(prob, s)   # from here on: orders about the timetable (above, a name may be a new value)
    if re.search(r"ห้อง", s) and re.search(rules_th.KW_CLOSE, s) and not re.search(r"ทุกห้อง|ห้องไหน", s) and not rules_th.find_rooms(prob, s) and not rules_th.find_subjects(prob, s):
        return {"ask": "หมายถึงห้องไหนครับ ไม่พบชื่อห้องนี้ในข้อมูล", "choices": [re.sub(r"ห้อง\S*(?:\s*\d+)?", lambda _m, r=r: f"ห้อง {r.id} ", s, count=1).strip() for r in list(prob.rooms.values())[:8]]}
    m = re.search(r"^(?:ครู|อาจารย์)\s*([ก-๙]{3,}?(?:\s[ก-๙]{2,}?)?)\s*(?:ไม่ว่าง|ลา(?=พรุ่ง|วัน|\s|$))", s)
    if m and not rules_th.find_teachers(prob, s) and not re.search(r"ทุกคน|แผนก|ประจำ|พิเศษ|หัวหน้า|ที่ปรึกษา|คนไหน|ใคร", s):
        return {"ask": f"ไม่พบครู “{m.group(1)}” ในข้อมูล ตรวจตัวสะกดหรือใช้รหัสครูแทน"}
    m = re.search(r"(ห้อง|ครู)(.*?)(?:ไหน|ใคร|คนไหน)?\s*(?:ที่)?ว่าง(?:บ้าง|มั้ย|ไหม)?|(?:หา|มี)(ห้อง|ครู)(?:ที่)?ว่าง", s)
    if m and not re.search(r"ไม่ว่าง", s) and re.search(r"ไหน|ใคร|หา|บ้าง|ไหม|มั้ย|มี", s) and not rules_th.find_teachers(prob, s):
        days = rules_th.parse_days(s)
        if not days or days == ["ทุกวัน"]:
            d = parse_date(s, now)
            if d is None or d.weekday() >= prob.config.days:
                return {"ask": "ดูวันไหนครับ", "choices": [f"{s} วัน{DAY_NAMES[i]}" for i in range(prob.config.days)]}
            days = [DAY_NAMES[d.weekday()]]
        per = rules_th.parse_periods(s, prob.config) or {"from": 1, "to": prob.config.periods}
        kind = next((r.type for r in prob.rooms.values() if r.type and r.type != "ทั่วไป" and (r.type in s or re.search(_KIND_SAID.get(r.type, r"(?!)"), s))), "") \
            or next((w for w in ("คอม", "แล็บ", "ปฏิบัติการ", "บรรยาย", "ทฤษฎี", "ประชุม", "สนาม") if "ห้อง" + w in s.replace(" ", "")), "")
        return {"actions": [{"action": "find_free", "what": "teacher" if (m.group(1) or m.group(3)) == "ครู" else "room", "day": days[0], **per, "type": kind}]}
    if re.search(_LEAVE, s):
        ts = rules_th.find_teachers(prob, s)
        if len(ts) == 1:
            d, t = parse_date(s, now), prob.teachers[ts[0][0]]
            if d is not None:
                return {"actions": [{"action": "teacher_leave", "teacher": t.id, "date": d.isoformat()}]}
            days = rules_th.parse_days(s)
            if days and days != ["ทุกวัน"] and len(days) == 1 and not rules_th.parse_periods(s, prob.config):
                return {"ask": f"{t.name} ลาวัน{days[0]} เฉพาะสัปดาห์นี้ หรือไม่ว่างทุกสัปดาห์ครับ",
                        "choices": [f"{t.name} ลาวัน{days[0]}นี้", f"{t.name} ลาวัน{days[0]}หน้า", f"{t.name} ไม่ว่างวัน{days[0]}"]}
    m = re.match(r"ย้าย\s*(?:วิชา)?\s*(.+?)\s*ไป(?:เรียน)?(?:ที่)?\s*(.+)$", s)
    if m:
        subs = rules_th.find_subjects(prob, m.group(1))
        dest = m.group(2)
        days, per = rules_th.parse_days(dest), rules_th.parse_periods(dest, prob.config)
        if len(subs) == 1 and days and days != ["ทุกวัน"]:
            g = [x[0] for x in rules_th.find_groups(prob, m.group(1))] or rules_th.find_groups_short(prob, m.group(1))
            if not per:
                return {"ask": f"ย้ายไปวัน{days[0]} เริ่มคาบไหนครับ", "choices": [f"{s} คาบ {p + 1}" for p in range(prob.config.periods) if not prob.config.is_break(p)][:9]}
            frm = rules_th.parse_days(m.group(1))
            return {"actions": [{"action": "block_move", "subject": subs[0][0], **({"group": g[0]} if len(g) == 1 else {}), "day": days[0], "period": per["from"],
                                 **({"from_day": frm[0]} if frm else {})}]}
    if re.search(r"ตาราง|สอนอะไร|สอนกี่คาบ|เรียนอะไร|กี่คาบ|มีสอน", s) and not re.search(r"จัดตาราง|เปลี่ยน|ไม่เกิน|อย่างน้อย|ห้าม|ปิด|ทำไม", s):
        who = {}
        ts = rules_th.find_teachers(prob, s)
        gs = [x[0] for x in rules_th.find_groups(prob, s)] or rules_th.find_groups_short(prob, s)
        rs = rules_th.find_rooms(prob, s)
        if len(ts) == 1:
            who = {"teacher": ts[0][0]}
        elif len(gs) == 1:
            who = {"group": gs[0]}
        elif len(rs) == 1:
            who = {"room": rs[0][0]}
        if who:
            fmt = "pdf" if re.search(r"pdf", s, re.I) else "xlsx" if re.search(r"excel|เอ็กเซล|xlsx", s, re.I) else ""
            if fmt:
                return {"actions": [{"action": "export_file", "format": fmt, **who}]}
            days = rules_th.parse_days(s)
            return {"actions": [{"action": "show_timetable", **who, **({"day": days[0]} if days and days != ["ทุกวัน"] else {})}]}
    if re.search(r"output\.csv|ไฟล์ส่งกรรมการ|ไฟล์ผลลัพธ์", s):
        return {"actions": [{"action": "export_file", "format": "output"}]}
    m = re.match(r"(?:ยกเลิก|ลบ|เอา)\s*เงื่อนไข\s*(.+?)(?:ออก)?$", s)
    if m:
        key = _fz(m.group(1))
        n = re.fullmatch(r"(?:ข้อ(?:ที่)?)?(\d+)", key)
        hits = [conds[int(n.group(1)) - 1]] if n and 0 < int(n.group(1)) <= len(conds) else [c for c in conds if key and key in _fz(c["text"])]
        if len(hits) == 1:
            return {"actions": [{"action": "remove_condition", "id": hits[0]["id"]}]}
        if conds:
            return {"ask": "ยกเลิกข้อไหนครับ", "choices": [f"ยกเลิกเงื่อนไขข้อ {i + 1}" for i in range(min(len(conds), 8))], "list": [f"{i + 1}. {c['text']}" for i, c in enumerate(conds[:8])]}
    return None


# ------------------------------------------------------------------ words -> commands, with a model
LIVE_SYSTEM = """You are the assistant of a Thai college timetable system, talking with its administrator in Thai.
Reply with ONLY one JSON object:
{"type":"ask","text":"<one short Thai question>"}   ambiguous or incomplete request
{"type":"propose","text":"<Thai: what will be done>","actions":[...],"what_if":true|false}   sure what is meant; EVERY request in the message gets its own action
{"type":"answer","text":"<Thai>"}   a question answered from the facts below only; not a request the system can do: say so plainly
You only propose: the code checks everything and the user confirms. Name people, rooms, groups and subjects by id when listed below, otherwise exactly as
typed (the code finds them or asks). Never invent a name or a value: when one is missing (which room? what number?) ask for it. "days" = full Thai day names or ["ทุกวัน"]; from/to = period numbers (table below),
omitted for a whole day; ช่วงเช้า = periods before lunch, ช่วงบ่าย = after it. Lunch is always free.
DATA
 {"action":"data_edit","op":"add|edit|delete","table":"<table>","target":"<code or name>","values":{"<column>":"<value>"}}
   only the columns the user asked to change; a name holds only the name, never the rest of the sentence; add: no target; the system makes the code, never ask for one.
   Tables whose rows have no code (register, teach): "where":{"teacher":"..","subject":"..","group":".."} instead of target.
TIMETABLE
 {"action":"block_move","subject":"..","group":"..?","from_day":"..?","day":"พุธ","period":5}   ย้ายวิชา/คาบ
 {"action":"teacher_leave","teacher":"..","date":"YYYY-MM-DD"}   away on ONE date (พรุ่งนี้, วันจันทร์นี้); the system finds the lessons and substitutes: ask nothing more
 {"action":"regenerate"}
CONDITIONS (strict: ไม่ว่าง ห้าม ต้อง ปิด)
 {"action":"teacher_unavailable","teacher":"..","days":[..],"from":n,"to":n}   every week
 {"action":"room_unavailable","room":"..","days":[..],"from":n,"to":n}   ปิดห้อง
 {"action":"group_unavailable","group":"..","days":[..],"from":n,"to":n}
 {"action":"block_time","days":[..],"from":n,"to":n}   the WHOLE college, only when no room, teacher or group is named
 {"action":"subject_forbid","subject":"..","group":"..","days":[..],"from":n,"to":n}   {"action":"subject_pin","subject":"..","group":"..","day":"ศุกร์","period":3}
 {"action":"subject_periods","subject":"..","group":"..?","value":n}   {"action":"subject_joint","subject":"..","groups":[..]}
 {"action":"subject_type","subject":"..","room_type":".."}   {"action":"room_type","rooms":[..],"type":".."}   {"action":"subject_advisor_only","subject":".."}
 {"action":"teacher_max_per_day","teacher":"..","value":n}   {"action":"teacher_hours","who":W,"min":n,"max":n} per week   {"action":"teacher_every_day","who":W}
 {"action":"teacher_replace","from_teacher":"..","to_teacher":"..","subject":"..?","group":"..?"}
 {"action":"teacher_role","teachers":[..],"role":"หัวหน้า","dept":"..?"}   {"action":"group_advisor","group":"..","teachers":[..]}
 {"action":"group_practice_limit","days":[..],"limit":n}   {"action":"remove_condition","id":"<id of a condition below>"}
 W = {"teacher":".."} | {"role":".."} | {"dept":".."} | {"all":true}
WISHES (ถ้าเป็นไปได้, ควร; never turned into a strict one)
 {"action":"teacher_avoid","who":W,"days":[..],"from":n,"to":n}   {"action":"soft_end","time":"17:00"}   {"action":"teachers_even","who":W}   {"action":"subject_same_teacher"}
LOOK (type "propose"; never answer these from memory)
 {"action":"find_free","what":"room|teacher","day":"พุธ","from":n,"to":n,"type":"<kind of room>?"}
 {"action":"show_timetable","teacher|group|room":"..","day":"..?"}   {"action":"open_page","page":"PAGELIST"}
 {"action":"export_file","format":"pdf|xlsx|output","teacher|group|room":"..?"}
"ถ้า ... จะเป็นยังไง / เกิดอะไรขึ้น" = propose with the actions and "what_if":true. Clashes, breaks and overlaps are always prevented already.
Not possible here (type "answer", name the page): deleting a college, user accounts, passwords, system settings, student data."""

_ABOUT_RESULTS = r"ผล|ครบ|ทำไม|ชน|วางไม่|ไม่ได้วาง|เหลือ|สรุป|คะแนน|สาเหตุ|ดีขึ้น|เลิก(?:กี่|ช้า)"


def _names_said(items: list, said: str, few: int) -> str:
    """items = [(id, name, note)] -> all of them when few, otherwise those the user's words may mean. A short prompt keeps free tiers usable."""
    show = lambda xs: ", ".join(f"{i}={n}" + (f" [{k}]" if k else "") for i, n, k in xs)
    if len(items) <= few:
        return show(items)
    fz = _fz(said)

    def hit(i, n):
        if _fz(i) in fz:
            return True
        words = [w for w in re.split(r"[\s()]+", _strip_title(n)) if len(_fz(w)) >= 3]
        if any(_fz(w) in fz for w in words):
            return True
        m = difflib.SequenceMatcher(None, _fz(n), fz, autojunk=False).find_longest_match()
        return m.size >= 7
    got = [x for x in items if hit(x[0], x[1])][:25]
    return (show(got) if got else "(none of the names is in the message)") + f" ({len(items)} in total, use the name as typed for others)"


def _slim_context(prob: Problem, texts: list, facts) -> str:
    said = " ".join(texts)
    subjects: dict = {}
    for c in prob.courses.values():
        subjects.setdefault(c.subject, (c.code or c.id, c.subject, c.room_type if c.room_type != "ทั่วไป" else ""))
    kinds = sorted({r.type for r in prob.rooms.values() if r.type and r.type != "ทั่วไป"})
    depts = sorted({t.dept for t in prob.teachers.values() if t.dept})
    lines = [assistant._schedule_hint(prob),
             "Teachers: " + _names_said([(t.id, t.name, "") for t in prob.teachers.values()], said, 8),
             *(["Departments: " + ", ".join(depts[:20])] if depts and "แผนก" in said else []),
             "Groups: " + _names_said([(g.id, g.name, "") for g in prob.groups.values()], said, 8),
             "Rooms: " + _names_said([(r.id, r.name, r.type if r.type != "ทั่วไป" else "") for r in prob.rooms.values()], said, 10),
             *(["Kinds of room: " + ", ".join(kinds)] if kinds else []),
             "Subjects: " + _names_said(list(subjects.values()), said, 8)]
    if facts and re.search(_ABOUT_RESULTS, texts[-1] if texts else ""):
        lines.append("Latest results (facts):\n" + "\n".join(facts))
    return "\n".join(lines)


def _live_context(prob: Problem, files: list, conds: list, has_schedule: bool) -> str:
    lines = [f"Today is {today().isoformat()} (วัน{DAY_NAMES[today().weekday()] if today().weekday() < len(DAY_NAMES) else ''}).", "Tables:"]
    for t in manage.tables(files):
        if t["role"] in TABLES:
            lines.append(f" {t['role']} ({NOUN[t['role']]}): " + ", ".join(c["label"] + (" [code]" if c["own"] else "") for c in t["columns"]))
    if conds:
        lines.append("Conditions now set: " + "; ".join(f"{c['id']}={c['text']}" for c in conds[:30]))
    lines.append("There is a timetable." if has_schedule else "There is no timetable yet: block_move, teacher_leave, show_timetable and export_file are not possible.")
    return "\n".join(lines)


_ORDER = r"(?:ช่วย|ให้)?\s*(?:ปิด|ลบ|เพิ่ม|ย้าย|เปลี่ยน|แก้|ปรับ|ตั้ง|ล็อก|จัด|ยกเลิก|ห้าม|ครู|อาจารย์|ห้อง|วิชา|กลุ่ม)"
_NEXT_ORDER = r"\s*(?:แล้วก็|แล้ว|จากนั้น(?:ก็)?|พร้อมกับ|พร้อมทั้ง|\sและ|[,;])\s*(?=" + _ORDER + ")"


def _new_names(texts: list) -> list:
    """Names of people the user is just typing in (not yet in the data): hidden from the outside model like the known ones."""
    out = []
    for s in texts:
        for rx in (r"ชื่อ\s*(?:ครู|อาจารย์).*?(?:เป็น|->|→)\s*([^\d\n]+)", r"เพิ่ม\s*(?:ครู|อาจารย์)(?:ใหม่)?\s*(?:ชื่อ)?\s*([^\d\n]+?)(?=\s*(?:รหัส|สอน|แผนก|สูงสุด|ไม่เกิน|และ|$))",
                   r"((?:นาย|นางสาว|นาง|น\.ส\.)\s*[ก-๙]{2,}\s+[ก-๙]{2,})"):
            for m in re.finditer(rx, s, re.M):
                n = re.split(_NEXT_ORDER, m.group(1))[0]
                n = re.split(r"\s+(?:แล้ว|และ|รหัส|สอน|แผนก|สูงสุด|ไม่เกิน|ห้อง|ปิด)|[,;]", n)[0]
                n = re.sub(r"\s*(?:ให้หน่อย|หน่อย|ด้วย|ครับ|ค่ะ|คะ|นะ)+\s*$", "", n).strip()
                if len(n) >= 3:
                    out.append(n)
    return list(dict.fromkeys(out))


class LiveMask(Mask):
    def __init__(self, prob, texts):
        super().__init__(prob)
        known = {n for n, _c in self.alias}
        for i, n in enumerate(x for x in _new_names(texts) if x not in known):
            code = f"ครูN{i + 1:03d}"
            self.back[code] = n
            self.alias.append((n, code))
        self.alias.sort(key=lambda kv: -len(kv[0]))


def _grounded(a: dict, blob: str) -> str:
    """A value that goes into the files must have been said by the user (the model may not make one up). '' = fine."""
    said = _fz(blob)
    for k, v in (a.get("values") or {}).items() if isinstance(a.get("values"), dict) else []:
        v = str("" if v is None else v).strip()
        if re.search(_NEXT_ORDER, v):
            return f"ค่า “{v}” ({k}) มีคำสั่งอื่นติดมาด้วย"
        if v and _fz(v) not in said and _bare(v) not in said:
            return f"ค่า “{v}” ({k}) ไม่ได้อยู่ในข้อความที่พิมพ์มา ระบบจึงไม่ใส่ให้เอง พิมพ์ค่าที่ต้องการให้ชัด"
    return ""


def turn(state: dict, messages, facts: Optional[list], preview: Callable) -> dict:
    """One turn. `preview(commands)` = simulate on the caller's state, as a plain dict for the page (raises ChatError).
    -> {"mode","type","text","commands","preview","what_if","choices","list","link","open","undo","rejected","plans"}"""
    hist = assistant._clean_history(messages)
    if not hist or hist[-1]["role"] != "user":
        return {"mode": "rule", "type": "answer", "text": "พิมพ์คำสั่งหรือคำถามได้เลย"}
    many, rest = plans.asked(hist[-1]["content"])
    if many:   # "… เสนอ 3 แผน": the order is read without those words; alone, they are about the order before
        if len(rest) < 6:
            rest = next((m["content"] for m in reversed(hist[:-1]) if m["role"] == "user"), "")
        many, rest = bool(rest), plans.asked(rest)[1] if rest else hist[-1]["content"]
        hist = hist[:-1] + [{**hist[-1], "content": rest}]
    out = _turn(state, hist, facts, preview)
    pv = out.get("preview") or {}
    if many and out.get("type") == "propose" and pv.get("regenerate") and pv.get("has_schedule"):
        out.update(plans=True, what_if=False)
    return out


def _turn(state: dict, hist: list, facts: Optional[list], preview: Callable) -> dict:
    texts = [m["content"] for m in hist if m["role"] == "user"][-6:]
    note = ""
    if assistant.llm_available():
        try:
            return _llm_turn(state, hist, texts, facts, preview)
        except ChatError:
            raise
        except Exception as e:
            code = getattr(getattr(e, "response", None), "status_code", None)
            note = {429: "โควตา AI เต็มชั่วคราว", 401: "คีย์ AI ไม่ถูกต้อง", 403: "คีย์ AI ไม่มีสิทธิ์"}.get(code, "ต่อ AI ไม่ได้ตอนนี้") + " ใช้ตัวอ่านคำสั่งในเครื่องแทน"
    mode = "rule" + (f" ({note})" if note else "")
    return _rule_turn(state, hist, facts, preview, mode)


def _rule_turn(state: dict, hist: list, facts: Optional[list], preview: Callable, mode: str) -> dict:
    """The turn read by the rules alone, without the model."""
    prob, files, conds, placements, last = state["problem"], state["files"], state["conditions"], state["placements"], hist[-1]["content"]
    cmd = parse_command(prob, files, conds, last)
    if cmd is None:
        old = assistant._rule_chat(prob, hist[:-1] + [{**hist[-1], "content": _known_words(prob, last)}], facts)
        if old["actions"]:
            cmd = {"actions": old["actions"]}
        else:
            text = old["text"] if old["type"] == "ask" or old["rejected"] or facts and old["text"] == "\n".join(facts) else \
                "ยังไม่เข้าใจคำสั่งนี้ ลองพิมพ์แบบนี้: เปลี่ยนชื่อครู T01 เป็น … / ห้องไหนว่างวันพุธบ่าย / ครู… ลาพรุ่งนี้ / ย้ายวิชา… ไปวันพุธ คาบ 5 / ปิดวันศุกร์บ่าย"
            return {"mode": mode, "type": old["type"], "text": text, "choices": old.get("choices", []), "rejected": [x["error"] for x in old["rejected"]]}
    if cmd.get("undo"):
        return {"mode": mode, "type": "undo", "text": "ย้อนกลับคำสั่งล่าสุด"}
    if cmd.get("ask"):
        return {"mode": mode, "type": "ask", "text": cmd["ask"], "choices": cmd.get("choices", []), "list": cmd.get("list", []), "need": bool(cmd.get("need"))}
    return finish(prob, placements, cmd["actions"], "", bool(cmd.get("what_if")), preview, mode)


def finish(prob: Problem, placements: list, actions: list, text: str, what_if: bool, preview: Callable, mode: str) -> dict:
    """Checked actions -> the reply: an answer by code for the read-only ones, a card for the changes."""
    looks, changes = [a for a in actions if a.get("action") in READS], [a for a in actions if a.get("action") not in READS]
    out = {"mode": mode, "type": "answer", "text": text}
    if looks:
        try:
            got = [read_only(prob, placements, a) for a in looks[:4]]
        except ChatError as e:
            return {**out, "type": "ask" if e.choices else "answer", "text": str(e), "choices": e.choices}
        out["text"] = "\n".join(g["text"] for g in got)   # the facts are the code's, not the model's
        out["list"] = [x for g in got for x in g.get("list", [])]
        out["link"] = next((g["link"] for g in got if g.get("link")), None)
        if len(got) == 1:
            out.update({k: got[0][k] for k in ("spots", "mark", "go") if k in got[0]})
        out["open"] = next((g["open"] for g in got if g.get("open")), None)
    if changes:
        try:
            pv = preview(changes)
        except ChatError as e:
            return {**out, "type": "ask" if e.choices else "answer", "text": str(e), "choices": e.choices}
        out.update(type="propose", text=(out["text"] or ("ลองดูก่อนว่าถ้าทำแบบนี้จะเป็นอย่างไร" if what_if else "จะทำตามนี้ ตรวจแล้วกดยืนยัน")), commands=pv["commands"], preview=pv, what_if=what_if)
    return out


_ASKS = re.compile(r"ไหม|มั้ย|ไหนบ้าง|กี่|ทำไม|อะไรบ้าง|หรือเปล่า|รึเปล่า|หรือยัง|คนไหน|เท่าไ")
_IFS = re.compile(r"^\s*(ถ้า|หาก|สมมติ)")
_ORDER = re.compile(r"แก้|เปลี่ยน|เพิ่ม|ลบ|ย้าย|สลับ|ปิด|เปิด|ตั้ง|ยกเลิก|ลา|ไม่ว่าง|จัด|ห้าม")
_DONE = re.compile(r"(แก้|เปลี่ยน|เพิ่ม|ลบ|ย้าย|สลับ|ปิด|เปิด|ตั้ง|ยกเลิก|บันทึก|ดำเนินการ|จัด|ทำ).{0,120}(แล้ว|เรียบร้อย|สำเร็จ)", re.S)


def _llm_turn(state: dict, hist: list, texts: list, facts, preview: Callable) -> dict:
    prob, files, conds, placements = state["problem"], state["files"], state["conditions"], state["placements"]
    hist = hist[-6:]
    while hist and hist[0]["role"] != "user":
        hist = hist[1:]
    system = (LIVE_SYSTEM.replace("PAGELIST", "|".join(PAGES)) + "\n\n" + _slim_context(prob, texts, facts) + "\n"
              + _live_context(prob, files, conds, bool(placements)))
    if assistant._trailing_asks(hist) >= assistant.MAX_ASKS:
        system += "\n\nYou have already asked several questions. Do NOT ask again."
    mask = LiveMask(prob, texts)
    system, msgs = mask.chat(system, [{"role": m["role"], "content": m["content"]} for m in hist])
    blob, problem_text, choices = " ".join(texts), "", []
    for attempt in (0, 1):
        reply = mask.show(assistant.call_llm_chat(system, msgs, 500))
        obj = assistant._parse_json_object(reply)
        if obj is None:
            return {"mode": "llm", "type": "answer", "text": reply[:1500]}
        text = str(obj.get("text") or "").strip()[:1500]
        raw = [a for a in obj.get("actions") or [] if isinstance(a, dict)] if obj.get("type") == "propose" else []
        if not raw:   # no command: what the rules can read themselves (a card, a choice of buttons, facts from the data) beats a needless question or a refusal
            own, last = {}, hist[-1]["content"]
            asks = bool(_ASKS.search(last)) and not _IFS.search(last)
            try:
                own = _rule_turn(state, hist if obj.get("type") == "ask" else hist[-1:], facts, preview, "llm")
            except ChatError:
                pass
            if own.get("type") == "propose" and not asks or own.get("choices") or own.get("list") or own.get("open") or own.get("need"):
                return own
            if _DONE.search(text) and _ORDER.search(last) and not asks:   # "done!" while nothing was done: never shown
                if attempt == 0:
                    msgs = msgs + [{"role": "assistant", "content": mask.hide(reply)},
                                   {"role": "user", "content": "NOTHING was changed: only type propose with actions changes anything. Reply again with the JSON object: propose the actions, or ask for what is missing."}]
                    continue
                return {"mode": "llm", "type": "ask", "text": "ยังไม่ได้เปลี่ยนอะไร เพราะยังอ่านคำสั่งไม่ครบ ช่วยพิมพ์อีกครั้งให้มีชื่อหรือรหัส และค่าที่ต้องการ"}
            return {"mode": "llm", "type": "ask" if obj.get("type") == "ask" else "answer", "text": text or "ช่วยบอกให้ชัดขึ้นอีกนิดได้ไหม"}
        mine = [a for a in raw if a.get("action") in CHANGES + READS]
        rules, rejected = assistant._validate_all(prob, [a for a in raw if a.get("action") not in CHANGES + READS])
        if rules:
            rules = assistant._semantic_guard(prob, rules, rejected, blob)
            assistant._ground(prob, rules, texts)
        errs = [x["error"] for x in rejected] + [e for a in mine if a.get("action") == "data_edit" and (e := _grounded(a, blob))]
        if not errs:
            out = finish(prob, placements, mine + rules, text, bool(obj.get("what_if")), preview, "llm")
            if out["type"] == "propose" or any(a.get("action") in READS for a in mine) and not out.get("choices") and (out.get("list") is not None or out.get("open") or out.get("link")):
                return out
            errs, choices = [out["text"]], out.get("choices") or []
            if choices:   # the code knows the possible answers: ask with buttons, no second guess by the model
                return out
        problem_text = " · ".join(dict.fromkeys(errs))
        if attempt == 0:
            msgs = msgs + [{"role": "assistant", "content": mask.hide(reply)},
                           {"role": "user", "content": mask.hide("The checker rejected: " + problem_text + ". Reply again with the JSON object: fix it, or ask the user if you need more information.")}]
    return {"mode": "llm", "type": "answer", "text": problem_text}
