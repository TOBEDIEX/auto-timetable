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

import copy
import re
import uuid
from collections import defaultdict
from typing import Optional

from .loader import _fz, parse_slots
from .model import DAY_NAMES, DAY_SHORT, Placement, Problem, is_computer_dept

# Facts the administrator tells the system (who is head, who advises a class, which room is a computer room) and rules built on them.
FACT_KINDS = ("teacher_role", "group_advisor", "room_type", "subject_type")
RULE_KINDS = ("teacher_hours", "teacher_every_day", "subject_advisor_only", "subject_joint", "group_practice_limit", "course_teacher", "groups_joint_common")
# Wishes ("ถ้าเป็นไปได้"): the solver tries to honour them but never at the price of an unplaced class or a broken hard rule.
SOFT_KINDS = ("teacher_avoid", "soft_end", "teachers_even", "subject_same_teacher")
NEW_KINDS = FACT_KINDS + RULE_KINDS + SOFT_KINDS
KINDS = ("teacher_unavailable", "teacher_max_per_day", "teacher_max_per_week", "teacher_replace",
         "group_unavailable", "room_unavailable", "block_time",
         "subject_periods", "subject_pin", "subject_forbid") + NEW_KINDS
# A newer condition of these kinds on the same target replaces the older one (the older is undone first).
REPLACE_KINDS = ("teacher_max_per_day", "teacher_max_per_week", "teacher_replace", "subject_periods", "subject_pin") + NEW_KINDS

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


_TITLES = r"^(?:นางสาว|น\.ส\.|นาง|นาย|ครู|อาจารย์|อ\.|ดร\.|ผศ\.|รศ\.|ศ\.|คุณครู|คุณ)\s*"


def match_teachers(prob: Problem, text: str) -> tuple[list[str], list[str]]:
    """'นางบังอร เลขตะระโก / นายประจิตร์ เลขตะระโก' -> (['T07', 'T01'], []): titles and surnames are dropped and the first name is
    matched with the teachers' names. Returns (teacher ids, parts that matched nobody or were ambiguous)."""
    ids, bad = [], []
    for part in re.split(r"\s*(?:/|,|;|และ|\n)\s*", str(text or "")):
        part = part.strip()
        if not part:
            continue
        by_id = next((t for t in prob.teachers.values() if t.id.lower() == part.lower()), None)   # the column may hold teacher ids (T01)
        if by_id is not None:
            if by_id.id not in ids:
                ids.append(by_id.id)
            continue
        first = re.sub(_TITLES, "", part).split()
        key = _fz(first[0]) if first else ""
        if not key:
            continue
        def nk(t):   # the teacher's own name, titles dropped too ("นายยุทธิพงษ์ ลำพาย" and "ยุทธิพงษ์ ลำพาย" are the same person)
            return _fz(re.sub(_TITLES, "", _strip_title(t.name)).strip())
        exact = [t for t in prob.teachers.values() if nk(t) == key or _fz(_strip_title(t.name)) == key]
        hits = exact or [t for t in prob.teachers.values() if len(key) >= 3 and (nk(t).startswith(key) or key.startswith(nk(t)) and len(nk(t)) >= 3)]
        if len(hits) == 1:
            if hits[0].id not in ids:
                ids.append(hits[0].id)
        else:
            bad.append(part)
    return ids, bad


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


def pair_groups(prob: Problem, only: Optional[list] = None) -> list[list[str]]:
    """Groups that study together in pairs: 1/1 + 1/2, 1/3 + 1/4 ... Groups of one college and level (same name before "ชั้น/ห้อง", same year) in room order.
    `only` limits it to those groups (a leftover odd one stays alone and is left out)."""
    buckets: dict = defaultdict(list)
    for g in prob.groups.values():
        if only is not None and g.id not in only:
            continue
        m = re.search(r"(\d+)\s*/\s*(\d+)", str(g.name))
        if not m:
            continue
        pre = re.sub(r"[\s.]+", "", str(g.name)[:m.start()])
        buckets[(pre, int(m.group(1)), str(g.name)[m.end():].strip())].append((int(m.group(2)), g.id))
    out = []
    for key in sorted(buckets):
        ids = [i for _, i in sorted(buckets[key])]
        out += [ids[k:k + 2] for k in range(0, len(ids) - 1, 2)]
    return out


def default_conditions(prob: Problem, conds: list) -> None:
    """Conditions every official-format data set starts with (the organisers' rules). They are ordinary conditions:
    shown in the list, removable (each can be removed alone, and a removed one is not put back).

    Two of them, both about groups taken in pairs (1/1+1/2, 1/3+1/4 ...):
      * the common (สามัญ) subjects are studied together, and
      * every OTHER subject the pair registers identically is studied together too (force: with no "only if a teacher is short" gate).
    The second one is what the judges' own validator (aitimetablevalidatorbytarn.vercel.app) demands: it reads a pair as one group and
    counts each subject the two groups registered identically ONCE, so two separate classes of the same subject are "hours exceeded" (Hard 6)
    and, at the same time, a "group clash" (Hard 3). Checked against that validator: with only the first one a timetable fails Hard 1, 2, 3
    and 6; with both, and one output.csv row per joint class, every check it can make passes."""
    if prob.source_format != "official":
        return
    have = [c for c in conds if c.get("action") == "groups_joint_common"]
    if "joint_common" not in prob.defaults_off and not any(":all:" not in c.get("key", "") for c in have):
        clean, _err = validate(prob, {"action": "groups_joint_common"})
        if clean:
            apply_conditions(prob, [clean], conds)
    if "joint_other" not in prob.defaults_off and not any(":all:" in c.get("key", "") for c in have):
        clean, _err = validate(prob, {"action": "groups_joint_common", "all_subjects": True, "force": True})
        if clean:
            apply_conditions(prob, [clean], conds)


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


# ------------------------------------------------------------------ facts and rules built on them
def _refs(a: dict, many: str, one: str) -> list:
    refs = a.get(many) if a.get(many) is not None else ([a.get(one)] if a.get(one) else [])
    return [refs] if isinstance(refs, str) else list(refs or [])


