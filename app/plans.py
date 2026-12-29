"""Two or three ways to carry out one chat order, tried on copies and set side by side.

`variants` lists the ways that really differ for this order: disturb as little as possible, let another teacher take the classes (or, when nobody
may, treat the request as a wish), and a whole new timetable. `facts` measures a finished try against the timetable in use: what does not fit, who
is affected, what the days look like. `rank` picks the one to put first by fixed rules and says why in numbers. Every figure is counted by code from
the timetables; the language model only reads the order. Nothing here changes the data or the timetable.
"""
from __future__ import annotations

import re
from collections import defaultdict

from . import weeks
from .model import DAY_NAMES
from .shortfall import teacher_capacity, teacher_load

_WORD = r"(?:แผน(?!ก)|ทางเลือก|ทางออก)"
_COUNT = r"(?:หลาย|สัก|กี่|[1-9]|สอง|สาม|ถึง|[–-]|\s)*"
_TAIL = re.compile(r"\s*(?:แล้ว)?\s*(?:ช่วย|ขอ|มี|เสนอ|ลอง|ดู|อยากได้|อยากเห็น|เทียบ|\s)*" + _COUNT + _WORD + r"\s*(?:ให้|อะไร|ไหน|ไหม|มั้ย|บ้าง|หน่อย|ที|เลือก|มา|ด้วย|ดู|เทียบ|กัน|ครับ|ค่ะ|คะ|\s)*[?？]*\s*$"
                   r"|\s*(?:ควร|จะ)*\s*(?:ทำ|จัด|แก้)(?:ยังไง|ไง|อย่างไร)ดี\s*(?:ครับ|ค่ะ|คะ)?[?？]*\s*$")
_HEAD = re.compile(r"^\s*(?:ช่วย|ขอ|เสนอ|ลอง|อยากได้|มี|\s)*" + _COUNT + _WORD + r"\s*(?:ให้|สำหรับ|กรณี(?:ที่)?|เมื่อ|เรื่อง|หน่อย|\s)*")


def asked(text: str) -> tuple[bool, str]:
    """(did the user ask for several plans, the order without those words)."""
    for rx in (_TAIL, _HEAD):
        m = rx.search(text)
        if m and m.group(0).strip():
            rest = (text[:m.start()] + text[m.end():]).strip()
            return True, re.sub(r"^(?:ถ้า|หาก|สมมติ(?:ว่า)?)\s*", "", rest)
    return False, text


def _hit(prob, placements, slots) -> int:
    """Periods of these placements that lie in the slots."""
    return sum(1 for p in placements for x in p.slots() if x in slots)


def _new_times(old, prob, tid: str) -> set:
    """Times this teacher lost to the order."""
    return prob.teachers[tid].unavailable - (old.teachers[tid].unavailable if tid in old.teachers else set())


def _cover(old, placements, tid: str, slots: set):
    """Whole classes that sit in those times, each handed to a teacher who may already teach it and has room for it. [] = nobody."""
    ids = sorted({p.course_id for p in placements if old.courses[p.course_id].teacher_id == tid and any(x in slots for x in p.slots())})
    cs = [old.courses[i] for i in ids]
    if not cs or any(c.joint for c in cs):
        return []
    plus, to = defaultdict(int), defaultdict(list)
    for c in sorted(cs, key=lambda c: -c.periods):
        best = None
        for t in weeks.eligible_teachers(old, c.id):
            if t == tid or t not in old.teachers:
                continue
            mine = [p for p in placements if p.course_id == c.id]
            after, cap = teacher_load(old, t) + plus[t] + c.periods, teacher_capacity(old, t)
            if after > cap or any(x in old.teachers[t].unavailable for p in mine for x in p.slots()):
                continue
            key = (t not in to, after / max(1, cap), t)
            best = min(best, key) if best else key
        if best is None:
            return []
        plus[best[2]] += c.periods
        to[best[2]].append(c.id)
    return [{"action": "course_teacher", "teacher": t, "course_ids": xs} for t, xs in sorted(to.items())]


