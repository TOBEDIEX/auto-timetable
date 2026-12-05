"""The judges' own checker ("AI Timetable Validator", aitimetablevalidatorbytarn.vercel.app), rebuilt so the same rows can be read in
this program before the file is handed in.

It works ONLY from what the judges get: the 7 data CSVs and output.csv. It shares no code with the solver or with verify.py (the program
must not grade itself with its own eyes). Rows are in the validator's order and wording; the results are ok / violate / na ("ตรวจไม่ได้"),
and "na" is never counted as a pass.

How the validator reads the data (taken from its reports, and confirmed by running real files through it):
  * two groups of one level that study together (1/1+1/2, 1/3+1/4 ...) are read as ONE group ("รวมกลุ่มเรียนร่วมแล้ว");
  * a subject both of them registered is counted ONCE for the pair (hours, and a second row at the same time is a clash), so a class two
    groups share must be one row of output.csv, not two;
  * Hard 9 and Hard 10 need data the files do not hold (no group restrictions, no room capacity / student counts): "ตรวจไม่ได้".
Special constraints are drawn by lottery each round: they are passed in (derived from the conditions the administrator gave), not fixed here.
"""
from __future__ import annotations

import csv
import io
import re
from collections import Counter, defaultdict
from typing import Optional

HEADER = ["group_id", "day", "period", "subject_id", "teacher_id", "room_id"]
ALIASES = {"student_group": ("student_group", "student_groups"), "register": ("register",), "room": ("room",), "subject": ("subject",),
           "teach": ("teach",), "teacher": ("teacher",), "timeslot": ("timeslot",)}
NEEDS = {"register": ("group_id", "subject_id"), "room": ("room_id",), "student_group": ("group_id", "group_name"),
         "subject": ("subject_id", "theory_hours", "practice_hours"), "teach": ("teacher_id", "subject_id"), "teacher": ("teacher_id",),
         "timeslot": ("day", "period", "start_time", "teaching_allowed")}
ALT = {"theory_hours": ("theory",), "practice_hours": ("practice",), "start_time": ("start",)}   # the sample document's shorter spellings
MAX_LIST = 6


def _rows(files, kind):
    """(header list, [dict rows]) of one data file, or (None, [])."""
    for n, d in files:
        stem = re.sub(r"\.csv$", "", n.rsplit("/", 1)[-1], flags=re.I).lower()
        if stem in ALIASES[kind]:
            text = d.decode("utf-8-sig", "replace")
            rd = csv.DictReader(io.StringIO(text))
            return [h.strip() for h in (rd.fieldnames or [])], [{(k or "").strip(): (v or "").strip() for k, v in r.items()} for r in rd]
    return None, []


def _col(row_or_head, name):
    keys = (name,) + ALT.get(name, ())
    return next((k for k in keys if k in row_or_head), None)


def _num(s) -> int:
    try:
        return int(float(s))
    except (TypeError, ValueError):
        return 0


def _period_no(s) -> Optional[int]:
    m = re.search(r"\d+", str(s))
    return int(m.group()) if m else None


def pair_groups(groups: dict) -> list[tuple]:
    """{group_id: name} -> [(first id, second id)]: sections of one level (name 'X/1', 'X/2' ...) taken two at a time, in section order."""
    by = defaultdict(list)
    for gid, name in groups.items():
        m = re.match(r"^(.*?)(\d+)\s*/\s*(\d+)\s*$", name or "")
        if m:
            by[(m.group(1).strip(), m.group(2))].append((int(m.group(3)), gid))
    out = []
    for secs in by.values():
        secs.sort()
        out += [(secs[i][1], secs[i + 1][1]) for i in range(0, len(secs) - 1, 2)]
    return out


def _item(n, text, status, detail, reading=""):
    return {"n": n, "text": text, "status": status, "detail": detail, "reading": reading, "soft": False, "unavoidable": False, "src": "validator"}


def _few(xs, k=MAX_LIST):
    xs = list(xs)
    return "; ".join(xs[:k]) + (f" … (อีก {len(xs) - k})" if len(xs) > k else "")


