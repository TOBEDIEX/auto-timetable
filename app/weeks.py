"""Changes for ONE calendar week on top of the timetable (the weekly pattern that repeats every week).

The base timetable is never touched: a week's changes are kept as a short list ("move this block", "swap these two", "cancel this
block", "make up a cancelled block") and applied to a copy whenever that week is shown. A cancelled block stays on the list of
คาบค้างสอน (`owed`) until a make-up names it; the make-up may be in the same week or any other. Every change is checked with the same hard rules the solver and the manual
edit use, so a week can never be given a teacher / room / group clash that the base does not have.

A change is tied to the timetable (run) it was made on: after a new timetable is generated the old changes no longer describe it, so
they are not applied (the page says so).  After a manual edit of the base the changes are re-checked every time: one that no longer
fits is listed with its reasons and skipped, never forced.
"""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Optional

from . import editing
from .model import DAY_NAMES, Placement, Problem

KINDS = ("move", "swap", "cancel", "makeup")
NOTE_MAX = 200
MAKEUP_BASE = 1000   # the index of a make-up block: never the index of a block of the main timetable, so the two can sit in one week


class WeekError(Exception):
    """A request that cannot be honoured; the message is shown to the user (Thai)."""


def monday_of(text) -> str:
    """Any date inside the week -> that week's Monday as YYYY-MM-DD. Anything that is not a plausible date is refused."""
    try:
        d = dt.date.fromisoformat(str(text).strip()[:10])
    except ValueError:
        raise WeekError("วันที่ไม่ถูกต้อง (ใช้รูปแบบ ปปปป-ดด-วว)")
    if not 2000 <= d.year <= 2100:
        raise WeekError("ปีของวันที่ไม่สมเหตุสมผล")
    return (d - dt.timedelta(days=d.weekday())).isoformat()


def week_label(monday: str) -> str:
    d = dt.date.fromisoformat(monday)
    return f"{d.day}/{d.month}/{d.year + 543} – {(d + dt.timedelta(days=4)).day}/{(d + dt.timedelta(days=4)).month}/{(d + dt.timedelta(days=4)).year + 543}"


def week_dates(monday: str) -> tuple[str, str]:
    """(Monday, Friday) as d/m/yyyy in the Buddhist era, for the header of a printed week."""
    a = dt.date.fromisoformat(monday)
    b = a + dt.timedelta(days=4)
    return f"{a.day}/{a.month}/{a.year + 543}", f"{b.day}/{b.month}/{b.year + 543}"


def _cancel(prob: Problem, placements: list[Placement], course_id: str, index: int):
    pl = editing.find_unit(placements, course_id, index)
    if pl is None:
        return placements, ["ไม่พบบล็อกนี้ในตาราง"]
    gone = {id(m) for m in editing._members(prob, placements, pl)}   # a joint class is one session for several groups: all of it goes
    return [p for p in placements if id(p) not in gone], []


def _makeup(prob: Problem, placements: list[Placement], item: dict):
    """Put a cancelled block back, in this week, at (day, start). A joint class comes back as one: every group's half, one room."""
    blocks = list(item["blocks"])
    if not blocks or any(cid not in prob.courses for cid in blocks):
        return placements, ["ไม่พบวิชาของคาบที่จะชดเชย"]
    idx = int(item["index"])
    if any(p.course_id in blocks and p.index == idx for p in placements):
        return placements, ["ลงชดเชยคาบนี้ไว้แล้วในสัปดาห์นี้"]
    day, start, length = int(item["day"]), int(item["start"]), int(item["length"])
    # added first (where it will go), then checked by the same move rule as every manual edit: _occupancy leaves the block itself out
    with_new = placements + [Placement(cid, idx, day, start, length, "") for cid in blocks]
    new, errs = editing.move(prob, with_new, blocks[0], idx, day, start, item.get("room_id") or None)
    return (placements, errs) if errs else (new, [])