def variants(old, sim: dict, base: list) -> list[dict]:
    """[{"id", "title", "why", "commands", "fresh", "watch"}] for a simulated order; fewer than two = there is nothing to choose between."""
    if not sim["regenerate"] or not sim["has_schedule"]:
        return []
    cmds = sim["commands"]
    new = {"id": "fresh", "title": "จัดใหม่ทั้งตาราง", "why": "หาที่ลงใหม่ให้ทุกช่วง ได้ตารางที่เกลี่ยใหม่หมด แลกกับการที่หลายคนต้องเปลี่ยนเวลา", "commands": cmds, "fresh": True}
    if sim["fresh"]:
        return [new]
    out = [{"id": "least", "title": "ย้ายให้น้อยที่สุด", "why": "คงตารางเดิมไว้ ย้ายเฉพาะช่วงที่จำเป็น", "commands": cmds, "fresh": False}]
    off = [c for c in cmds if c.get("action") == "teacher_unavailable"]
    if len(off) == 1 and sim["files"] is None:
        c, tid = off[0], off[0]["teacher"]
        slots = _new_times(old, sim["problem"], tid)
        mine = [p for p in base if old.courses[p.course_id].teacher_id == tid]
        if _hit(old, mine, slots):   # otherwise the teacher has no class then: nothing to hand over
            name = old.teachers[tid].name
            give = _cover(old, base, tid, slots)
            if give:
                who = ", ".join(old.teachers[g["teacher"]].name for g in give)
                out.append({"id": "cover", "title": "ให้ครูคนอื่นสอนแทน", "why": f"โอนวิชาที่ติดช่วงนั้นของ{name} ให้ {who} ซึ่งมีสิทธิ์สอนและยังรับไหว", "commands": cmds + give, "fresh": False})
            else:
                out.append({"id": "wish", "title": f"ให้{name}เข้าสอนเท่าที่จำเป็น", "why": "ถือเป็นคำขอ ไม่ใช่ข้อห้าม: ระบบเลี่ยงช่วงนั้นให้มากที่สุด แต่อาจยังเหลือบางคาบ",
                            "commands": [{"action": "teacher_avoid", "teacher": tid, "slots": x["slots"]} if x is c else x for x in cmds], "fresh": False,
                            "watch": {"teacher": tid, "slots": sorted(slots)}})
    return out + [new]


def _span(cfg, day, start, n) -> str:
    return f"{DAY_NAMES[day]} {start + 1}" + (f"–{start + n}" if n > 1 else "")