def check(files: list, out_bytes: bytes, specials: Optional[list] = None) -> dict:
    """files: [(name, bytes)] of the data set; out_bytes: output.csv; specials: [{label, kind: teacher|room|practice, ...}] (see _special).
    Returns {items, errors}. `errors` are the validator's error lines (code, text)."""
    errors: list = []
    items: list = []
    specials = specials or []

    out_text = out_bytes.decode("utf-8-sig", "replace")
    orows = list(csv.reader(io.StringIO(out_text)))
    head, body = ([c.strip() for c in orows[0]] if orows else []), [r for r in orows[1:] if any(x.strip() for x in r)]
    fmt_ok = head == HEADER
    items.append(_item(1, "รูปแบบ Output 6 คอลัมน์", "ok" if fmt_ok else "violate",
                       "ถูกต้องตามลำดับที่กำหนด" if fmt_ok else "ต้องเป็น " + ", ".join(HEADER)))
    if not fmt_ok:
        errors.append(("OUTPUT_FORMAT", "หัวคอลัมน์ไม่ตรงตามข้อกำหนด"))

    data = {k: _rows(files, k) for k in NEEDS}
    missing = []
    for k, need in NEEDS.items():
        h, _r = data[k]
        if h is None:
            missing.append(f"{k}.csv ไม่พบไฟล์")
        else:
            lack = [c for c in need if _col(h, c) is None]
            if lack:
                missing.append(f"{k}.csv ขาด {', '.join(lack)}")
    for m in missing:
        errors.append(("DATASET_SCHEMA", m))
    items.append(_item(2, "โครงสร้าง Dataset ทั้ง 7 ไฟล์", "violate" if missing else "ok", _few(missing) if missing else "คอลัมน์ที่จำเป็นครบ"))
    if missing or not fmt_ok:   # nothing below can be read honestly
        why = "ตรวจไม่ได้: " + ("Output ไม่ใช่ 6 คอลัมน์" if not fmt_ok else "Dataset ไม่ครบ")
        for n, t in _FRAME:
            items.append(_item(n, t, "na", why))
        return {"items": items, "errors": errors}

    g_rows, s_rows, r_rows, t_rows = data["student_group"][1], data["subject"][1], data["room"][1], data["teacher"][1]
    gname = {r["group_id"]: r.get(_col(data["student_group"][0], "group_name"), r["group_id"]) for r in g_rows}
    subj = {r["subject_id"]: (_num(r[_col(data["subject"][0], "theory_hours")]) + _num(r[_col(data["subject"][0], "practice_hours")]),
                              _num(r[_col(data["subject"][0], "practice_hours")]), _num(r[_col(data["subject"][0], "theory_hours")])) for r in s_rows}
    rooms = {r["room_id"] for r in r_rows}
    teachers = {r["teacher_id"] for r in t_rows}
    reg = defaultdict(set)
    for r in data["register"][1]:
        reg[r["group_id"]].add(r["subject_id"])
    teach = {(r["teacher_id"], r["subject_id"]) for r in data["teach"][1]}
    ts_h, ts_rows = data["timeslot"]
    dcol, pcol, acol = _col(ts_h, "day"), _col(ts_h, "period"), _col(ts_h, "teaching_allowed")
    allowed = {(r[dcol], _period_no(r[pcol])) for r in ts_rows if r[acol] in ("1", "true", "True", "TRUE", "Y", "y")}
    known = {(r[dcol], _period_no(r[pcol])) for r in ts_rows}

    dup_ids = [f"{k} {i}" for k, ids in (("group", [r["group_id"] for r in g_rows]), ("subject", [r["subject_id"] for r in s_rows]),
                                          ("room", [r["room_id"] for r in r_rows]), ("teacher", [r["teacher_id"] for r in t_rows]))
               for i, n in Counter(ids).items() if n > 1]
    bad_ref = [f"register {g}/{s}" for g, ss in reg.items() for s in ss if g not in gname or s not in subj]
    bad_ref += [f"teach {t}/{s}" for t, s in teach if t not in teachers or s not in subj]
    for e in dup_ids + bad_ref:
        errors.append(("DATASET_REF", e))
    items.append(_item(3, "รหัสอ้างอิงและความถูกต้องภายใน Dataset", "violate" if dup_ids or bad_ref else "ok",
                       ("พบรหัสซ้ำ/อ้างอิงผิด: " + _few(dup_ids + bad_ref)) if dup_ids or bad_ref else "ไม่พบรหัสซ้ำ/ข้อมูลอ้างอิงผิด"))

    O = [dict(zip(HEADER, r + [""] * 6)) for r in body]
    pairs = pair_groups(gname)
    partner = {}
    for a, b in pairs:
        partner[a], partner[b] = b, a
    merged = {g: (min(g, partner[g]) if g in partner else g) for g in gname}      # the pair is one group
    def shared(a, b):
        return reg.get(a, set()) & reg.get(b, set())
    joint_subjects = {a: shared(a, b) for a, b in pairs} | {b: shared(a, b) for a, b in pairs}   # what each group studies with its partner

    def place(o):
        return o["day"], _period_no(o["period"])

    # ---- Hard 1-3: clashes
    def clashes(keyf, code, who):
        use = defaultdict(list)
        for i, o in enumerate(O):
            use[keyf(o)].append(i)
        bad = [(k, ix) for k, ix in use.items() if len(ix) > 1]
        for k, ix in bad:
            for i in ix:
                errors.append((code, f"{who} {k[0]} ซ้อน {k[1]} คาบ {k[2]} (แถว {i + 2})"))
        return bad
    c1 = clashes(lambda o: (o["teacher_id"], o["day"], _period_no(o["period"])), "TEACHER_COLLISION", "ครู")
    c2 = clashes(lambda o: (o["room_id"], o["day"], _period_no(o["period"])), "ROOM_COLLISION", "ห้อง")
    c3 = clashes(lambda o: (gname.get(merged.get(o["group_id"], o["group_id"]), o["group_id"]), o["day"], _period_no(o["period"])), "GROUP_COLLISION", "กลุ่ม")
    items.append(_item(4, "Hard 1 ครูไม่สอนซ้ำเวลาเดียวกัน", "violate" if c1 else "ok",
                       f"พบครูสอนซ้อน {len(c1)} ช่วงเวลา เช่น " + _few((f"{k[0]} {k[1]} คาบ {k[2]}" for k, _ in c1), 3) if c1 else "ไม่พบครูสอนซ้อน"))
    items.append(_item(5, "Hard 2 ห้องไม่ถูกใช้ซ้ำเวลาเดียวกัน", "violate" if c2 else "ok",
                       f"พบห้องถูกใช้ซ้ำ {len(c2)} ช่วงเวลา เช่น " + _few((f"{k[0]} {k[1]} คาบ {k[2]}" for k, _ in c2), 3) if c2 else "ไม่พบห้องชนกัน"))
    items.append(_item(6, "Hard 3 กลุ่มเรียนไม่เรียนซ้ำเวลาเดียวกัน", "violate" if c3 else "ok",
                       (f"พบกลุ่มเรียนชนกัน {len(c3)} ช่วงเวลา เช่น " + _few((f"{k[0]} {k[1]} คาบ {k[2]}" for k, _ in c3), 3)) if c3 else "ไม่พบกลุ่มเรียนซ้ำ (รวมกลุ่มเรียนร่วมแล้ว)",
                       "คู่กลุ่มเรียนที่เรียนด้วยกัน (เช่น 1/1 กับ 1/2) ถูกอ่านเป็นกลุ่มเดียว"))

    # ---- Hard 4: only registered subjects
    def registered(o):
        g, s = o["group_id"], o["subject_id"]
        return s in reg.get(g, set()) or s in reg.get(partner.get(g, ""), set()) & reg.get(g, set()) or (g in partner and s in shared(g, partner[g]))
    bad4 = [o for o in O if not (o["subject_id"] in reg.get(o["group_id"], set()))]
    for o in bad4:
        errors.append(("NOT_REGISTERED", f"{gname.get(o['group_id'], o['group_id'])} ไม่ได้ลงทะเบียน {o['subject_id']}"))
    items.append(_item(7, "Hard 4 จัดเฉพาะวิชาที่ลงทะเบียน", "violate" if bad4 else "ok",
                       ("พบวิชาที่ไม่ได้ลงทะเบียน: " + _few({f"{gname.get(o['group_id'], o['group_id'])}/{o['subject_id']}" for o in bad4})) if bad4 else "ไม่พบวิชาที่ไม่ได้ลงทะเบียน"))

    # ---- Hard 5: teacher assigned in teach.csv
    bad5 = [(i, o) for i, o in enumerate(O) if (o["teacher_id"], o["subject_id"]) not in teach]
    for i, o in bad5:
        errors.append(("TEACHER_NOT_ASSIGNED", f"ครู {o['teacher_id']} ไม่ได้รับมอบหมายวิชา {o['subject_id']} ใน teach.csv (แถว {i + 2})"))
    items.append(_item(8, "Hard 5 ใช้ครูตาม teach.csv", "violate" if bad5 else "ok",
                       ("พบครูที่ไม่ได้รับมอบหมายวิชานั้น: " + _few({f"{o['teacher_id']}/{o['subject_id']}" for _, o in bad5})) if bad5 else "ครูตรงตาม teach.csv"))

    # ---- Hard 6: hours (a subject the pair registered identically counts once for the pair)
    got = Counter()
    for o in O:
        g, s = o["group_id"], o["subject_id"]
        key = (merged[g], s) if g in partner and s in joint_subjects.get(g, set()) else (g, s)
        got[key] += 1
    need = {}
    for g, ss in reg.items():
        for s in ss:
            key = (merged.get(g, g), s) if g in partner and s in joint_subjects.get(g, set()) else (g, s)
            need[key] = subj.get(s, (0, 0))[0]
    bad6 = []
    for key in sorted(set(need) | set(got), key=str):
        n, m = need.get(key, 0), got.get(key, 0)
        if n != m and key in need:
            g, s = key
            label = " + ".join(gname.get(x, x) for x in ((g, partner[g]) if g in partner and s in joint_subjects.get(g, set()) else (g,)) if x in gname)
            if g in partner and s in joint_subjects.get(g, set()):
                label = " + ".join(gname.get(x, x) for x in sorted((g, partner[g])))
            bad6.append(f"{label} / {s}: ต้อง {n} คาบ แต่จัด {m} คาบ ({'เกิน' if m > n else 'ขาด'} {abs(m - n)})")
    for b in bad6:
        errors.append(("HOURS_EXCESS" if "เกิน" in b else "HOURS_SHORT", b))
    items.append(_item(9, "Hard 6 ชั่วโมงเรียนครบและไม่เกิน (วิชาเรียนรวมไม่นับซ้ำ)", "violate" if bad6 else "ok", _few(bad6, 3) if bad6 else "ชั่วโมงเรียนครบตามทะเบียน"))

    # ---- Hard 7: allowed day / period
    bad7 = [(i, o) for i, o in enumerate(O) if place(o) not in allowed]
    for i, o in bad7:
        errors.append(("TIMESLOT", f"วัน/คาบไม่มีหรือไม่อนุญาตให้สอน: {o['day']} {o['period']} (แถว {i + 2})"))
    items.append(_item(10, "Hard 7 วันและคาบอยู่ใน timeslot ที่อนุญาต", "violate" if bad7 else "ok",
                       ("พบช่วงเวลาที่ไม่อนุญาต: " + _few({f"{o['day']} คาบ {o['period']}" for _, o in bad7})) if bad7 else "วัน/คาบถูกต้องและอนุญาตให้สอน"))

    # ---- Hard 8-10: need data the files may not hold
    by_kind = defaultdict(list)
    for sp in specials:
        by_kind[sp["kind"]].append(sp)
    # Hard 8: restrictions on teachers' time (the data set has none: they arrive as special constraints, which are checked below too)
    bad8 = [x for sp in by_kind["teacher"] for x in _teacher_hits(sp, O)]
    items.append(_item(11, "Hard 8 ข้อจำกัดเวลาครู", "violate" if bad8 else "ok",
                       ("พบการละเมิด: " + _few(bad8)) if bad8 else ("ไม่พบการละเมิดข้อจำกัดเวลาครู" if by_kind["teacher"] else "ไม่มีข้อจำกัดเวลาครูให้ตรวจ (Dataset ไม่มีข้อมูลนี้ ไม่ได้ใส่เงื่อนไข)")))
    bad9 = [x for sp in by_kind["group"] for x in _group_hits(sp, O, gname)]
    if by_kind["group"]:
        items.append(_item(12, "Hard 9 เวลาที่กลุ่มเรียนไม่สามารถเรียนได้", "violate" if bad9 else "ok", ("พบการละเมิด: " + _few(bad9)) if bad9 else "ไม่พบการละเมิด"))
    else:
        items.append(_item(12, "Hard 9 เวลาที่กลุ่มเรียนไม่สามารถเรียนได้", "na", "ตรวจไม่ได้: ไม่มีข้อมูลเวลาห้ามเรียนรายกลุ่ม"))
    items.append(_item(13, "Hard 10 ความจุห้องเพียงพอ", "na", "ตรวจไม่ได้: Dataset ไม่มีข้อมูลความจุห้องและจำนวนนักเรียน"))

    # ---- special constraints (drawn by lottery each round)
    n = 14
    for sp in specials:
        hits = {"teacher": lambda: _teacher_hits(sp, O), "room": lambda: _room_hits(sp, O), "group": lambda: _group_hits(sp, O, gname),
                "block": lambda: _block_hits(sp, O), "forbid": lambda: _forbid_hits(sp, O), "pin": lambda: _pin_hits(sp, O),
                "tmax": lambda: _tmax_hits(sp, O),
                "practice": lambda: _practice_hits(sp, O, subj, gname, partner, joint_subjects, reg)}.get(sp["kind"], lambda: None)()
        if hits is None:
            continue
        for h in hits:
            errors.append((f"SPECIAL_{sp['kind'].upper()}", h))
        items.append(_item(n, "Special " + str(n - 13) + " " + sp["label"], "violate" if hits else "ok", ("พบการละเมิด: " + _few(hits)) if hits else "ไม่พบการละเมิด"))
        n += 1
    if n == 14:
        items.append(_item(14, "Special: ข้อกำหนดพิเศษที่จับฉลากได้", "na", "ตรวจไม่ได้: ยังไม่ได้ใส่ข้อกำหนดพิเศษเป็นเงื่อนไข (เพิ่มที่เมนู เงื่อนไข)"))
        n = 15

    # ---- the validator's last three rows
    dup_rows = [k for k, c in Counter(tuple(r[:6]) for r in body).items() if c > 1]
    items.append(_item(n, "ไม่มีแถว Output ซ้ำกัน", "violate" if dup_rows else "ok", f"พบแถวซ้ำ {len(dup_rows)} แบบ" if dup_rows else "ไม่พบแถวซ้ำ"))
    items.append(_item(n + 1, "กลุ่มเรียนร่วมถูกตีความจากการลงทะเบียน", "ok" if pairs else "na",
                       "; ".join(f"{gname[a]} + {gname[b]} ({a}/{b})" for a, b in pairs) if pairs else "ไม่พบคู่กลุ่มเรียน (ชื่อแบบ ชั้น/ห้อง)",
                       "วิชาที่คู่นี้ลงทะเบียนตรงกันนับครั้งเดียว ต้องส่งแถวเดียวต่อคาบ"))
    bad_ids = [o for o in O if o["group_id"] not in gname or o["subject_id"] not in subj or o["teacher_id"] not in teachers or o["room_id"] not in rooms]
    items.append(_item(n + 2, "รหัสกลุ่ม/วิชา/ครู/ห้องใน Output มีอยู่จริง", "violate" if bad_ids else "ok",
                       ("พบรหัสที่ไม่มีใน Dataset เช่น " + _few({f"{o['group_id']}/{o['subject_id']}/{o['teacher_id']}/{o['room_id']}" for o in bad_ids}, 3)) if bad_ids else "รหัสอ้างอิงถูกต้อง"))
    return {"items": items, "errors": errors}