def _teachers_of(prob: Problem, a: dict) -> tuple[list, str]:
    out = []
    for r in _refs(a, "teachers", "teacher"):
        t = find_teacher(prob, r)
        if t is None:
            return [], f"ไม่พบครู '{r}' (หรือชื่อกำกวมหลายคน)"
        if t not in out:
            out.append(t)
    return out, ""


def _names(items) -> str:
    n = [x.name for x in items]
    return ", ".join(n[:4]) + (f" และอีก {len(n) - 4} คน" if len(n) > 4 else "")


def select_teachers(prob: Problem, who) -> tuple[list, str, str]:
    """Who a rule is about: one teacher, a list, everybody, a role ('หัวหน้า') or a department. -> (teachers, label, error)."""
    if isinstance(who, str):
        who = {"all": True} if _fz(who) in ("all", "ทุกคน", "ครูทุกคน") else {"teacher": who}
    who = who or {}
    if who.get("all"):
        ts = list(prob.teachers.values())
        return ts, "ครูทุกคน", "" if ts else "ไม่มีครูในข้อมูล"
    for key, attr, label in (("role", "role", "ครูตำแหน่ง"), ("dept", "dept", "ครูแผนก")):
        if who.get(key):
            k = _fz(str(who[key]))
            ts = [t for t in prob.teachers.values() if k and (k in _fz(getattr(t, attr)) or (key == "role" and k in _fz(t.dept))
                                                              or (key == "dept" and is_computer_dept(str(who[key])) and is_computer_dept(t.dept)))]
            if not ts:
                have = sorted({getattr(t, attr) for t in prob.teachers.values() if getattr(t, attr)})
                return [], "", (f"ยังไม่มีครูที่{label[3:]} '{who[key]}' ในข้อมูล บอกก่อนว่าใครเป็น (เช่น ครูสมศรีเป็น{who[key]})"
                                + (f" · ที่มีอยู่แล้ว: {', '.join(have[:4])}" if have else ""))
            return ts, f"{label} {who[key]}", ""
    ts, err = _teachers_of(prob, who)
    if err or not ts:
        return [], "", err or "ต้องระบุว่าเป็นครูคนไหน (หรือครูทุกคน / ตำแหน่ง / แผนก)"
    return ts, _names(ts), ""


def _period_at_or_after(cfg, text) -> Optional[int]:
    """'17:00' / '17.00' / '5 โมงเย็น' -> the first 0-based period that starts at or after that time (None when unreadable or before noon)."""
    from . import rules_th   # imported here: rules_th imports this module's neighbours at load time
    clocks = rules_th._clock(str(text or ""))
    if not clocks:
        return None
    t = clocks[-1][1]
    if t < 12 * 60:   # "ไม่เกิน 5" cannot mean 05:00 for a college day: no wish before lunch is accepted here (use block_time for a real closing)
        return None
    for p in range(cfg.periods):
        h, mi = (int(x) for x in cfg.time_of(p).split(":")[:2])
        if h * 60 + mi >= t and not cfg.is_break(p):
            return p
    return None


def _snap_type(prob: Problem, t: str) -> str:
    """The model may write 'คอมพิวเตอร์' where the data says 'ห้องคอมพิวเตอร์': use the existing type when exactly one contains (or is contained by) the name."""
    have = {x for x in [r.type for r in prob.rooms.values()] + [c.room_type for c in prob.courses.values()] if x}
    if t in have or not t:
        return t
    key = _fz(t)
    hits = [x for x in have if key and (key in _fz(x) or _fz(x) in key)]
    return hits[0] if len(hits) == 1 else t


def _practice_kind(a: dict):
    """The optional kind of practice subject a practice limit is about: "1-4" or theory=1 / practice=4 (theory hours - practice hours)."""
    raw = a.get("practice_kind") or a.get("pattern")
    if raw in (None, "", []):
        t, p = a.get("theory"), a.get("practice")
        if t in (None, "") and p in (None, ""):
            return None, ""
        raw = [t, p]
    if isinstance(raw, str):
        m = re.fullmatch(r"\s*(\d+)\s*[-–x×]\s*(\d+)\s*", raw)
        if not m:
            return None, "ชนิดวิชาปฏิบัติต้องเขียนแบบ ทฤษฎี-ปฏิบัติ เช่น 1-4"
        raw = [m.group(1), m.group(2)]
    try:
        t, p = int(raw[0]), int(raw[1])
    except (TypeError, ValueError, IndexError):
        return None, "ชนิดวิชาปฏิบัติต้องเป็นตัวเลข ทฤษฎี-ปฏิบัติ เช่น 1-4"
    if t < 0 or p <= 0 or t > 20 or p > 20:
        return None, "ชั่วโมงทฤษฎี/ปฏิบัติของชนิดวิชาไม่สมเหตุสมผล"
    return (t, p), ""


