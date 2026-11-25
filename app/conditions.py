"""Conditions an administrator can add after the timetable exists (the competition's "special condition" changes).

Every kind has three parts, all checked by code and never by the language model:
  validate -> turn a loose request into a clean, fully resolved action (or say why not)
  apply    -> change the data and return a record that remembers how to undo it
  impact   -> which blocks of the *current* timetable the change touches (shown before the user confirms)

Kinds
  day / time   block_time (nobody may use these slots), group_unavailable
  rooms        room_unavailable
  subjects     subject_periods (change hours, 0 = cancel), subject_pin (lock to a start time), subject_forbid
  teachers     teacher_unavailable, teacher_max_per_day, teacher_max_per_week, teacher_replace
"""
from __future__ import annotations

import re
import uuid
from collections import defaultdict
from typing import Optional

from .loader import _fz, parse_slots
from .model import DAY_NAMES, DAY_SHORT, Placement, Problem

KINDS = ("teacher_unavailable", "teacher_max_per_day", "teacher_max_per_week", "teacher_replace",
         "group_unavailable", "room_unavailable", "block_time",
         "subject_periods", "subject_pin", "subject_forbid")
# A newer condition of these kinds on the same target replaces the older one (the older is undone first).
REPLACE_KINDS = ("teacher_max_per_day", "teacher_max_per_week", "teacher_replace", "subject_periods", "subject_pin")