_FRAME = [(n, t) for n, t in (
    (3, "รหัสอ้างอิงและความถูกต้องภายใน Dataset"), (4, "Hard 1 ครูไม่สอนซ้ำเวลาเดียวกัน"), (5, "Hard 2 ห้องไม่ถูกใช้ซ้ำเวลาเดียวกัน"),
    (6, "Hard 3 กลุ่มเรียนไม่เรียนซ้ำเวลาเดียวกัน"), (7, "Hard 4 จัดเฉพาะวิชาที่ลงทะเบียน"), (8, "Hard 5 ใช้ครูตาม teach.csv"),
    (9, "Hard 6 ชั่วโมงเรียนครบและไม่เกิน"), (10, "Hard 7 วันและคาบอยู่ใน timeslot ที่อนุญาต"))]


# ---------------------------------------------------------------- special constraints
def _hit_slot(o, slots):
    return (o["day"], _period_no(o["period"])) in slots


def _teacher_hits(sp, O):
    return [f"ครู {o['teacher_id']} ถูกจัด {o['day']} คาบ {o['period']}" for o in O if o["teacher_id"] == sp["teacher"] and _hit_slot(o, sp["slots"])]


def _group_hits(sp, O, gname):
    return [f"กลุ่ม {gname.get(o['group_id'], o['group_id'])} ถูกจัด {o['day']} คาบ {o['period']}" for o in O if o["group_id"] == sp["group"] and _hit_slot(o, sp["slots"])]