def _validate_new(prob: Problem, a: dict) -> tuple[Optional[dict], str]:
    kind, cfg = a.get("action"), prob.config
    if kind == "soft_end":
        if a.get("time") in (None, "") and a.get("period") is not None:
            p, err = _int(a.get("period"), 1, cfg.periods, "คาบ")
            if err:
                return None, err
            p0 = p - 1
        else:
            p0 = _period_at_or_after(cfg, a.get("time"))
        if p0 is None:
            return None, f"อ่านเวลา '{a.get('time')}' ไม่ได้ หรือไม่มีคาบที่เริ่มหลังเวลานั้น"
        return {"action": kind, "period": p0 + 1, "soft": True, "key": "soft_end",
                "text": f"พยายามไม่ให้มีคาบเริ่มตั้งแต่ {cfg.time_of(p0)} เป็นต้นไป (ถ้าเป็นไปได้ ไม่ใช่ข้อบังคับ)"}, ""
    if kind == "teacher_role":
        ts, err = _teachers_of(prob, a)
        role = str(a.get("role") or "").strip()[:40]
        dept = str(a.get("dept") or "").strip()[:40]
        if err or not ts:
            return None, err or "ต้องระบุว่าครูคนไหน"
        if not role and not dept:
            return None, "ต้องระบุตำแหน่ง (เช่น หัวหน้า) หรือแผนก"
        ids = sorted(t.id for t in ts)
        what = " ".join(x for x in (f"เป็น{role}" if role else "", f"แผนก{dept}" if dept else "") if x)
        return {"action": kind, "teachers": ids, "role": role, "dept": dept, "key": f"{kind}:{','.join(ids)}", "text": f"ครู {_names(ts)} {what}"}, ""
    if kind == "group_advisor":
        g = find_group(prob, a.get("group"))
        if g is None:
            return None, f"ไม่พบกลุ่มเรียน '{a.get('group')}'"
        ts, err = _teachers_of(prob, a)
        if err or not ts:
            return None, err or "ต้องระบุครูที่ปรึกษา"
        return {"action": kind, "group": g.id, "teachers": [t.id for t in ts], "key": f"{kind}:{g.id}", "text": f"ครูที่ปรึกษากลุ่ม {g.name}: {_names(ts)}"}, ""
    if kind == "room_type":
        rooms = [find_room(prob, r) for r in _refs(a, "rooms", "room")]
        t = _snap_type(prob, str(a.get("type") or "").strip()[:40])
        if not rooms or any(r is None for r in rooms):
            return None, "ไม่พบห้องที่ระบุ"
        if not t:
            return None, "ต้องระบุชนิดห้อง (เช่น คอมพิวเตอร์ สนาม)"
        ids = sorted({r.id for r in rooms})
        return {"action": kind, "rooms": ids, "type": t, "key": f"{kind}:{','.join(ids)}", "text": f"{', '.join(_room_label(prob.rooms[i].name) for i in ids[:4])} เป็นห้องชนิด {t}"}, ""
    if kind == "subject_type":
        cs, err = _need_courses(prob, a, single=False)
        t = _snap_type(prob, str(a.get("room_type") or a.get("type") or "").strip()[:40])
        if err:
            return None, err
        if not t:
            return None, "ต้องระบุชนิดห้องที่วิชานี้ต้องใช้"
        ids = sorted(c.id for c in cs)
        have = any(r.type == t for r in prob.rooms.values())
        return {"action": kind, "course_ids": ids, "room_type": t, "key": f"{kind}:{','.join(ids)}",
                "text": f"วิชา {_course_label(prob, cs)} ต้องเรียนในห้องชนิด {t}" + ("" if have else " (ตอนนี้ยังไม่มีห้องชนิดนี้ ต้องบอกว่าห้องไหนเป็นชนิดนี้)")}, ""
    if kind == "teacher_hours":
        ts, label, err = select_teachers(prob, a.get("who") or {k: a[k] for k in ("teacher", "teachers", "role", "dept", "all") if k in a})
        if err:
            return None, err
        lo, hi = a.get("min"), a.get("max")
        if lo is None and hi is None:
            return None, "ต้องระบุชั่วโมงขั้นต่ำหรือสูงสุด"
        cap = cfg.days * cfg.usable_periods
        if lo is not None:
            lo, err = _int(lo, 0, cap, "ชั่วโมงขั้นต่ำ")
            if err:
                return None, err
        if hi is not None:
            hi, err = _int(hi, 0, cap, "ชั่วโมงสูงสุด")
            if err:
                return None, err
        if lo is not None and hi is not None and lo > hi:
            return None, f"ขั้นต่ำ ({lo}) มากกว่าสูงสุด ({hi})"
        ids = sorted(t.id for t in ts)
        rng = f"{lo}–{hi}" if lo is not None and hi is not None else (f"อย่างน้อย {lo}" if lo is not None else f"ไม่เกิน {hi}")
        return {"action": kind, "teachers": ids, "who_label": label, "min": lo, "max": hi, "key": f"{kind}:{','.join(ids)}",
                "text": f"{label} สอน {rng} ชั่วโมง/สัปดาห์ (1 ชั่วโมง = 1 คาบ)"}, ""
    if kind == "teachers_even":
        ts, label, err = select_teachers(prob, a.get("who") or {k: a[k] for k in ("teacher", "teachers", "role", "dept", "all") if k in a} or {"all": True})
        if err:
            return None, err
        if len(ts) < 2:
            return None, "ชั่วโมงสอนใกล้เคียงกันต้องมีครูอย่างน้อย 2 คน"
        ids = sorted(t.id for t in ts)
        return {"action": kind, "teachers": ids, "who_label": label, "soft": True, "key": "teachers_even",
                "text": f"{label} ({len(ids)} คน) ให้ชั่วโมงสอนต่อสัปดาห์ใกล้เคียงกัน (ถ้าเป็นไปได้ ข้อจำกัดชั่วโมงสอนยังมาก่อน)"}, ""
    if kind == "subject_same_teacher":
        if a.get("subject") in (None, "") and not a.get("course_ids"):
            cs = list(prob.courses.values())
        else:
            cs, err = _need_courses(prob, a, single=False)
            if err:
                return None, err
        keys = {c.code or c.subject for c in cs}
        multi = [k for k in keys if sum(1 for c in cs if (c.code or c.subject) == k) > 1]
        if not multi:
            return None, "ไม่มีวิชาไหนที่เปิดสอนหลายกลุ่มเรียน จึงไม่มีอะไรให้ใช้ครูคนเดียวกัน"
        ids = sorted(c.id for c in cs if (c.code or c.subject) in multi)
        what = "ทุกวิชา" if len(multi) == len(keys) and a.get("subject") in (None, "") else f"วิชา {_course_label(prob, [c for c in cs if c.id in ids])}"
        return {"action": kind, "course_ids": ids, "soft": True, "all_subjects": a.get("subject") in (None, "") and not a.get("course_ids") or bool(a.get("all_subjects")),
                "key": f"{kind}:{ids[0]}:{len(ids)}",
                "text": f"{what} ที่เปิดหลายกลุ่ม ให้ใช้ครูคนเดียวกัน (ถ้าเป็นไปได้ ไม่ใช่ข้อบังคับ)"}, ""
    if kind == "teacher_avoid":
        ts, label, err = select_teachers(prob, a.get("who") or {k: a[k] for k in ("teacher", "teachers", "role", "dept", "all") if k in a})
        if err:
            return None, err
        slots, s, err = resolve_slots(a, cfg)
        if err:
            return None, err
        ids = sorted(t.id for t in ts)
        return {"action": kind, "teachers": ids, "who_label": label, "slots": s, "soft": True, "key": f"{kind}:{','.join(ids)}:{s}",
                "text": f"{label} อยากเลี่ยง {describe_slots(slots, cfg)} (ถ้าเป็นไปได้ ไม่ใช่ข้อบังคับ)"}, ""
    if kind == "group_practice_limit":
        raw_days = a.get("days") if a.get("days") not in (None, "") else a.get("day")
        names = [str(x) for x in (raw_days if isinstance(raw_days, (list, tuple)) else [raw_days]) if x not in (None, "")]
        days = sorted({d for d in (day_index(n) for n in names) if d is not None and d < cfg.days})
        if not days and any(n in _ALL_DAYS for n in names):
            days = list(range(cfg.days))
        if not days:
            return None, "ต้องระบุวัน เช่น วันจันทร์ (หรือ ทุกวัน)"
        n, err = _int(a.get("limit"), 0, 20, "จำนวนวิชาปฏิบัติสูงสุดต่อวัน")
        if err:
            return None, err
        if not any((c.practice or 0) > 0 for c in prob.courses.values()):
            return None, "ข้อมูลวิชาไม่มีชั่วโมงปฏิบัติ จึงไม่รู้ว่าวิชาไหนเป็นวิชาปฏิบัติ"
        kind_of, err = _practice_kind(a)
        if err:
            return None, err
        if kind_of and not any((c.theory or 0, c.practice or 0) == kind_of for c in prob.courses.values()):
            return None, f"ไม่มีวิชาที่ทฤษฎี {kind_of[0]} ปฏิบัติ {kind_of[1]} ชั่วโมงในข้อมูล"
        label = "ทุกกลุ่มเรียน"
        what = f"วิชาปฏิบัติ (ท-ป {kind_of[0]}-{kind_of[1]})" if kind_of else "วิชาปฏิบัติ"
        return {"action": kind, "days": [DAY_NAMES[d] for d in days], "day_idx": days, "limit": n, "practice_kind": list(kind_of) if kind_of else None,
                "key": f"{kind}:{','.join(map(str, days))}",
                "text": f"{label} มี{what} ได้ไม่เกิน {n} วิชาต่อวัน เฉพาะวัน" + " ".join(DAY_NAMES[d].replace("วัน", "") for d in days)}, ""
    if kind == "teacher_every_day":
        ts, label, err = select_teachers(prob, a.get("who") or {k: a[k] for k in ("teacher", "teachers", "role", "dept", "all") if k in a})
        if err:
            return None, err
        ids = sorted(t.id for t in ts)
        return {"action": kind, "teachers": ids, "who_label": label, "key": f"{kind}:{','.join(ids)}", "text": f"{label} ต้องมีคาบสอนทุกวัน ({cfg.days} วัน)"}, ""
    if kind == "subject_joint":
        cs, err = _need_courses(prob, a, single=False)
        if err:
            return None, err
        if a.get("groups"):
            keep = {g.id for g in (find_group(prob, r) for r in _refs(a, "groups", "group")) if g}
            cs = [c for c in cs if c.group_id in keep]
        if len(cs) < 2:
            return None, "เรียนรวมต้องมีอย่างน้อย 2 กลุ่มเรียนที่ลงทะเบียนวิชานี้"
        if len({c.periods for c in cs}) > 1 or len({max(1, c.block) for c in cs}) > 1:
            return None, "เรียนรวมไม่ได้: จำนวนคาบหรือความยาวช่วงเรียนของแต่ละกลุ่มไม่เท่ากัน"
        if len({c.room_type for c in cs}) > 1:
            return None, "เรียนรวมไม่ได้: แต่ละกลุ่มใช้ห้องต่างชนิดกัน"
        ids = sorted(c.id for c in cs)
        tag = "J:" + (cs[0].code or cs[0].subject)
        total = sum(prob.groups[c.group_id].size for c in cs if c.group_id in prob.groups)
        rooms = [r for r in prob.rooms.values() if r.type == cs[0].room_type and r.capacity >= total]
        names = ", ".join(sorted({prob.groups[c.group_id].name for c in cs if c.group_id in prob.groups})[:4])
        return {"action": kind, "course_ids": ids, "tag": tag, "key": f"{kind}:{','.join(ids)}",
                "text": f"วิชา {cs[0].subject} เรียนรวม {len(cs)} กลุ่ม ({names}) เวลาเดียวกัน ห้องเดียวกัน (รวม {total} คน)"
                        + ("" if rooms else f" · ยังไม่มีห้องชนิด {cs[0].room_type} ที่จุ {total} คน")}, ""
    if kind == "groups_joint_common":
        # The common ("สามัญ") subjects: the general-education codes (20000/20001/30000/30001-xxxx; department subjects are 219/319...).
        # Groups are taken in pairs that study them together with one teacher: 1/1 + 1/2, 1/3 + 1/4, ... (named groups, or every group of a level).
        # all_subjects=true is the sibling default: it covers every OTHER subject a pair both register with the same
        # teacher, but ONLY where that teacher has no other way to fit their week in -- a determined (not
        # auto-balanced) teacher who is over their own weekly capacity once these courses are counted apart. It never
        # touches a subject with several eligible teachers (the engine can just split those between the groups), and
        # never the สามัญ ones above, so the two defaults never claim the same course and either can be removed alone.
        only_practice = bool(a.get("only_practice"))   # asked for: only the ones with practice hours and no theory
        all_subjects = bool(a.get("all_subjects"))
        force = all_subjects and bool(a.get("force"))   # every identical registration of a pair, with no "only if the teacher is short" gate
        named = [g for g in (find_group(prob, r) for r in _refs(a, "groups", "group")) if g]
        if _refs(a, "groups", "group") and len({g.id for g in named}) < 2:
            return None, "เรียนรวมวิชาสามัญต้องระบุกลุ่มเรียนอย่างน้อย 2 กลุ่ม (เช่น สทส.1/1 และ สทส.1/2) หรือไม่ระบุเลยเพื่อจับคู่ให้ทุกกลุ่ม"
        sets = pair_groups(prob, sorted({g.id for g in named}) if named else None)
        if not sets:
            return None, "ไม่พบกลุ่มเรียนที่จับคู่ได้ (ชื่อกลุ่มต้องเป็นแบบ ชั้น/ห้อง เช่น สทส.1/1 และ สทส.1/2)"
        made, skipped = [], []
        for pair in sets:
            by_key: dict = defaultdict(list)
            for c in prob.courses.values():
                is_common = bool(re.match(r"[23]000[01]", str(c.code or "")))
                if (c.group_id in pair and c.periods and not c.joint and (is_common != all_subjects)   # never re-tag a course already joint some other way
                        and (not only_practice or (c.theory == 0 and (c.practice or 0) > 0))):
                    by_key[c.code or c.subject].append(c)
            for key, cs in sorted(by_key.items()):
                if len(cs) < 2:
                    continue   # only one of the pair studies it: nobody to study it with
                label = cs[0].subject
                total = sum(prob.groups[c.group_id].need for c in cs if c.group_id in prob.groups)
                explicit = {c.teacher_id for c in cs if c.teacher_id and not (c.candidates and c.auto_teacher)}
                pool = set.intersection(*[set(c.candidates) if c.candidates else {c.teacher_id} for c in cs])
                if len({c.group_id for c in cs}) != len(cs):
                    skipped.append(f"{label} (กลุ่มหนึ่งลงทะเบียนซ้ำ)")
                elif len({c.periods for c in cs}) > 1 or (not force and len({max(1, c.block) for c in cs}) > 1):
                    skipped.append(f"{label} (จำนวนคาบหรือความยาวช่วงเรียนไม่เท่ากัน)")
                elif len({c.room_type for c in cs}) > 1:
                    skipped.append(f"{label} (ใช้ห้องต่างชนิดกัน)")
                elif not any(r.type == cs[0].room_type and r.capacity >= total for r in prob.rooms.values()):
                    skipped.append(f"{label} (ไม่มีห้องชนิด {cs[0].room_type} ที่จุรวมกัน {total} คนได้ จะเรียนรวมไม่ได้จริง)")
                elif len(explicit) > 1:
                    skipped.append(f"{label} (ข้อมูลกำหนดครูต่างกัน ต้องเป็นครูคนเดียว)")
                elif not pool:
                    skipped.append(f"{label} (ไม่มีครูที่สอนวิชานี้ได้ทั้งสองกลุ่ม)")
                # all_subjects only forces a merge where there is no other way: a determined (not auto-balanced) teacher
                # who would otherwise be over their own weekly capacity. A subject with several eligible teachers (like
                # ordinary department subjects) is left for the engine to split between groups the normal way.
                elif all_subjects and not force and not explicit and len(pool) > 1:
                    skipped.append(f"{label} (มีครูที่สอนได้ {len(pool)} คน ให้ระบบเลือกแบ่งกันสอนได้ ไม่ต้องบังคับเรียนรวม)")
                else:
                    tid = next(iter(explicit)) if explicit else next(iter(pool))
                    made.append((key, pair, cs, tid))
        if all_subjects and not force:
            from .assign import _caps
            by_teacher: dict = defaultdict(list)
            for item in made:
                by_teacher[item[3]].append(item)
            kept = []
            for tid, items in by_teacher.items():
                t = prob.teachers.get(tid)
                cap, _ = _caps(prob, t) if t else (0, {})
                nominal = prob.teacher_periods(tid)
                if t and nominal > cap:
                    kept += items
                else:
                    skipped += [f"{cs[0].subject} (ครู {t.name if t else tid} ไม่ขาดคาบ {nominal}/{cap} ไม่จำเป็นต้องเรียนรวม)" for _, _, cs, _ in items]
            made = kept
        made = [(key, pair, cs) for key, pair, cs, _ in made]
        if not made:
            no_common = "ไม่พบวิชา" if all_subjects else "ไม่พบวิชาสามัญ (รหัส 20000/20001/30000/30001" + (" และมีแต่คาบปฏิบัติ ไม่มีทฤษฎี" if only_practice else "") + ")"
            return None, no_common + " ที่คู่กลุ่มเหล่านี้ลงทะเบียนตรงกัน" + (f" · ข้ามเพราะ {'; '.join(skipped[:3])}" if skipped else "")
        ids = sorted(c.id for _, _, cs in made for c in cs)
        tags = {c.id: "JS:" + key + "@" + "+".join(pair) for key, pair, cs in made for c in cs}
        # a pair's copies of one subject must be cut into the same sessions, or they cannot be one class: when the data left them with
        # different block lengths (each group has its own budget of long sessions), both take the SHORTER one, which both can always place
        blocks = {}
        for _k, _pair, cs in made:
            blks = {max(1, c.block) for c in cs}
            if len(blks) > 1:
                blocks.update({c.id: min(blks) for c in cs})
        used = [pair for pair in sets if any(m[1] == pair for m in made)]
        pairs_txt = ", ".join(" + ".join(prob.groups[g].name for g in pair) for pair in used)
        periods = sum(cs[0].periods for _, _, cs in made)
        subjects = len({k for k, _, _ in made})
        what = "วิชา" if all_subjects else "วิชาสามัญ"
        return {"action": kind, "groups": sorted({g for pair in sets for g in pair}), "pairs": used, "only_practice": only_practice,
                "all_subjects": all_subjects, "force": force, "course_ids": ids, "tags": tags, "blocks": blocks,
                "key": f"{kind}:{'all' if all_subjects else 'std'}:{'|'.join('+'.join(x) for x in used)}",
                "text": f"{what} {subjects} วิชา" + (" (มีแต่คาบปฏิบัติ)" if only_practice else "") + f" เรียนรวมเป็นคู่ เวลาเดียวกัน ห้องเดียวกัน ครูคนเดียว: {pairs_txt} (รวม {periods} คาบต่อกลุ่ม)"
                        + (f" · ข้าม {len(skipped)} วิชา ({'; '.join(skipped[:2])})" if skipped else "")}, ""
    if kind == "course_teacher":
        # Handing courses to another teacher (from the "options when the timetable is incomplete" panel). A teacher who may already teach
        # them just takes over; one who may not needs grant=true, which writes that right into the data and says so in the condition.
        t = find_teacher(prob, a.get("teacher"))
        if t is None:
            return None, f"ไม่พบครู '{a.get('teacher')}'"
        cs = [prob.courses[i] for i in (a.get("course_ids") or []) if i in prob.courses]
        if not cs or len(cs) != len(set(a.get("course_ids") or [])):
            return None, "ไม่พบรายวิชาที่จะโอน"
        if any(c.joint for c in cs) and len({c.group_id for c in cs}) > 1 and len([c for c in cs if c.joint == cs[0].joint]) > 1:
            return None, "วิชาเรียนรวมต้องใช้ครูคนละคนในแต่ละกลุ่ม โอนทั้งหมดให้ครูคนเดียวไม่ได้"
        lack = [c for c in cs if c.candidates and t.id not in c.candidates]
        grant = bool(a.get("grant"))
        if lack and not grant:
            return None, f"ครู {t.name} ไม่มีสิทธิ์สอน {_course_label(prob, lack)} ตามข้อมูล (teach.csv) ต้องยืนยันการเพิ่มสิทธิ์สอนก่อน"
        ids = sorted(c.id for c in cs)
        what = _course_label(prob, cs)
        extra = f" · เพิ่มสิทธิ์สอนนอก teach.csv ({len(lack)} รายการ)" if lack else ""
        return {"action": kind, "course_ids": ids, "teacher": t.id, "grant": bool(lack), "key": f"{kind}:{','.join(ids)}",
                "text": f"โอนวิชา {what} รวม {sum(c.periods for c in cs)} คาบ ให้ครู {t.name}{extra}"}, ""
    # subject_advisor_only
    cs, err = _need_courses(prob, a, single=False)
    if err:
        return None, err
    plan, ids = {}, sorted(c.id for c in cs)
    for c in cs:
        g = prob.groups.get(c.group_id)
        adv = [i for i in (g.advisors if g else []) if i in prob.teachers]
        if not adv:
            return None, f"ยังไม่รู้ว่าใครเป็นครูที่ปรึกษาของกลุ่ม {g.name if g else c.group_id} บอกก่อน (เช่น ครูบังอรเป็นครูที่ปรึกษากลุ่ม {g.name if g else c.group_id})"
        allowed = [i for i in adv if not c.candidates or i in c.candidates]
        if not allowed:
            names = ", ".join(prob.teachers[i].name for i in adv)
            who = ", ".join(prob.teachers[i].name for i in c.candidates if i in prob.teachers) or "ไม่มี"
            return None, (f"ขัดกัน: ครูที่ปรึกษาของกลุ่ม {g.name} ({names}) ไม่มีสิทธิ์สอนวิชา {c.subject} ตามข้อมูล (ครูที่สอนได้: {who}) "
                          "ระบบไม่เขียนทับข้อมูลเอง แก้ที่ teach.csv หรือเปลี่ยนครูที่ปรึกษา")
        plan[c.id] = allowed
    return {"action": kind, "course_ids": ids, "plan": plan, "key": f"{kind}:{','.join(ids)}",
            "text": f"วิชา {_course_label(prob, cs)} ต้องสอนโดยครูที่ปรึกษาของกลุ่มเท่านั้น"}, ""