def apply_one(prob: Problem, placements: list[Placement], item: dict):
    """(new placements, [reasons it cannot be done])."""
    k = item.get("kind")
    if k == "makeup":
        return _makeup(prob, placements, item)
    if k == "move":
        return editing.move(prob, placements, item["course_id"], int(item["index"]), int(item["day"]), int(item["start"]), item.get("room_id") or None)
    if k == "swap":
        return editing.swap(prob, placements, item["course_id"], int(item["index"]), item["course_id2"], int(item["index2"]))
    if k == "cancel":
        return _cancel(prob, placements, item["course_id"], int(item["index"]))
    return placements, ["ชนิดการแก้ไม่ถูกต้อง"]


def effective(prob: Problem, base: list[Placement], items: list[dict]):
    """The week's timetable: the base with every change that still fits applied in the order they were made.
    Returns (placements, [{id, ok, errors}])."""
    cur, report = list(base), []
    for it in items:
        try:
            new, errs = apply_one(prob, cur, it)
        except (KeyError, TypeError, ValueError):
            new, errs = cur, ["ข้อมูลการแก้ไขเสียหาย"]
        if errs:
            report.append({"id": it["id"], "ok": False, "errors": errs})
        else:
            cur = new
            report.append({"id": it["id"], "ok": True, "errors": []})
    return cur, report


def _cancelled_unit(prob: Problem, base: list[Placement], cancel: dict) -> list[Placement]:
    """The blocks of the main timetable a cancel took away (a joint class: every group's half)."""
    pl = editing.find_unit(base, cancel["course_id"], int(cancel["index"]))
    return editing._members(prob, base, pl) if pl else []


def _makeup_of(items: list[dict], cancel_id: str) -> Optional[dict]:
    return next((x for x in items if x.get("kind") == "makeup" and x.get("of") == cancel_id), None)


def owed(prob: Problem, base: list[Placement], items: list[dict]) -> list[dict]:
    """คาบค้างสอน: every cancelled block that has no make-up yet, oldest week first."""
    out = []
    for it in sorted((x for x in items if x.get("kind") == "cancel"), key=lambda x: x["week"]):
        if _makeup_of(items, it["id"]):
            continue
        unit = _cancelled_unit(prob, base, it)
        if not unit:
            continue
        c = prob.courses[unit[0].course_id]
        out.append({"id": it["id"], "week": it["week"], "label": week_label(it["week"]), "note": it.get("note", ""),
                    "course_id": c.id, "code": c.code or c.id, "subject": c.subject, "length": unit[0].length,
                    "group_id": c.group_id, "groups": " + ".join(prob.groups[prob.courses[p.course_id].group_id].name for p in unit),
                    "teacher": " + ".join(dict.fromkeys(prob.teachers[prob.courses[p.course_id].teacher_id].name for p in unit))})
    return out


def _makeup_item(prob: Problem, body: dict, base: list[Placement], items: list[dict]) -> dict:
    cancel = next((x for x in items if x.get("kind") == "cancel" and x.get("id") == str(body.get("of", ""))), None)
    if cancel is None:
        raise WeekError("ไม่พบคาบที่ยกเลิกไว้ (อาจถูกลบไปแล้ว)")
    if _makeup_of(items, cancel["id"]):
        raise WeekError("คาบนี้ลงชดเชยไว้แล้ว ถ้าจะเปลี่ยนเวลา ให้ลบการชดเชยเดิมก่อน")
    unit = _cancelled_unit(prob, base, cancel)
    if not unit:
        raise WeekError("คาบที่ยกเลิกไม่อยู่ในตารางหลักแล้ว")
    blocks = [p.course_id for p in unit]
    used = [int(x["index"]) for x in items if x.get("kind") == "makeup" and set(x.get("blocks", [])) & set(blocks)]
    out = {"id": uuid.uuid4().hex[:10], "kind": "makeup", "week": monday_of(body.get("week", "")), "note": str(body.get("note", "")).strip()[:NOTE_MAX],
           "of": cancel["id"], "of_week": cancel["week"], "course_id": blocks[0], "index": max(used, default=MAKEUP_BASE - 1) + 1,
           "blocks": blocks, "length": unit[0].length}
    try:
        out["day"], out["start"] = int(body["day"]), int(body["start"])
    except (KeyError, TypeError, ValueError):
        raise WeekError("ข้อมูลไม่ครบ")
    if body.get("room_id"):
        out["room_id"] = str(body["room_id"])
    return out