def facts(old, old_run, prob, run, watch=None) -> dict:
    """One tried plan against the timetable in use."""
    was, now = {(p.course_id, p.index): p for p in old_run.placements}, {(p.course_id, p.index): p for p in run.placements}
    # the pieces of one class are alike: only times that are really gone or new count, not which piece carries which number
    times = lambda d: _by_course(d)
    a, b = times(was), times(now)
    moved, rooms, teachers, groups, lines = 0, 0, set(), set(), []
    for cid in sorted(set(a) | set(b)):
        o, n = old.courses.get(cid), prob.courses.get(cid)
        c = n or o
        gone, come = sorted(k for k in a.get(cid, {}) if k not in b.get(cid, {})), sorted(k for k in b.get(cid, {}) if k not in a.get(cid, {}))
        room = [k for k in a.get(cid, {}) if k in b.get(cid, {}) and a[cid][k] != b[cid][k]]
        swap = bool(o and n and o.teacher_id != n.teacher_id)
        if not gone and not come and not room and not swap:
            continue
        moved += max(len(gone), len(come))
        rooms += len(room)
        groups.add(c.group_id)
        teachers |= {x.teacher_id for x in (o, n) if x and x.teacher_id}
        g = prob.groups[c.group_id].name if c.group_id in prob.groups else c.group_id
        bits = []
        if gone or come:
            bits.append((", ".join(_span(prob.config, *k) for k in gone) or "ยังไม่มีที่ลง") + " → " + (", ".join(_span(prob.config, *k) for k in come) or "วางไม่ได้"))
        if swap:
            bits.append(f"ครู {_tn(old, o.teacher_id)} → {_tn(prob, n.teacher_id)}")
        if room and not (gone or come):
            bits.append("เปลี่ยนห้อง: " + ", ".join(f"{_rn(old, a[cid][k])} → {_rn(prob, b[cid][k])}" for k in room[:2]))
        lines.append(f"{c.subject or c.code} · {g}: " + " · ".join(bits))
    demand = sum(c.periods for c in prob.courses.values())
    left = 0
    if watch:
        slots = {tuple(x) for x in watch["slots"]}
        left = _hit(prob, [p for p in run.placements if prob.courses[p.course_id].teacher_id == watch["teacher"]], slots)
    m0, m1 = old_run.metrics, run.metrics
    return {"missing": demand - sum(p.length for p in run.placements), "conflicts": run.verification["conflicts"], "moved": moved, "rooms": rooms, "blocks": len(run.placements),
            "teachers": len(teachers), "groups": len(groups), "students": sum(prob.groups[g].size for g in groups if g in prob.groups),
            "idle": m1["idle_periods"], "idle_before": m0["idle_periods"], "late": m1["late_group_days"], "late_before": m0["late_group_days"],
            "left": left, "same": hash(tuple(lines)), "changes": lines[:12], "changes_total": len(lines), "seconds": run.seconds}


def _by_course(placed: dict) -> dict:
    out: dict = defaultdict(dict)
    for (cid, _i), p in placed.items():
        out[cid][(p.day, p.start, p.length)] = p.room_id
    return out


def _tn(prob, i) -> str:
    return prob.teachers[i].name if i in prob.teachers else "ยังไม่ระบุ"


def _rn(prob, i) -> str:
    return prob.rooms[i].name if i in prob.rooms else str(i)


def rank(rows: list[dict]) -> tuple[str, dict]:
    """(id of the plan to put first, {id: the reason in numbers}). rows = [{"id", **facts}]. Order of the rules: no clash, everything placed, the order
    carried out in full, then the fewest people affected, then the fewest gaps in the groups' days."""
    key = lambda r: (r["conflicts"], r["missing"], r["left"], r["teachers"] + r["groups"], r["moved"], r["idle"])
    best = min(rows, key=key)
    why = {}
    for r in rows:
        whole = "วางครบ ไม่มีคาบชน" if not r["missing"] and not r["conflicts"] else " · ".join(([f"วางไม่ได้ {r['missing']} คาบ"] if r["missing"] else []) + ([f"คาบชน {r['conflicts']} จุด"] if r["conflicts"] else []))
        s = [whole]
        if r["left"]:
            s.append(f"แต่ยังต้องเข้าสอนช่วงที่ขอไว้ {r['left']} คาบ")
        elif any(x["left"] for x in rows):
            s.append("ทำตามที่สั่งครบ")
        size = lambda x: x["teachers"] + x["groups"]
        if r is best:
            if len(rows) > 1 and all(size(r) <= size(x) for x in rows):
                s.append("กระทบคนน้อยที่สุด")
        else:
            good = [f"{w}น้อยกว่าแผนที่แนะนำ {best[k] - r[k]} {u}" for k, w, u in (("idle", "คาบว่างคั่น", "คาบ"), ("late", "วันที่เลิกเย็น", "วัน")) if r[k] < best[k]]
            n = size(r) - size(best)
            if n < 0:
                good.append(f"กระทบน้อยกว่า {-n} ราย (ครูและกลุ่ม)")
            s += good
            if n > 0:
                s.append(("แต่" if good else "") + f"กระทบมากกว่าแผนที่แนะนำ {n} ราย (ครูและกลุ่ม)")
        why[r["id"]] = " · ".join(s)
    return best["id"], why