def _apply_new(prob: Problem, c: dict, rec: dict) -> Optional[dict]:
    kind, cfg = c["action"], prob.config
    if kind == "teacher_role":
        rec["changes"] = [[i, prob.teachers[i].role, prob.teachers[i].dept] for i in c["teachers"]]
        if all(prob.teachers[i].role == (c["role"] or prob.teachers[i].role) and prob.teachers[i].dept == (c["dept"] or prob.teachers[i].dept) for i in c["teachers"]):
            return None
        for i in c["teachers"]:
            t = prob.teachers[i]
            t.role, t.dept = c["role"] or t.role, c["dept"] or t.dept
    elif kind == "group_advisor":
        g = prob.groups[c["group"]]
        if g.advisors == c["teachers"]:
            return None
        rec["changes"] = [[g.id, list(g.advisors)]]
        g.advisors = list(c["teachers"])
    elif kind == "room_type":
        rec["changes"] = [[i, prob.rooms[i].type] for i in c["rooms"]]
        if all(t == c["type"] for _, t in rec["changes"]):
            return None
        for i in c["rooms"]:
            prob.rooms[i].type = c["type"]
    elif kind == "subject_type":
        rec["changes"] = [[i, prob.courses[i].room_type] for i in c["course_ids"]]
        if all(t == c["room_type"] for _, t in rec["changes"]):
            return None
        for i in c["course_ids"]:
            prob.courses[i].room_type = c["room_type"]
    elif kind == "teacher_hours":
        rec["changes"] = [[i, prob.teachers[i].min_per_week, prob.teachers[i].max_per_week] for i in c["teachers"]]
        moved = False
        for i in c["teachers"]:
            t = prob.teachers[i]
            if c["min"] is not None and t.min_per_week != c["min"]:
                t.min_per_week, moved = c["min"], True
            if c["max"] is not None and t.max_per_week != c["max"]:
                t.max_per_week, moved = c["max"], True
        if not moved:
            return None
    elif kind == "subject_joint":
        rec["changes"] = [[i, prob.courses[i].joint] for i in c["course_ids"]]
        if all(j == c["tag"] for _, j in rec["changes"]):
            return None
        for i in c["course_ids"]:
            prob.courses[i].joint = c["tag"]
    elif kind == "groups_joint_common":
        rec["changes"] = [[i, prob.courses[i].joint, prob.courses[i].block] for i in c["course_ids"]]
        if all(prob.courses[i].joint == c["tags"][i] for i in c["course_ids"]):
            return None
        for i in c["course_ids"]:
            prob.courses[i].joint = c["tags"][i]
            if i in (c.get("blocks") or {}):
                prob.courses[i].block = c["blocks"][i]
    elif kind == "teachers_even":
        rec["changes"] = [[t.id, t.even] for t in prob.teachers.values()]   # one even-group at a time: a newer one replaces it
        if {t.id for t in prob.teachers.values() if t.even} == set(c["teachers"]):
            return None
        for t in prob.teachers.values():
            t.even = t.id in c["teachers"]
    elif kind == "subject_same_teacher":
        rec["changes"] = [[i, prob.courses[i].same_teacher] for i in c["course_ids"]]
        if all(v for _, v in rec["changes"]):
            return None
        for i in c["course_ids"]:
            prob.courses[i].same_teacher = True
    elif kind == "soft_end":
        if cfg.soft_end == c["period"] - 1:
            return None
        rec["changes"] = [[cfg.soft_end]]
        cfg.soft_end = c["period"] - 1
    elif kind == "teacher_avoid":
        slots, _ = parse_slots(c["slots"], cfg)
        rec["changes"] = [[i, [list(x) for x in sorted(slots - prob.teachers[i].avoid)]] for i in c["teachers"]]
        if not any(add for _, add in rec["changes"]):
            return None
        for i in c["teachers"]:
            prob.teachers[i].avoid |= slots
    elif kind == "group_practice_limit":
        rec["changes"] = [[d, cfg.practice_cap.get(d)] for d in c["day_idx"]]
        new_kind = tuple(c["practice_kind"]) if c.get("practice_kind") else None
        if all(cfg.practice_cap.get(d) == c["limit"] for d in c["day_idx"]) and cfg.practice_kind == new_kind:
            return None
        rec["prev_kind"] = list(cfg.practice_kind) if cfg.practice_kind else None
        rec["kind"] = list(new_kind) if new_kind else None
        cfg.practice_kind = new_kind
        for d in c["day_idx"]:
            cfg.practice_cap[d] = c["limit"]
    elif kind == "teacher_every_day":
        rec["changes"] = [[i, prob.teachers[i].every_day] for i in c["teachers"]]
        if all(prob.teachers[i].every_day for i in c["teachers"]):
            return None
        for i in c["teachers"]:
            prob.teachers[i].every_day = True
    elif kind == "course_teacher":
        rec["changes"] = [[i, list(prob.courses[i].candidates), prob.courses[i].teacher_id, prob.courses[i].auto_teacher, prob.courses[i].advisor_only] for i in c["course_ids"]]
        rec["teacher"], rec["grant"] = c["teacher"], c.get("grant", False)
        for i in c["course_ids"]:
            course = prob.courses[i]
            if course.candidates and c["teacher"] not in course.candidates:
                course.candidates = list(course.candidates) + [c["teacher"]]
            course.teacher_id, course.auto_teacher = c["teacher"], False   # fixed: the assignment step leaves it alone
    else:  # subject_advisor_only
        rec["changes"] = [[i, list(prob.courses[i].candidates), prob.courses[i].teacher_id, prob.courses[i].auto_teacher, prob.courses[i].advisor_only] for i in c["course_ids"]]
        for i in c["course_ids"]:
            course = prob.courses[i]
            course.candidates, course.advisor_only = list(c["plan"][i]), True
            if course.teacher_id not in course.candidates:
                course.teacher_id, course.auto_teacher = course.candidates[0], True   # the assignment step rebalances it at the next run
            elif len(course.candidates) > 1:
                course.auto_teacher = True
    return rec