def _forbid_hits(sp, O):
    """A subject may not be taught in these times (for the groups named)."""
    return [f"{o['subject_id']} ({o['group_id']}) ถูกจัด {o['day']} คาบ {o['period']}" for it in sp["items"] for o in O
            if o["subject_id"] == it["subject"] and o["group_id"] in it["groups"] and _hit_slot(o, it["slots"])]


def _pin_hits(sp, O):
    """A subject must start at a fixed day / period (for the groups named)."""
    out = []
    for it in sp["items"]:
        got = {(o["day"], _period_no(o["period"])) for o in O if o["subject_id"] == it["subject"] and o["group_id"] in it["groups"]}
        if it["slot"] not in got:
            out.append(f"{it['subject']} ไม่ได้ถูกจัดที่ {it['slot'][0]} คาบ {it['slot'][1]}")
    return out


def _tmax_hits(sp, O):
    """A teacher teaches at most `value` periods a day (or a week). A joint class is one session: rows are already one per class."""
    per = Counter()
    for o in O:
        if o["teacher_id"] == sp["teacher"]:
            per[o["day"] if sp["per"] == "day" else "week"] += 1
    return [f"ครู {sp['teacher']} สอน {n} คาบ{'ใน ' + k if sp['per'] == 'day' else 'ต่อสัปดาห์'} (ไม่เกิน {sp['value']})" for k, n in sorted(per.items(), key=str) if n > sp["value"]]