def _group_days(prob: Problem, placements: list[Placement]) -> dict:
    """{(group, day): set of periods the group sits in class}."""
    out: dict = {}
    for p in placements:
        out.setdefault((prob.courses[p.course_id].group_id, p.day), set()).update(range(p.start, p.start + p.length))
    return out


def unnatural_change(prob: Problem, before: list[Placement], after: list[Placement]) -> Optional[str]:
    """Why `after` gives some group a day nobody would really study, where `before` did not (None = every changed day still reads like a
    normal day). Team rule: a timetable must be one people can really follow, so a move / swap / make-up must, for every group day it
    touches, (1) not add an idle gap between classes (09-11 then again at 16:00 is refused; lunch is not a gap), (2) not make the day end
    after 16:00 later than it already did, (3) on a day that had no class, start the morning or the afternoon. The block is never split.
    Only made WORSE is refused: a day the main timetable already has stays as it is. Facts about the day, not a score."""
    from .solvers.common import late_from
    cfg = prob.config
    late = late_from(cfg)
    starts = {0} | {p + 1 for p in cfg.break_set()}
    gaps = lambda s: 0 if not s else (max(cfg.rank(q) for q in s) - min(cfg.rank(q) for q in s) + 1) - len(s)
    b, a = _group_days(prob, before), _group_days(prob, after)
    for key in sorted(set(b) | set(a), key=lambda k: (k[1], k[0])):
        old, new = b.get(key, set()), a.get(key, set())
        if old == new or not new:
            continue
        name, day = prob.groups[key[0]].name, DAY_NAMES[key[1]]
        if not old and min(new) not in starts:
            return f"กลุ่ม {name} ไม่มีเรียนวัน{day} ถ้าจะลงต้องเริ่มคาบแรกของเช้าหรือบ่าย ไม่ให้มาเรียนคาบเดียวกลางวัน"
        if gaps(new) > gaps(old):
            return f"กลุ่ม {name} จะมีคาบว่างคั่นกลางวัน{day} (ต้องอยู่ติดกับคาบที่เรียนอยู่แล้ว)"
        if max(new) + 1 > late and max(new) > max(old, default=-1):
            return f"กลุ่ม {name} จะเลิกหลัง 16:00 วัน{day} ซึ่งปกติวันนั้นไม่ได้เรียนถึงเวลานั้น"
    return None


def unnatural(prob: Problem, placements: list[Placement], blocks: list[str], day: int, start: int, length: int) -> Optional[str]:
    """unnatural_change for adding `blocks` (one block each, e.g. a make-up) at (day, start) to `placements`."""
    added = [Placement(cid, MAKEUP_BASE - 1, day, start, length, "") for cid in blocks]
    return unnatural_change(prob, placements, placements + added)


def move_options(prob: Problem, cur: list[Placement], pl: Placement) -> list[list]:
    """[[day, start, room, why_not_natural or None]]: every legal place for `pl` in this week, the natural ones first."""
    out = []
    for d, s, room in editing.options_for(prob, cur, pl):
        new, _errs = editing.move(prob, cur, pl.course_id, pl.index, d, s, room)
        out.append([d, s, room, unnatural_change(prob, cur, new)])
    return sorted(out, key=lambda x: x[3] is not None)


def makeup_options(prob: Problem, base: list[Placement], items: list[dict], week: str, cancel_id: str) -> list[list]:
    """[[day, start, room, why_not_natural or None]] where the cancelled block can be made up in `week` without breaking any hard
    rule; the natural ones (why = None) first."""
    mon = monday_of(week)
    probe = _makeup_item(prob, {"of": cancel_id, "week": mon, "day": 0, "start": 0}, base, items)
    cur, _rep = effective(prob, base, [x for x in items if x["week"] == mon])
    out = []
    for d in range(prob.config.days):
        for s in range(prob.config.periods):
            new, errs = _makeup(prob, cur, {**probe, "day": d, "start": s})
            if not errs:
                out.append([d, s, editing.find_unit(new, probe["course_id"], probe["index"]).room_id, unnatural_change(prob, cur, new)])
    return sorted(out, key=lambda x: x[3] is not None)


