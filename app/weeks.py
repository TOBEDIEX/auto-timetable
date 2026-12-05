"""Changes for ONE calendar week on top of the timetable (the weekly pattern that repeats every week).

The base timetable is never touched: a week's changes are kept as a short list ("move this block", "swap these two", "cancel this
block") and applied to a copy whenever that week is shown. Every change is checked with the same hard rules the solver and the manual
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
from .model import Placement, Problem

KINDS = ("move", "swap", "cancel")
NOTE_MAX = 200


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


def apply_one(prob: Problem, placements: list[Placement], item: dict):
    """(new placements, [reasons it cannot be done])."""
    k = item.get("kind")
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


def clean_item(prob: Problem, body: dict) -> dict:
    """The change as it will be stored, or WeekError. (Whether it FITS is decided by trying it: see add_change.)"""
    kind = str(body.get("kind", ""))
    if kind not in KINDS:
        raise WeekError("ชนิดการแก้ไม่ถูกต้อง")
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
    if it["kind"] == "move":
        return f"ย้าย {name} ไป {DAY_SHORT[it['day']]}{it['start'] + 1}"
    c2 = prob.courses.get(it.get("course_id2"))
    return f"สลับ {name} กับ {c2.subject} ({prob.groups[c2.group_id].name})" if c2 else f"สลับ {name}"