def _block_hits(sp, O):
    return [f"มีคาบที่ {o['day']} คาบ {o['period']} ซึ่งห้ามใช้ทุกกลุ่ม" for o in O if _hit_slot(o, sp["slots"])]


def _room_hits(sp, O):
    return [f"ใช้ห้อง {o['room_id']} {o['day']} คาบ {o['period']}" for o in O if o["room_id"] == sp["room"] and _hit_slot(o, sp["slots"])]


def _practice_hits(sp, O, subj, gname, partner, joint_subjects, reg):
    """No group has more than `limit` practice subjects on any of `days`. The pair of groups is ONE group (as the validator reads it), so what
    either of them has counts together; `kind` = (theory, practice) hours when the rule names a kind such as "ปฏิบัติ 1-4"."""
    kind = tuple(sp["hours"]) if sp.get("hours") else None
    per = defaultdict(set)
    for o in O:
        if o["day"] not in sp["days"]:
            continue
        _tot, prac, theo = subj.get(o["subject_id"], (0, 0, 0))
        if prac <= 0 or (kind is not None and (theo, prac) != kind):
            continue
        g = o["group_id"]
        per[(min(g, partner.get(g, g)), o["day"])].add(o["subject_id"])
    return [f"{gname.get(g, g)}{(' + ' + gname[partner[g]]) if g in partner else ''} มีวิชาปฏิบัติ{' ' + '-'.join(map(str, kind)) if kind else ''} {len(ss)} วิชาใน {d}: {', '.join(sorted(ss))}"
            for (g, d), ss in sorted(per.items()) if len(ss) > sp["limit"]]