_DAY_ALIASES = {"พฤหัส": 3, "mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
_ALL_DAYS = ("ทุกวัน", "everyday", "all", "ทั้งสัปดาห์")


# ------------------------------------------------------------------ entity lookup
def _strip_title(s: str) -> str:
    return re.sub(r"^(ครู|อาจารย์|อ\.|คุณครู)", "", str(s or "").strip())


def find_teacher(prob: Problem, ref):
    ref = str(ref or "").strip()
    if ref in prob.teachers:
        return prob.teachers[ref]
    key = _fz(_strip_title(ref))
    hits = [t for t in prob.teachers.values() if key and (_fz(_strip_title(t.name)) == key or _fz(t.name) == _fz(ref))]
    if len(hits) == 1:
        return hits[0]
    hits = [t for t in prob.teachers.values() if key and key in _fz(t.name)]
    return hits[0] if len(hits) == 1 else None


def _find_one(items: dict, ref, name_of=lambda x: x.name):
    ref = str(ref or "").strip()
    if ref in items:
        return items[ref]
    key = _fz(ref)
    if not key:
        return None
    hits = [x for x in items.values() if _fz(name_of(x)) == key]
    if len(hits) != 1:
        hits = [x for x in items.values() if key in _fz(name_of(x))]
    return hits[0] if len(hits) == 1 else None


def _room_label(name: str) -> str:
    return name if str(name).startswith("ห้อง") else f"ห้อง {name}"


def find_group(prob: Problem, ref):
    return _find_one(prob.groups, ref)


def find_room(prob: Problem, ref):
    return _find_one(prob.rooms, ref)


def find_courses(prob: Problem, subject, group=None) -> list:
    ref = str(subject or "").strip()
    if not ref:
        return []
    g = None
    if group not in (None, ""):
        g = find_group(prob, group)
        if g is None:
            return []
    key = _fz(ref)
    exact = [c for c in prob.courses.values() if ref in (c.id, c.code) or (key and _fz(c.subject) == key)]
    hits = exact or [c for c in prob.courses.values() if len(key) >= 3 and key in _fz(c.subject)]
    return [c for c in hits if g is None or c.group_id == g.id]


def _course_label(prob: Problem, courses: list) -> str:
    names = sorted({c.subject for c in courses})
    label = names[0] if len(names) == 1 else f"{names[0]} และอื่น ๆ"
    groups = {c.group_id for c in courses}
    if len(groups) == 1:
        g = prob.groups.get(next(iter(groups)))
        return f"{label} ({g.name if g else next(iter(groups))})"
    return f"{label} ({len(groups)} กลุ่ม)"


# ------------------------------------------------------------------ days / slots
def day_index(name) -> Optional[int]:
    if isinstance(name, int) and not isinstance(name, bool):
        return name if 0 <= name < 7 else None
    n = re.sub(r"^วัน", "", str(name or "").strip().lower())
    for i, full in enumerate(DAY_NAMES):
        if n == full or n == DAY_SHORT[i].rstrip(".") or (len(n) >= 3 and full.startswith(n)):
            return i
    return _DAY_ALIASES.get(n) if n in _DAY_ALIASES else _DAY_ALIASES.get(n[:3])


def slots_from_days(a: dict, cfg) -> tuple[Optional[str], str]:
    """{"days":["จันทร์","พุธ"],"from":2,"to":2} -> 'จ.2-2;พ.2-2'. No 'from' = the whole day; 'ทุกวัน' = every day."""
    days = a.get("days")
    if isinstance(days, str):
        days = [days]
    if not isinstance(days, list) or not days:
        return None, "ต้องระบุวัน"
    idx: list[int] = []
    for dn in days:
        if str(dn).strip().lower() in _ALL_DAYS:
            idx = list(range(cfg.days))
            break
        i = day_index(dn)
        if i is None or i >= cfg.days:
            return None, f"ไม่รู้จักวัน '{dn}'"
        idx.append(i)
    f, t = a.get("from"), a.get("to", a.get("from"))
    toks = []
    for i in dict.fromkeys(idx):
        letter = DAY_SHORT[i].rstrip(".")
        if f is None:
            toks.append(letter)
            continue
        try:
            f_, t_ = int(f), int(t)
        except (TypeError, ValueError):
            return None, "คาบต้องเป็นจำนวนเต็ม"
        if not 1 <= f_ <= t_ <= cfg.periods:
            return None, f"คาบต้องอยู่ระหว่าง 1-{cfg.periods} และคาบเริ่มต้องไม่เกินคาบสุดท้าย"
        toks.append(f"{letter}.{f_}-{t_}")
    return ";".join(toks), ""


def resolve_slots(a: dict, cfg) -> tuple[set, str, str]:
    """-> (slots, slot string, error). Accepts the structured days/from/to form or a slot string like 'จ.2;ศ'."""
    if a.get("days") is not None:
        s, err = slots_from_days(a, cfg)
        if s is None:
            return set(), "", err
    else:
        s = str(a.get("slots", ""))
    slots, bad = parse_slots(s, cfg)
    if bad or not slots:
        return set(), "", f"อ่านช่วงเวลา '{a.get('slots', s)}' ไม่ได้"
    return slots, s, ""


def describe_slots(slots: set, cfg) -> str:
    """Readable form of {(day, period)} for the confirm screen, e.g. 'จันทร์ คาบ 2 (09:00); พุธ คาบ 2 (09:00)'.
    Built from the parsed slots, not from the model's own wording, so a wrong day cannot hide behind a nice sentence."""
    out = []
    for d in sorted({d for d, _ in slots}):
        ps = sorted(p for dd, p in slots if dd == d)
        runs, start = [], ps[0]
        for prev, cur in zip(ps, ps[1:] + [None]):
            if cur is None or not _adjacent(prev, cur, cfg):
                runs.append((start, prev))
                start = cur
        name = DAY_NAMES[d] if d < len(DAY_NAMES) else str(d + 1)
        for a, b in runs:
            out.append(f"{name} คาบ {a + 1}" + (f"-{b + 1}" if b != a else "") + f" ({cfg.time_of(a)})")
    return "; ".join(out)


def _adjacent(prev: int, cur: int, cfg) -> bool:
    """Next schedulable period (the lunch break does not split a run in the description)."""
    return cur == prev + 1 or (cur == prev + 2 and cfg.is_break(prev + 1))


# ------------------------------------------------------------------ validate
def _int(v, lo, hi, what):
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None, f"{what}ต้องเป็นจำนวนเต็ม"
    if not lo <= n <= hi:
        return None, f"{what}ต้องอยู่ระหว่าง {lo}-{hi}"
    return n, ""


def _need_courses(prob: Problem, a: dict, single: bool = False):
    if a.get("course_ids"):
        cs = [prob.courses[i] for i in a["course_ids"] if i in prob.courses]
        if len(cs) != len(a["course_ids"]):
            return None, "ไม่พบรายวิชาที่ระบุ"
    else:
        cs = find_courses(prob, a.get("subject"), a.get("group"))
        if not cs:
            return None, f"ไม่พบวิชา '{a.get('subject')}'" + (f" ของกลุ่ม '{a.get('group')}'" if a.get("group") else "")
    if single and len(cs) > 1:
        return None, f"วิชา '{a.get('subject')}' มี {len(cs)} กลุ่ม ระบุกลุ่มเรียนด้วย"
    return cs, ""


def validate(prob: Problem, a: dict) -> tuple[Optional[dict], str]:
    """Return (clean_action, error). Clean actions can be sent back to validate again and give the same result."""
    kind = a.get("action")
    cfg = prob.config
    if kind not in KINDS:
        return None, f"ไม่รู้จักคำสั่ง '{kind}'"

    if kind in ("teacher_unavailable", "teacher_max_per_day", "teacher_max_per_week"):
        t = find_teacher(prob, a.get("teacher"))
        if t is None:
            return None, f"ไม่พบครู '{a.get('teacher')}' (หรือชื่อกำกวมหลายคน)"
        if kind == "teacher_unavailable":
            slots, s, err = resolve_slots(a, cfg)
            if err:
                return None, err
            return {"action": kind, "teacher": t.id, "slots": s,
                    "text": f"ครู {t.name} ไม่ว่าง {describe_slots(slots, cfg)} ({len(slots)} คาบ)"}, ""
        if kind == "teacher_max_per_day":
            v, err = _int(a.get("value"), 1, cfg.periods, "ค่าคาบสูงสุด")
            if err:
                return None, err
            return {"action": kind, "teacher": t.id, "value": v, "key": f"{kind}:{t.id}",
                    "text": f"ครู {t.name} สอนไม่เกิน {v} คาบ/วัน"}, ""
        v, err = _int(a.get("value"), 0, cfg.days * cfg.usable_periods, "ค่าคาบสูงสุด")
        if err:
            return None, err
        return {"action": kind, "teacher": t.id, "value": v, "key": f"{kind}:{t.id}",
                "text": f"ครู {t.name} สอนไม่เกิน {v} คาบ/สัปดาห์"}, ""

    if kind == "teacher_replace":
        src, dst = find_teacher(prob, a.get("from_teacher")), find_teacher(prob, a.get("to_teacher"))
        if src is None:
            return None, f"ไม่พบครูเดิม '{a.get('from_teacher')}'"
        if dst is None:
            return None, f"ไม่พบครูที่จะมาแทน '{a.get('to_teacher')}'"
        if src.id == dst.id:
            return None, "ครูเดิมและครูใหม่เป็นคนเดียวกัน"
        if a.get("course_ids"):
            cs = [prob.courses[i] for i in a["course_ids"] if i in prob.courses and prob.courses[i].teacher_id == src.id]
        else:
            cs = [c for c in prob.courses.values() if c.teacher_id == src.id]
            if a.get("subject"):
                keep = {c.id for c in find_courses(prob, a.get("subject"), a.get("group"))}
                cs = [c for c in cs if c.id in keep]
        if not cs:
            return None, f"ครู {src.name} ไม่มีรายวิชาที่สอนตามที่ระบุ"
        blocked = [c for c in cs if c.candidates and dst.id not in c.candidates]
        if blocked:
            return None, f"ครู {dst.name} ไม่มีสิทธิ์สอน {len(blocked)} จาก {len(cs)} วิชานี้ (เช่น {blocked[0].subject})"
        ids = sorted(c.id for c in cs)
        return {"action": kind, "from_teacher": src.id, "to_teacher": dst.id, "course_ids": ids,
                "key": f"{kind}:{src.id}:{','.join(ids)}",
                "text": f"เปลี่ยนครู {src.name} เป็น {dst.name} ({len(cs)} รายวิชา)"}, ""

    if kind == "group_unavailable":
        g = find_group(prob, a.get("group"))
        if g is None:
            return None, f"ไม่พบกลุ่มเรียน '{a.get('group')}'"
        slots, s, err = resolve_slots(a, cfg)
        if err:
            return None, err
        return {"action": kind, "group": g.id, "slots": s, "text": f"กลุ่ม {g.name} ไม่ว่าง {describe_slots(slots, cfg)} ({len(slots)} คาบ)"}, ""

    if kind == "room_unavailable":
        r = find_room(prob, a.get("room"))
        if r is None:
            return None, f"ไม่พบห้อง '{a.get('room')}'"
        slots, s, err = resolve_slots(a, cfg)
        if err:
            return None, err
        return {"action": kind, "room": r.id, "slots": s, "text": f"{_room_label(r.name)} ปิดใช้ {describe_slots(slots, cfg)} ({len(slots)} คาบ)"}, ""

    if kind == "block_time":
        slots, s, err = resolve_slots(a, cfg)
        if err:
            return None, err
        return {"action": kind, "slots": s, "text": f"ปิดการเรียนทุกกลุ่ม {describe_slots(slots, cfg)} ({len(slots)} คาบ)"}, ""

    # subject kinds
    cs, err = _need_courses(prob, a, single=(kind == "subject_pin"))
    if err:
        return None, err
    ids = sorted(c.id for c in cs)
    label = _course_label(prob, cs)
    if kind == "subject_periods":
        v, err = _int(a.get("value"), 0, cfg.days * cfg.usable_periods, "จำนวนคาบ")
        if err:
            return None, err
        text = f"ยกเลิกวิชา {label}" if v == 0 else f"วิชา {label} เหลือ {v} คาบ/สัปดาห์" if len(cs) == 1 else f"วิชา {label} ปรับเป็น {v} คาบ/สัปดาห์ ทุกรายการ"
        return {"action": kind, "course_ids": ids, "value": v, "key": f"{kind}:{','.join(ids)}", "text": text}, ""
    if kind == "subject_pin":
        c = cs[0]
        d = day_index(a.get("day"))
        if d is None or d >= cfg.days:
            return None, f"ไม่รู้จักวัน '{a.get('day')}'"
        p, err = _int(a.get("period"), 1, cfg.periods, "คาบ")
        if err:
            return None, err
        first = (min(c.block, c.periods) if c.periods else 1) or 1
        if not cfg.can_start_block(p - 1, first):
            return None, f"เริ่มคาบ {p} ไม่ได้: วิชานี้เรียนต่อเนื่อง {first} คาบ ซึ่งชนช่วงพักหรือเกินเวลาเรียน"
        slots = {(d, p - 1 + i) for i in range(first)}
        t, g = prob.teachers.get(c.teacher_id), prob.groups.get(c.group_id)
        for who, bad in (("ครู", t.unavailable if t else set()), ("กลุ่มเรียน", g.unavailable if g else set()), ("ระบบ", cfg.blocked)):
            if slots & bad:
                return None, f"ล็อกที่นี่ไม่ได้: {who}ไม่ว่างในช่วงเวลานั้น"
        return {"action": kind, "course_ids": ids, "day": DAY_NAMES[d], "period": p, "key": f"{kind}:{ids[0]}",
                "text": f"ล็อกวิชา {label} ให้เริ่ม{DAY_NAMES[d]} คาบ {p} ({cfg.time_of(p - 1)})"}, ""
    slots, s, err = resolve_slots(a, cfg)  # subject_forbid
    if err:
        return None, err
    return {"action": kind, "course_ids": ids, "slots": s, "text": f"วิชา {label} ไม่จัด {describe_slots(slots, cfg)}"}, ""


# ------------------------------------------------------------------ apply / undo
def apply_conditions(prob: Problem, actions: list[dict], existing: list[dict]) -> tuple[list[dict], list[str]]:
    """Apply validated actions. Returns (new records, skipped texts); `existing` loses records that a newer one replaced."""
    out, skipped = [], []
    for a in actions:
        clean, _err = validate(prob, a)  # re-validate: never trust the client
        if not clean:
            continue
        rec = _apply_one(prob, clean, existing)
        if rec is None:
            skipped.append(clean["text"] + " (มีอยู่แล้ว)")
            continue
        out.append(rec)
        existing.append(rec)
    return out, skipped


def _apply_one(prob: Problem, c: dict, existing: list[dict]) -> Optional[dict]:
    kind, cfg = c["action"], prob.config
    if kind in REPLACE_KINDS:
        for old in [x for x in existing if x.get("key") == c.get("key")]:
            revert_condition(prob, old)  # back to the original data first, so 'prev' always means the original
            existing.remove(old)
    rec = {"id": uuid.uuid4().hex[:8], "action": kind, "text": c["text"], "key": c.get("key", "")}
    if kind in ("teacher_unavailable", "group_unavailable", "room_unavailable", "block_time"):
        slots, _ = parse_slots(c["slots"], cfg)
        target, rec_key = {"teacher_unavailable": (prob.teachers[c["teacher"]], "teacher") if kind == "teacher_unavailable" else None,
                           "group_unavailable": (prob.groups[c["group"]], "group") if kind == "group_unavailable" else None,
                           "room_unavailable": (prob.rooms[c["room"]], "room") if kind == "room_unavailable" else None,
                           "block_time": (cfg, "") if kind == "block_time" else None}[kind]
        pool = cfg.blocked if kind == "block_time" else target.unavailable
        added = sorted(slots - pool)
        if not added:
            return None
        pool |= slots
        rec["added"] = [list(x) for x in added]
        if rec_key:
            rec[rec_key] = c[rec_key]
    elif kind in ("teacher_max_per_day", "teacher_max_per_week"):
        t = prob.teachers[c["teacher"]]
        attr = "max_per_day" if kind == "teacher_max_per_day" else "max_per_week"
        prev = getattr(t, attr)
        if prev == c["value"]:
            return None
        rec.update(teacher=t.id, prev=prev, value=c["value"])
        setattr(t, attr, c["value"])
    elif kind == "teacher_replace":
        rec["changes"] = [[i, prob.courses[i].teacher_id] for i in c["course_ids"]]
        rec["to_teacher"] = c["to_teacher"]
        for i in c["course_ids"]:
            prob.courses[i].teacher_id = c["to_teacher"]
    elif kind == "subject_periods":
        rec["changes"] = [[i, prob.courses[i].periods] for i in c["course_ids"]]
        if all(p == c["value"] for _, p in rec["changes"]):
            return None
        for i in c["course_ids"]:
            prob.courses[i].periods = c["value"]
    elif kind == "subject_pin":
        course = prob.courses[c["course_ids"][0]]
        d = day_index(c["day"])
        new = (d, c["period"] - 1)
        if course.pin == new:
            return None
        rec["changes"] = [[course.id, list(course.pin) if course.pin else None]]
        course.pin = new
    else:  # subject_forbid
        slots, _ = parse_slots(c["slots"], cfg)
        rec["changes"] = []
        for i in c["course_ids"]:
            add = sorted(slots - prob.courses[i].forbid)
            if add:
                prob.courses[i].forbid |= set(add)
                rec["changes"].append([i, [list(x) for x in add]])
        if not rec["changes"]:
            return None
    return rec


def revert_condition(prob: Problem, rec: dict) -> None:
    kind = rec["action"]
    added = {tuple(x) for x in rec.get("added", [])}
    if kind == "teacher_unavailable" and rec.get("teacher") in prob.teachers:
        prob.teachers[rec["teacher"]].unavailable -= added
    elif kind == "group_unavailable" and rec.get("group") in prob.groups:
        prob.groups[rec["group"]].unavailable -= added
    elif kind == "room_unavailable" and rec.get("room") in prob.rooms:
        prob.rooms[rec["room"]].unavailable -= added
    elif kind == "block_time":
        prob.config.blocked -= added
    elif kind in ("teacher_max_per_day", "teacher_max_per_week") and rec.get("teacher") in prob.teachers:
        setattr(prob.teachers[rec["teacher"]], "max_per_day" if kind == "teacher_max_per_day" else "max_per_week", rec.get("prev"))
    elif kind == "teacher_replace":
        for cid, prev in rec.get("changes", []):
            if cid in prob.courses:
                prob.courses[cid].teacher_id = prev
    elif kind == "subject_periods":
        for cid, prev in rec.get("changes", []):
            if cid in prob.courses:
                prob.courses[cid].periods = prev
    elif kind == "subject_pin":
        for cid, prev in rec.get("changes", []):
            if cid in prob.courses:
                prob.courses[cid].pin = tuple(prev) if prev else None
    elif kind == "subject_forbid":
        for cid, add in rec.get("changes", []):
            if cid in prob.courses:
                prob.courses[cid].forbid -= {tuple(x) for x in add}


# ------------------------------------------------------------------ impact on the current timetable
def impact(prob: Problem, placements: list[Placement], actions: list[dict]) -> Optional[dict]:
    """Which blocks of the current timetable the (validated) actions touch. None when there is no timetable yet."""
    if not placements:
        return None
    cfg = prob.config
    by_course = defaultdict(list)
    for pl in placements:
        by_course[pl.course_id].append(pl)
    hit = lambda pl, slots: any(s in slots for s in pl.slots())
    touched: dict = {}   # (course, index) -> placement
    lines = []
    for raw in actions:
        a, _ = validate(prob, raw)
        if not a:
            continue
        kind, mine = a["action"], []
        if kind in ("teacher_unavailable", "group_unavailable", "room_unavailable", "block_time", "subject_forbid"):
            slots, _ = parse_slots(a["slots"], cfg)
            for pl in placements:
                c = prob.courses.get(pl.course_id)
                if c is None or not hit(pl, slots):
                    continue
                if (kind == "teacher_unavailable" and c.teacher_id == a["teacher"]) or \
                   (kind == "group_unavailable" and c.group_id == a["group"]) or \
                   (kind == "room_unavailable" and pl.room_id == a["room"]) or kind == "block_time" or \
                   (kind == "subject_forbid" and c.id in a["course_ids"]):
                    mine.append(pl)
        elif kind in ("teacher_max_per_day", "teacher_max_per_week"):
            t_pls = [pl for pl in placements if prob.courses[pl.course_id].teacher_id == a["teacher"]]
            if kind == "teacher_max_per_day":
                load = defaultdict(int)
                for pl in t_pls:
                    load[pl.day] += pl.length
                over = {d for d, n in load.items() if n > a["value"]}
                mine = [pl for pl in t_pls if pl.day in over]
            elif sum(pl.length for pl in t_pls) > a["value"]:
                mine = t_pls
        elif kind == "teacher_replace":
            mine = [pl for i in a["course_ids"] for pl in by_course.get(i, [])]
        elif kind == "subject_periods":
            mine = [pl for i in a["course_ids"] for pl in by_course.get(i, [])]
        elif kind == "subject_pin":
            d = day_index(a["day"])
            mine = [pl for pl in by_course.get(a["course_ids"][0], []) if pl.index == 0 and (pl.day, pl.start) != (d, a["period"] - 1)]
        for pl in mine:
            touched[(pl.course_id, pl.index)] = pl
        lines.append(f"{a['text']}: กระทบ {len(mine)} บล็อกในตารางตอนนี้" if mine else f"{a['text']}: ไม่กระทบตารางตอนนี้")
    groups = sorted({prob.groups[prob.courses[k[0]].group_id].name for k in touched if prob.courses[k[0]].group_id in prob.groups})
    teachers = sorted({prob.teachers[prob.courses[k[0]].teacher_id].name for k in touched if prob.courses[k[0]].teacher_id in prob.teachers})
    return {"blocks": len(touched), "periods": sum(p.length for p in touched.values()),
            "groups": groups[:6], "groups_total": len(groups), "teachers": teachers[:6], "teachers_total": len(teachers), "lines": lines}