def _revert_new(prob: Problem, rec: dict) -> None:
    kind = rec["action"]
    if kind == "group_practice_limit" and "prev_kind" in rec:
        prob.config.practice_kind = tuple(rec["prev_kind"]) if rec["prev_kind"] else None
    for ch in rec.get("changes", []):
        if kind == "teacher_role" and ch[0] in prob.teachers:
            prob.teachers[ch[0]].role, prob.teachers[ch[0]].dept = ch[1], ch[2]
        elif kind == "group_advisor" and ch[0] in prob.groups:
            prob.groups[ch[0]].advisors = list(ch[1])
        elif kind == "room_type" and ch[0] in prob.rooms:
            prob.rooms[ch[0]].type = ch[1]
        elif kind == "subject_type" and ch[0] in prob.courses:
            prob.courses[ch[0]].room_type = ch[1]
        elif kind == "teacher_hours" and ch[0] in prob.teachers:
            prob.teachers[ch[0]].min_per_week, prob.teachers[ch[0]].max_per_week = ch[1], ch[2]
        elif kind in ("subject_joint", "groups_joint_common") and ch[0] in prob.courses:
            prob.courses[ch[0]].joint = ch[1]
            if len(ch) > 2:   # groups_joint_common also remembers the block length it had to equalise
                prob.courses[ch[0]].block = ch[2]
        elif kind == "teacher_every_day" and ch[0] in prob.teachers:
            prob.teachers[ch[0]].every_day = ch[1]
        elif kind == "group_practice_limit":
            if ch[1] is None:
                prob.config.practice_cap.pop(ch[0], None)
            else:
                prob.config.practice_cap[ch[0]] = ch[1]
        elif kind == "teachers_even" and ch[0] in prob.teachers:
            prob.teachers[ch[0]].even = ch[1]
        elif kind == "subject_same_teacher" and ch[0] in prob.courses:
            prob.courses[ch[0]].same_teacher = ch[1]
        elif kind == "soft_end":
            prob.config.soft_end = ch[0]
        elif kind == "teacher_avoid" and ch[0] in prob.teachers:
            prob.teachers[ch[0]].avoid -= {tuple(x) for x in ch[1]}
        elif kind in ("subject_advisor_only", "course_teacher") and ch[0] in prob.courses:
            c = prob.courses[ch[0]]
            c.candidates, c.teacher_id, c.auto_teacher, c.advisor_only = list(ch[1]), ch[2], ch[3], ch[4]