def specials_from_conditions(prob, conditions: list) -> list:
    """The administrator's conditions that the judges draw by lottery each round (a teacher's blocked times, a room nobody may use, a time
    nobody may use, a day's practice limit), as plain {kind, label, slots ...} in the output file's own spelling (day label, period number).
    A stored condition keeps the slots it actually added (`added`, 0-based); the practice limit is read from the live setting."""
    cfg = prob.config
    labels = cfg.day_labels or [f"D{i + 1}" for i in range(cfg.days)]

    def named(d, p):
        return (labels[d] if d < len(labels) else str(d), p + 1)
    out = []
    for c in conditions or []:
        a = c.get("action")
        slots = {named(d, p) for d, p in c.get("added", [])}
        if a in ("teacher_unavailable", "group_unavailable", "room_unavailable", "block_time") and slots:
            who = {"teacher_unavailable": "teacher", "group_unavailable": "group", "room_unavailable": "room", "block_time": None}[a]
            sp = {"kind": who or "block", "label": c.get("text", ""), "slots": slots}
            if who:
                sp[who] = c.get(who)
            out.append(sp)
        elif a in ("subject_forbid", "subject_pin"):
            items = []   # one row of the sheet per condition, whatever number of courses it touched
            for cid, extra in c.get("changes", []):
                co = prob.courses.get(cid)
                if co is None:
                    continue
                groups = {x.group_id for x in prob.courses.values() if co.joint and x.joint == co.joint} | {co.group_id}
                code = co.code or co.id
                if a == "subject_forbid":
                    items.append({"subject": code, "groups": groups, "slots": {named(d, p) for d, p in extra}})
                elif co.pin:
                    items.append({"subject": code, "groups": groups, "slot": named(*co.pin)})
            if items:
                out.append({"kind": "forbid" if a == "subject_forbid" else "pin", "label": c.get("text", ""), "items": items})
        elif a in ("teacher_max_per_day", "teacher_max_per_week") and c.get("teacher"):
            out.append({"kind": "tmax", "label": c.get("text", ""), "teacher": c["teacher"], "per": "day" if a.endswith("day") else "week", "value": c.get("value")})
    cap = getattr(cfg, "practice_cap", None) or {}
    by_limit = defaultdict(set)
    for d, lim in cap.items():
        if lim is not None and d < len(labels):
            by_limit[lim].add(labels[d])
    for lim, days in sorted(by_limit.items()):
        out.append({"kind": "practice", "limit": lim, "days": days,
                    "label": f"วิชาปฏิบัติ{' ' + '-'.join(map(str, cfg.practice_kind)) if getattr(cfg, 'practice_kind', None) else ''} ไม่เกิน {lim} วิชาต่อกลุ่มในวัน {', '.join(sorted(days))}",
                    "hours": cfg.practice_kind if getattr(cfg, "practice_kind", None) else None})
    return out