def clean_item(prob: Problem, body: dict, base: Optional[list[Placement]] = None, items: Optional[list[dict]] = None) -> dict:
    """The change as it will be stored, or WeekError. (Whether it FITS is decided by trying it: see add_change.)
    A make-up needs the main timetable and the changes so far (`base`, `items`): it names the cancel it makes up for."""
    kind = str(body.get("kind", ""))
    if kind not in KINDS:
        raise WeekError("ชนิดการแก้ไม่ถูกต้อง")
    if kind == "makeup":
        return _makeup_item(prob, body, base or [], list(items or []))
    out = {"id": uuid.uuid4().hex[:10], "kind": kind, "week": monday_of(body.get("week", "")), "note": str(body.get("note", "")).strip()[:NOTE_MAX]}
    try:
        out["course_id"], out["index"] = str(body["course_id"]), int(body["index"])
        if kind == "move":
            out["day"], out["start"] = int(body["day"]), int(body["start"])
            if body.get("room_id"):
                out["room_id"] = str(body["room_id"])
        if kind == "swap":
            out["course_id2"], out["index2"] = str(body["course_id2"]), int(body["index2"])
    except (KeyError, TypeError, ValueError):
        raise WeekError("ข้อมูลไม่ครบ")
    if out["index"] >= MAKEUP_BASE or out.get("index2", 0) >= MAKEUP_BASE:
        raise WeekError("คาบชดเชยย้าย สลับ หรือยกเลิกไม่ได้ ให้ลบการชดเชยแล้วลงใหม่")
    for cid in (out["course_id"], out.get("course_id2", out["course_id"])):
        if cid not in prob.courses:
            raise WeekError("ไม่พบวิชานี้")
    return out


def add_change(prob: Problem, base: list[Placement], items: list[dict], new: dict):
    """Try `new` on top of the week's existing changes. Returns the placements of the week after it; raises WeekError with the reasons if
    it does not fit (nothing is stored then)."""
    week_items = [x for x in items if x["week"] == new["week"]]
    cur, _rep = effective(prob, base, week_items)
    after, errs = apply_one(prob, cur, new)
    if errs:
        raise WeekError("; ".join(errs))
    if new["kind"] in ("move", "swap", "makeup"):   # a cancel is a fact (the teacher is away); everything placed by hand must stay natural
        why = unnatural_change(prob, cur, after)
        if why:
            raise WeekError(why)
    return after


def week_summary(prob: Problem, items: list[dict]) -> list[dict]:
    """[{week, label, changes}] newest week first, for the list of weeks that have changes."""
    by: dict = {}
    for it in items:
        by[it["week"]] = by.get(it["week"], 0) + 1
    return [{"week": w, "label": week_label(w), "changes": n} for w, n in sorted(by.items(), reverse=True)]


def describe(prob: Problem, it: dict) -> str:
    from .model import DAY_SHORT
    c = prob.courses.get(it.get("course_id"))
    name = f"{c.subject} ({prob.groups[c.group_id].name})" if c else "?"
    if it["kind"] == "cancel":
        return f"ยกเลิก {name}"
    if it["kind"] == "makeup":
        groups = " + ".join(prob.groups[prob.courses[b].group_id].name for b in it.get("blocks", []) if b in prob.courses) or "?"
        return f"ชดเชย {c.subject if c else '?'} ({groups}) {it['length']} คาบ ไป {DAY_SHORT[it['day']]}{it['start'] + 1} · ที่ยกเลิกสัปดาห์ {week_label(it['of_week'])}"
    if it["kind"] == "move":
        return f"ย้าย {name} ไป {DAY_SHORT[it['day']]}{it['start'] + 1}"
    c2 = prob.courses.get(it.get("course_id2"))
    return f"สลับ {name} กับ {c2.subject} ({prob.groups[c2.group_id].name})" if c2 else f"สลับ {name}"