def _impact_new(prob: Problem, placements: list[Placement], a: dict) -> list[Placement]:
    """Blocks of the current timetable that a new-kind condition would force to move (facts alone move nothing)."""
    kind = a["action"]
    by_t = defaultdict(list)
    for pl in placements:
        by_t[prob.courses[pl.course_id].teacher_id].append(pl)
    if kind == "teacher_hours":
        out = []
        for i in a["teachers"]:
            n = sum(pl.length for pl in by_t.get(i, []))
            if (a["max"] is not None and n > a["max"]) or (a["min"] is not None and n < a["min"]):
                out += by_t.get(i, [])
        return out
    if kind in ("teachers_even", "subject_same_teacher"):
        return []   # decided when teachers are assigned: it moves no block of the current timetable until the next run
    if kind == "soft_end":
        return [pl for pl in placements if pl.start + pl.length > a["period"] - 1]
    if kind == "teacher_avoid":
        slots, _ = parse_slots(a["slots"], prob.config)
        return [pl for i in a["teachers"] for pl in by_t.get(i, []) if any(x in slots for x in pl.slots())]
    if kind == "teacher_every_day":
        return [pl for i in a["teachers"] if len({p.day for p in by_t.get(i, [])}) < prob.config.days for pl in by_t.get(i, [])]
    if kind == "group_practice_limit":
        by = defaultdict(lambda: defaultdict(list))
        for pl in placements:
            c = prob.courses[pl.course_id]
            if (c.practice or 0) > 0 and pl.day in a["day_idx"]:
                by[(c.group_id, pl.day)][c.id].append(pl)
        return [pl for cs in by.values() if len(cs) > a["limit"] for pls in cs.values() for pl in pls]
    if kind == "course_teacher":
        return [pl for pl in placements if pl.course_id in a["course_ids"] and prob.courses[pl.course_id].teacher_id != a["teacher"]]
    if kind == "subject_advisor_only":
        return [pl for pl in placements if pl.course_id in a["course_ids"] and prob.courses[pl.course_id].teacher_id not in a["plan"][pl.course_id]]
    if kind == "subject_joint":
        by = defaultdict(set)
        for pl in placements:
            if pl.course_id in a["course_ids"]:
                by[pl.index].add((pl.day, pl.start))
        return [pl for pl in placements if pl.course_id in a["course_ids"] and len(by[pl.index]) > 1]
    if kind == "groups_joint_common":
        by = defaultdict(set)
        for pl in placements:
            if pl.course_id in a["course_ids"]:
                by[(a["tags"][pl.course_id], pl.index)].add((pl.day, pl.start))
        return [pl for pl in placements if pl.course_id in a["course_ids"] and len(by[(a["tags"][pl.course_id], pl.index)]) > 1]
    if kind == "subject_type":
        return [pl for pl in placements if pl.course_id in a["course_ids"] and prob.rooms[pl.room_id].type != a["room_type"]]
    return []


def validate(prob: Problem, a: dict) -> tuple[Optional[dict], str]:
    """(clean action with its Thai sentence, "") or (None, why not)."""
    clean, err = _validate(prob, a)
    if clean and clean.get("text"):   # names in the data often start with the word themselves: "ครู ครูวรรณิศา"
        clean["text"] = re.sub(r"(ครู|ห้อง) \1(?=\S)", r"\1", clean["text"])
    return clean, err


def _validate(prob: Problem, a: dict) -> tuple[Optional[dict], str]:
    """Return (clean_action, error). Clean actions can be sent back to validate again and give the same result."""
    kind = a.get("action")
    cfg = prob.config
    if kind not in KINDS:
        return None, f"ไม่รู้จักคำสั่ง '{kind}'"
    if kind in NEW_KINDS:
        return _validate_new(prob, a)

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
    cs, err = _need_courses(prob, a, single=False)
    if err:
        return None, err
    if kind == "subject_pin" and len(cs) > 1 and not (cs[0].joint and len({c.joint for c in cs}) == 1):
        return None, f"วิชา '{a.get('subject')}' มี {len(cs)} กลุ่ม ระบุกลุ่มเรียนด้วย"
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
        for c2 in cs:
            t, g = prob.teachers.get(c2.teacher_id), prob.groups.get(c2.group_id)
            for who, bad in (("ครู", t.unavailable if t else set()), ("กลุ่มเรียน", g.unavailable if g else set()), ("ระบบ", cfg.blocked)):
                if slots & bad:
                    return None, f"ล็อกที่นี่ไม่ได้: {who}ไม่ว่างในช่วงเวลานั้น" + (f" ({g.name})" if who == "กลุ่มเรียน" and g else "")
        rng = f"คาบ {p}" if first == 1 else f"คาบ {p}–{p + first - 1}"
        times = f"{cfg.time_of(p - 1)}–{cfg.time_of(p - 1 + first)}"
        who = f"{cs[0].subject}ทั้ง {len({x.group_id for x in cs})} กลุ่ม" if len({x.group_id for x in cs}) > 1 else label + " "
        out = {"action": kind, "course_ids": ids, "day": DAY_NAMES[d], "period": p, "key": f"{kind}:{','.join(ids)}",
               "text": f"ย้าย{who}ไปวัน{DAY_NAMES[d]} {rng} ({times})"}
        end = a.get("period_to")
        if isinstance(end, int) and end - p + 1 != first:   # said "คาบ 3-5" for a 2-period block: say what will really happen
            out["period_to"] = end
            out["warn"] = f"ช่วงที่ระบุคือคาบ {p}–{end} ({end - p + 1} คาบ) แต่วิชานี้เรียนต่อเนื่อง {first} คาบ ระบบจะจัดให้เรียน {rng} ({times})"
        return out, ""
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
        src = copy.deepcopy(clean)
        rec = _apply_one(prob, clean, existing)
        if rec is None:
            skipped.append(clean["text"] + " (มีอยู่แล้ว)")
            continue
        rec["src"] = src   # the checked action itself: what puts this condition back after the files are read again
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
    if kind in NEW_KINDS:
        return _apply_new(prob, c, rec)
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
        d = day_index(c["day"])
        new = (d, c["period"] - 1)
        todo = [prob.courses[i] for i in c["course_ids"] if prob.courses[i].pin != new]
        if not todo:
            return None
        rec["changes"] = [[course.id, list(course.pin) if course.pin else None] for course in todo]
        for course in todo:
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
    if kind in NEW_KINDS:
        return _revert_new(prob, rec)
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
        if kind in NEW_KINDS:
            mine = _impact_new(prob, placements, a)
        elif kind in ("teacher_unavailable", "group_unavailable", "room_unavailable", "block_time", "subject_forbid"):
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
            mine = [pl for i in a["course_ids"] for pl in by_course.get(i, []) if pl.index == 0 and (pl.day, pl.start) != (d, a["period"] - 1)]
        for pl in mine:
            touched[(pl.course_id, pl.index)] = pl
        lines.append(f"{a['text']}: กระทบ {len(mine)} บล็อกในตารางตอนนี้" if mine else f"{a['text']}: ไม่กระทบตารางตอนนี้")
    groups = sorted({prob.groups[prob.courses[k[0]].group_id].name for k in touched if prob.courses[k[0]].group_id in prob.groups})
    teachers = sorted({prob.teachers[prob.courses[k[0]].teacher_id].name for k in touched if prob.courses[k[0]].teacher_id in prob.teachers})
    return {"blocks": len(touched), "periods": sum(p.length for p in touched.values()),
            "groups": groups[:6], "groups_total": len(groups), "teachers": teachers[:6], "teachers_total": len(teachers), "lines": lines}
