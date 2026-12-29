"""Thai request -> condition actions WITHOUT a language model (used when no LLM is configured or it is unavailable).

It finds real names from the data (teachers, groups, rooms, subjects) in the sentence, reads days / periods / clock times
("9 โมง", "หลัง 17:00", "ช่วงบ่าย", "คาบ 3-5", "จันทร์ถึงศุกร์"), and fills the same structured actions the model would produce.
Everything it returns still goes through conditions.validate, so a wrong guess is rejected or shown on the confirm screen.

parse(prob, text) -> (actions, need)
  need is a short Thai question when the sentence is understood but incomplete (e.g. no day given), else None.
"""
from __future__ import annotations

import re

from .model import DAY_NAMES, Problem

_DAY = r"(จันทร์|อังคาร|พุธ|พฤหัสบดี|พฤหัส|ศุกร์|เสาร์|อาทิตย์)"
_DAY_IDX = {"จันทร์": 0, "อังคาร": 1, "พุธ": 2, "พฤหัสบดี": 3, "พฤหัส": 3, "ศุกร์": 4, "เสาร์": 5, "อาทิตย์": 6}
_ALL_DAYS = r"ทุกวัน|ทั้งสัปดาห์|ทั้งอาทิตย์|ตลอดสัปดาห์|ทุกๆวัน|ตลอดเทอม|ตลอดภาคเรียน|ตลอดปีการศึกษา|ตลอดไป"
KW_UNAVAIL = r"ไม่ว่าง|ต้องการเวลาว่าง|อยากได้เวลาว่าง|ขอเวลาว่าง|ขอว่าง|ไม่สะดวก|ติดธุระ|ไม่มา|(?<!เว)(?:ลา(?:ป่วย|กิจ|พักร้อน)|ลา(?![ก-ฮ]))|ไปอบรม|ไปราชการ|ไปสัมมนา|ว่างไม่ได้|ไม่สามารถ(?:มา|สอน|ทำการสอน)|สอนไม่ได้|มาไม่ได้|ห้ามสอน|ไม่ให้สอน"
KW_LEAVE = r"(?<!เว)(?:ลา(?:ป่วย|กิจ|พักร้อน)|ลา(?![ก-ฮ]))|ไปอบรม|ไปราชการ|ไปสัมมนา|ไม่มา"   # "ลา" inside "เวลา" (time) is not a leave
KW_CLOSE = r"ปิด|ใช้ไม่ได้|ซ่อม|เสีย|งดใช้|ไม่เปิด|ไม่สามารถใช้|ใช้งานไม่ได้"
KW_BLOCK = r"ปิด|ห้ามจัด|ไม่จัด|ไม่ให้จัด|งดเรียน|ไม่เรียน|หยุดเรียน|เลิกไม่เกิน|ห้ามเรียน|ห้ามมี|ไม่อยากให้มี|ไม่ต้องการให้มี|ไม่ให้มี|อย่าให้มี|ไม่ต้องมี"
KW_JOINT = r"เรียนรวม|เรียนพร้อมกัน|รวมกลุ่มเรียน"
KW_FORBID = r"ไม่จัด|ห้ามจัด|ไม่ให้จัด|ไม่ให้เรียน|ห้ามเรียน|ห้ามอยู่|ไม่เรียน"
KW_PIN = r"ล็อก|ล็อค|กำหนดให้เรียน|กำหนดให้เริ่ม|ให้เริ่มเรียน|ต้องเรียน|ให้เรียน|ย้าย(?:วิชา)?.{0,40}?ไป(?:เรียน)?|เรียน.{0,15}เสมอ"
TITLE = r"(?:ครู|อาจารย์|อ\.)"


# ------------------------------------------------------------------ entities found in the sentence
def _title_free(name: str) -> str:
    return re.sub(r"^(ครู|อาจารย์|อ\.|คุณครู|ห้องเรียน|ห้อง|กลุ่ม)\s*", "", str(name or "").strip())


def _best(items, text, prefix_re, min_len=2, bare=False):
    """items = [(id, name)] -> list of (id, position) found in text, longest names first, no overlaps."""
    cands = []
    for iid, name in items:
        core = _title_free(name)
        if len(core) < min_len:
            continue
        pat = (prefix_re + r"\s*" if prefix_re else "") + re.escape(core)
        flags = re.I
        m = re.search(pat, text, flags)
        if m is None and bare and len(core) >= 4:
            m = re.search(re.escape(core), text, flags)
        if m:
            cands.append((len(core), m.start(), m.end(), iid))
    cands.sort(key=lambda x: (-x[0], x[1]))
    taken, out = [], []
    for ln, s, e, iid in cands:
        if any(not (e <= ts or s >= te) for ts, te in taken):
            continue
        taken.append((s, e))
        out.append((iid, s))
    return sorted(out, key=lambda x: x[1])


_PERSON_TITLE = r"^(?:นางสาว|น\.ส\.|นาง|นาย|ดร\.|ผศ\.|รศ\.|ศ\.|ว่าที่\s*ร\.?ต\.?)\s*"


def find_teachers(prob, text):
    """Teachers named in the text: by name (with or without the title written in the data: "ครูสุภาดา" finds "นางสาวสุภาดา คำตา")
    or by the id written in the file ("T05", "TX06")."""
    found = _best([(t.id, t.name) for t in prob.teachers.values()], text, TITLE)
    taken, at = {i for i, _ in found}, {pos for _i, pos in found}
    extra = []
    for t in prob.teachers.values():
        if t.id in taken:
            continue
        m = re.search(r"(?<![A-Za-z0-9])" + re.escape(t.id) + r"(?![A-Za-z0-9])", text, re.I)
        if m is None:
            first = re.sub(_PERSON_TITLE, "", _title_free(t.name)).strip().split()
            if first and len(first[0]) >= 3:
                m = next((x for x in re.finditer(TITLE + r"\s*" + re.escape(first[0]), text, re.I) if x.start() not in at), None)   # a full name already read there means that one person
        if m:
            extra.append((t.id, m.start()))
    return sorted(found + extra, key=lambda x: x[1])


def group_short(prob, g) -> str:
    """'ปวช.1/1 คอมพิวเตอร์ธุรกิจ' -> 'ปวช.1/1' when that first word names the group on its own (it is how people say it)."""
    parts = str(g.name).split()
    if len(parts) > 1 and len(parts[0]) >= 4 and sum(1 for x in prob.groups.values() if str(x.name).split()[:1] == [parts[0]]) == 1:
        return parts[0]
    return g.name


def find_groups(prob, text):
    items = [(g.id, g.name) for g in prob.groups.values()]
    items += [(g.id, group_short(prob, g)) for g in prob.groups.values() if group_short(prob, g) != g.name]   # "ปวช.1/1" for "ปวช.1/1 คอมพิวเตอร์ธุรกิจ"
    seen, out = set(), []
    for iid, pos in _best(items, text, r"กลุ่ม(?:เรียน)?", bare=True):
        if iid not in seen:
            seen.add(iid)
            out.append((iid, pos))
    return out


def find_groups_short(prob, text):
    """Groups named the short way people talk: "สทส 1/1 1/2", "สทส.1/1 และ 1/2", "1/1 กับ 1/2" (a bare number takes the prefix of the group before it)."""
    norm = lambda s: re.sub(r"[\s.]+", "", str(s))
    out: list = []
    prefix = ""
    last = 0
    for m in re.finditer(r"(?<![\d/])(\d{1,2}/\d{1,2})(?![\d/])", text):
        tok = m.group(1)
        pre = re.search(r"([ก-ฮะ-์A-Za-z]+)[\s.]*$", text[last:m.start()])
        word = norm(pre.group(1)) if pre else ""
        if word and word not in ("และ", "กับ", "หรือ", "กลุ่ม", "ห้อง", "กลุ่มเรียน"):
            prefix = word
        last = m.end()
        cands = [g for g in prob.groups.values() if re.search(r"(?<![\d/])" + re.escape(tok) + r"(?![\d/])", str(g.name))]
        if prefix:
            cands = [g for g in cands if prefix in norm(g.name)] or cands
        if len(cands) == 1 and cands[0].id not in out:
            out.append(cands[0].id)
            prefix = prefix or norm(cands[0].name).split(norm(tok))[0]
    return out


class Ask(str):
    """A follow-up question; `choices` are the answers the page may offer as buttons."""
    choices: list = []


def _need_group(prob, sid, groups):
    """A subject taught to several groups that meet separately: which group is meant? (None when it is clear)"""
    if groups:
        return None
    from .conditions import find_courses
    cs = find_courses(prob, sid)
    gids = sorted({c.group_id for c in cs})
    if len(gids) < 2 or (cs[0].joint and len({c.joint for c in cs}) == 1):
        return None
    q = Ask(f"วิชา {cs[0].subject} มี {len(gids)} กลุ่มที่เรียนแยกกัน หมายถึงกลุ่มไหนครับ (กดเลือก หรือพิมพ์ชื่อกลุ่ม)")
    q.choices = [group_short(prob, prob.groups[g]) for g in gids if g in prob.groups]
    return q


def find_rooms(prob, text):
    """Rooms named in the text: by name ("ห้อง 422") or by the id written in the file ("R422")."""
    found = _best([(r.id, r.name) for r in prob.rooms.values()], text, r"ห้อง(?:เรียน)?", min_len=1)
    taken = {i for i, _ in found}
    for r in prob.rooms.values():
        if r.id in taken:
            continue
        m = re.search(r"(?<![A-Za-z0-9])" + re.escape(str(r.id)) + r"(?![A-Za-z0-9])", text, re.I)
        if m and not re.fullmatch(r"\d{1,2}", str(r.id)):   # a bare short number is a period or a count, not a room
            found.append((r.id, m.start()))
    return sorted(found, key=lambda x: x[1])


def find_subjects(prob, text):
    seen, items = set(), []
    for c in prob.courses.values():
        for key in {c.code, c.subject}:
            if key and key not in seen:
                seen.add(key)
                items.append((key, key))
    return _best(items, text, r"วิชา", min_len=3, bare=True)


# ------------------------------------------------------------------ days and periods
def parse_days(text: str):
    if re.search(_ALL_DAYS, text):
        return ["ทุกวัน"]
    out = []
    for m in re.finditer(_DAY + r"\s*(?:-|–|ถึง|ไปจนถึง)\s*" + _DAY, text):
        a, b = _DAY_IDX[m.group(1)], _DAY_IDX[m.group(2)]
        out += [DAY_NAMES[i] for i in range(a, b + 1)] if a <= b else []
    for m in re.finditer(_DAY, text):
        d = DAY_NAMES[_DAY_IDX[m.group(1)]]
        if d not in out:
            out.append(d)
    return out or None


def _hm_to_min(h, m=0):
    return int(h) * 60 + int(m)


def _period_starts(cfg):
    out = []
    for p in range(cfg.periods):
        if cfg.is_break(p):
            continue
        hh, mm = cfg.time_of(p).split(":")[:2]
        eh, em = cfg.time_of(p + 1).split(":")[:2]
        out.append((p + 1, _hm_to_min(hh, mm), _hm_to_min(eh, em)))
    return out


def _clock(text):
    """All clock mentions in the sentence as minutes after midnight, with their position."""
    found = []
    for m in re.finditer(r"(\d{1,2})[:.](\d{2})\s*(?:น\.?)?", text):
        found.append((m.start(), _hm_to_min(m.group(1), m.group(2)), m.end()))
    for m in re.finditer(r"(?:(บ่าย|เย็น|ตอนบ่าย|ตอนเย็น)\s*)?(\d{1,2})\s*โมง(?:\s*(เช้า|เย็น|บ่าย))?", text):
        h, q = int(m.group(2)), (m.group(1) or m.group(3) or "")
        if "บ่าย" in q or "เย็น" in q:
            h = h + 12 if h < 12 else h
        elif "เช้า" not in q and 1 <= h <= 6:
            h += 12  # "1 โมง" ... "6 โมง" without a qualifier is the afternoon/evening
        found.append((m.start(), h * 60, m.end()))
    if re.search(r"เที่ยง", text):
        found.append((text.find("เที่ยง"), 12 * 60, text.find("เที่ยง") + 5))
    return sorted(found)


def parse_periods(text: str, cfg):
    """-> {"from": a, "to": b} (1-based periods), or None when the whole day is meant / nothing was said."""
    m = re.search(r"คาบ(?:ที่)?\s*(\d{1,2})(?!\d|[:.]\d)(?:\s*(-|–|—|ถึง|และ|กับ|,)\s*(?:คาบ(?:ที่)?\s*)?(\d{1,2})(?!\d|[:.]\d))?", text)   # "คาบ 13:00" is a clock, not period 13
    if m:
        a = int(m.group(1))
        b = int(m.group(3)) if m.group(3) else a
        if m.group(2) in ("และ", "กับ", ",") and abs(b - a) != 1:   # "คาบ 3 และ 4" is the run 3-4; "คาบ 1 และ 3" is not a run
            b = a
        return {"from": min(a, b), "to": max(a, b)}
    per = _period_starts(cfg)
    clocks = _clock(text)
    if re.search(r"ทั้งวัน", text) and not clocks:
        return None
    if clocks:
        rng = re.search(r"(?:-|–|ถึง|จนถึง)", text[clocks[0][2]:clocks[1][0]]) if len(clocks) >= 2 else None
        if rng:
            a, b = clocks[0][1], clocks[1][1]
            ps = [p for p, s, e in per if s >= a and e <= b]
            return {"from": ps[0], "to": ps[-1]} if ps else None
        t = clocks[0][1]
        pos = clocks[0][0]
        before = text[max(0, pos - 14):pos]
        if re.search(r"หลัง|ตั้งแต่|เกิน|หลังจาก", before) or re.search(r"^\s*(?:น\.?)?\s*(?:เป็นต้นไป|ขึ้นไป|เป็นต้นไป|เป็นต้นไปจนถึง|จนเลิก|ถึงเย็น)", text[clocks[0][2]:clocks[0][2] + 14]):
            ps = [p for p, s, e in per if s >= t]
            return {"from": ps[0], "to": per[-1][0]} if ps else None
        if re.search(r"ก่อน|ไม่เกิน.*เลิก|จนถึง", before):
            ps = [p for p, s, e in per if e <= t]
            return {"from": per[0][0], "to": ps[-1]} if ps else None
        exact = [p for p, s, e in per if s == t]
        if exact:
            return {"from": exact[0], "to": exact[0]}
        return None
    brk = sorted(cfg.break_set())
    morning_to = brk[0] if brk else cfg.periods // 2          # periods before the lunch break (1-based count)
    afternoon_from = (brk[0] + 2) if brk else cfg.periods // 2 + 1  # the break itself is period brk[0]+1
    if re.search(r"เช้า", text):
        return {"from": 1, "to": morning_to}
    if re.search(r"บ่าย", text):
        return {"from": afternoon_from, "to": cfg.periods}
    if re.search(r"เย็น", text):
        ps = [p for p, s, e in per if s >= 16 * 60]
        return {"from": ps[0], "to": per[-1][0]} if ps else None
    return None


def _time_fields(text: str, cfg) -> dict:
    d, p = parse_days(text), parse_periods(text, cfg)
    out: dict = {}
    if d:
        out["days"] = d
    if p:
        out.update(p)
    return out


# ------------------------------------------------------------------ sentence -> actions
def _clauses(text: str) -> list[str]:
    parts = re.split(r"[\n;]+|\s+(?=(?:และ|แล้วก็|แล้ว|กับ|ส่วน)\s*(?:ครู|อาจารย์|ห้อง|วิชา|กลุ่ม|ปิด|ห้าม|ล็อก))", text)
    return [x.strip() for x in parts if x and x.strip()]


_FREE = r"(?<!ไม่)(?<!เวลา)(?<!ต้องการ)(?<!อยากได้)(?<!อยาก)(?<!ขอ)ว่าง(?!ไม่ได้)"   # "ว่าง" = free, but not the "ว่าง" inside "ไม่ว่าง"
_FREE_ONLY = r"(?<!ไม่)ว่าง\s*(?:เฉพาะ|แค่|เพียง)"


def _free_days(c: str) -> list[str]:
    """Days the sentence says the person IS free ("ว่างวันจันทร์ แต่ไม่ว่างวันศุกร์" -> จันทร์): never blocked."""
    out: list[str] = []
    for m in re.finditer(_FREE + r"\s*(.*?)(?=\s*(?:แต่|ไม่|ยกเว้น)|$)", c):
        for d in parse_days(m.group(1)) or []:
            if d != "ทุกวัน" and d not in out:
                out.append(d)
    return out


def _day_time_pairs(c: str, cfg) -> list[tuple[str, dict]]:
    """'วันจันทร์ 08.00-12.00 น. และวันศุกร์ 13.00-16.00 น.' -> [("จันทร์", {from,to}), ("ศุกร์", {from,to})]: each day with its own hours."""
    out = []
    for m in re.finditer(r"(?:วัน)?" + _DAY + r"\s*(?:เวลา\s*)?(\d{1,2}[:.]\d{2})\s*(?:น\.?)?\s*(?:-|–|ถึง|จนถึง)\s*(\d{1,2}[:.]\d{2})", c):
        per = parse_periods(f"{m.group(2)}-{m.group(3)}", cfg)
        if per:
            out.append((DAY_NAMES[_DAY_IDX[m.group(1)]], per))
    return out


def _need_time(kind, tf, text, leave=False):
    """Question to ask when the day is missing."""
    if tf.get("days"):
        return None
    if leave and "from" not in tf:
        tf["days"] = ["ทุกวัน"]   # "ครู A ลา" with no day = away all week (shown on the confirm screen)
        return None
    if "from" in tf:
        return "ช่วงเวลานี้ตรงกับวันไหนครับ (เช่น จันทร์ หรือ ทุกวัน)"
    return "ไม่ว่างวันไหน ช่วงเวลาใดครับ (เช่น วันศุกร์ช่วงบ่าย)"


_WORTH = r"ครู|อาจารย์|ห้อง|กลุ่ม|วิชา|ไม่ว่าง|ว่าง|ปิด|ห้าม|ลา|ล็อก|ยกเลิก|วัน" + _DAY[1:-1]


def parse(prob: Problem, text: str) -> tuple[list[dict], str | None]:
    actions, need, _skipped = parse_ex(prob, text)
    return actions, need


SOFT_RE = r"ถ้าเป็นไปได้|หากเป็นไปได้|ถ้าได้|ถ้าสะดวก|พยายาม|ควร(?!ปรึกษา)|น่าจะ"   # a wish, not a rule
_EVEN_RE = r"(?:ชั่วโมง|ชม\.?|ภาระงาน|งานสอน)[^.]{0,14}(?:ใกล้เคียงกัน|เท่ากัน|เท่าๆ\s*กัน|พอๆ\s*กัน|เฉลี่ย)|เฉลี่ย[^.]{0,14}(?:ชั่วโมง|ชม)"
_SAME_TEACHER_RE = r"(?:ผู้สอน|ครู)[^.]{0,12}(?:คนเดียวกัน|คนเดียว)|วิชาละ\s*(?:1|หนึ่ง)\s*(?:คน|ครู)|(?:1|หนึ่ง)\s*วิชา[^.]{0,8}(?:1|หนึ่ง)\s*(?:คน|ครู)"
_SOFT_END_RE = r"(?:ไม่\s*ควร|ไม่|อย่า(?:ให้)?)\s*(?:ให้)?\s*(?:เรียน|มีเรียน|จัด)\s*(?:เกิน|หลัง|ตั้งแต่)|เลิกไม่เกิน|เลิกก่อน"


def _soften(actions: list[dict], start: int, clause: str, cfg) -> None:
    """A clause worded as a wish ("ถ้าเป็นไปได้ …") turns the strict actions it produced into the matching wish."""
    if not re.search(SOFT_RE, clause):
        return
    for i in range(start, len(actions)):
        a = actions[i]
        if a.get("action") == "teacher_unavailable" and not re.search(KW_LEAVE, clause):
            actions[i] = {**{k: v for k, v in a.items() if k != "action"}, "action": "teacher_avoid"}
        elif a.get("action") == "block_time" and a.get("days") == ["ทุกวัน"] and a.get("from") and a.get("to") == cfg.periods:
            actions[i] = {"action": "soft_end", "period": a["from"]}


def parse_ex(prob: Problem, text: str) -> tuple[list[dict], str | None, list[str]]:
    """parse() plus the clauses that looked like a request but produced nothing (so the page can say they were skipped)."""
    cfg = prob.config
    actions: list[dict] = []
    need = None
    skipped: list[str] = []
    last_away = None  # a teacher who was just said to be away: "ครูสมศรีลา ให้ครูวิชัยสอนแทน"
    prev = None       # (clause, number of actions and whether `need` was set before it)
    for c in _clauses(text):
        if prev:
            _soften(actions, prev[1], prev[0], cfg)
        if prev and len(actions) == prev[1] and (need is None) == prev[2] and re.search(_WORTH, prev[0]):
            skipped.append(prev[0])
        prev = (c, len(actions), need is None)
        teachers, groups, rooms, subjects = find_teachers(prob, c), find_groups(prob, c), find_rooms(prob, c), find_subjects(prob, c)
        tf = _time_fields(c, cfg)

        # --- "the teacher must be the class advisor": a rule about a subject, not about a person
        if subjects and re.search(r"ครูที่ปรึกษา", c) and re.search(r"ต้องเป็น|เท่านั้น|สอนโดย", c):
            actions.append({"action": "subject_advisor_only", "subject": subjects[0][0], **({"group": groups[0][0]} if groups else {})})
            continue

        # --- "each class may have at most 1 practice subject a day, Mondays only"
        mp = re.search(r"(?:คาบ|วิชา)\s*ปฏิบัติ[^.]{0,30}?(?:ได้\s*)?ไม่เกิน\s*(\d+)\s*(?:รายวิชา|วิชา|ราย)", c)
        if mp:
            days = parse_days(c) or ["ทุกวัน"]
            kd = re.search(r"ปฏิบัติ\s*(\d+)\s*[-–]\s*(\d+)", c)   # "วิชาปฏิบัติ 1-4": only subjects of 1 theory + 4 practice hours
            actions.append({"action": "group_practice_limit", "days": days, "limit": int(mp.group(1)), **({"practice_kind": [int(kd.group(1)), int(kd.group(2))]} if kd else {})})
            continue

        # --- what kind of room a room is, and what kind of room a subject needs: "ห้อง 201 เป็นห้องคอมพิวเตอร์", "วิชาX ใช้ห้องแล็บ"
        if not tf and not re.search(r"ห้าม|ไม่|ยกเลิก|ปิด|ว่าง", c):
            mt = re.search(r"(?:เป็น|คือ)\s*ห้อง\s*(?:ประเภท|ชนิด)?\s*([ก-๙A-Za-z][ก-๙A-Za-z ]*?)\s*$", c) if rooms and not subjects else None
            if mt:
                actions.append({"action": "room_type", "rooms": [r[0] for r in rooms], "type": mt.group(1).strip()})
                continue
            ms = re.search(r"(?:ต้อง)?(?:เรียน|ใช้|จัด|สอน)(?:อยู่)?(?:ใน|ที่)?\s*ห้อง\s*(?:ประเภท|ชนิด)?\s*([ก-๙A-Za-z][ก-๙A-Za-z]*)", c) if subjects else None
            if ms and not ms.group(1).startswith("ห้อง") and ms.group(1) not in ("เรียน", "เรียนรวม"):   # "ใช้ห้อง ห้อง 201" names a room, not a kind
                actions.append({"action": "subject_type", "subject": subjects[0][0], "room_type": ms.group(1).strip()})
                continue

        # --- wishes ("ถ้าเป็นไปได้ ..."): no class after a time, similar hours, one teacher per subject
        if re.search(_SOFT_END_RE, c) and re.search(SOFT_RE, c) and _clock(c) and not (teachers or rooms or groups or subjects):
            mins = _clock(c)[-1][1]
            actions.append({"action": "soft_end", "time": f"{mins // 60:02d}:{mins % 60:02d}"})
            continue
        if re.search(_EVEN_RE, c) and not re.search(r"\d+\s*(?:-|–|ถึง)\s*\d+|อย่างน้อย|ไม่เกิน", c):
            md = re.search(r"ครูแผนก\s*([ก-๙A-Za-z]+?)(?:ทุกคน|ต้อง|ทุก|ควร|$|\s)", c)
            who = {"dept": md.group(1)} if md else {"role": "ครูประจำ"} if "ครูประจำ" in c else {"role": "หัวหน้า"} if re.search(r"หัวหน้า", c) else {"all": True}
            actions.append({"action": "teachers_even", "who": who})
            continue
        if re.search(_SAME_TEACHER_RE, c) and not teachers:
            actions.append({"action": "subject_same_teacher", **({"subject": subjects[0][0]} if subjects else {})})
            continue

        # --- teacher replaced by another teacher
        m = re.search(r"สอนแทน|แทนครู|มาแทน", c)
        sw = re.search(r"เปลี่ยน\s*(?:ครู|อาจารย์|อ\.)", c)
        if (m or sw) and (teachers or last_away):
            old = new = None
            if sw and len(teachers) >= 2:
                old, new = teachers[0][0], teachers[1][0]
            elif m:
                pos = m.start()
                before = [t for t in teachers if t[1] < pos]
                after = [t for t in teachers if t[1] >= pos]
                if before and after:                 # "B สอนแทน A"
                    new, old = before[-1][0], after[0][0]
                elif len(before) >= 2:               # "A ลา ให้ B สอนแทน"
                    new, old = before[-1][0], before[-2][0]
                elif len(before) == 1 and last_away:
                    new, old = before[0][0], last_away
            if old and new:
                if re.search(KW_LEAVE, c):           # the replaced teacher is away: block their time too
                    actions.append({"action": "teacher_unavailable", "teacher": old, "days": ["ทุกวัน"]})
                act = {"action": "teacher_replace", "from_teacher": old, "to_teacher": new}
                if subjects:
                    act["subject"] = subjects[0][0]
                if groups:
                    act["group"] = groups[0][0]
                actions.append(act)
                continue

        # --- a fact about a person: "ครูสมศรีเป็นหัวหน้า(แผนกคอมพิวเตอร์)"
        mrole = re.search(r"เป็น\s*(หัวหน้า|รองหัวหน้า)(?:แผนก([ก-๙A-Za-z]+))?", c)
        if mrole and teachers and not re.search(r"ต้องสอน|สอนไม่เกิน|สอนได้|ชั่วโมง", c[:mrole.start()]):
            actions.append({"action": "teacher_role", "teachers": [t[0] for t in teachers], "role": mrole.group(1), **({"dept": mrole.group(2)} if mrole.group(2) else {})})
            rest = c[mrole.end():]
            if not re.search(r"\d+\s*(?:ช\.?\s*ม|ชั่วโมง|ชม|คาบ)|ทุกวัน", rest):
                continue
            c = rest
            tf = _time_fields(c, cfg)
        # --- weekly hours with a minimum / range, and "every day"
        who = None
        if re.search(r"ครูทุกคน|ครูทั้งหมด", c):
            who = {"all": True}
        elif re.search(r"หัวหน้า", c) and not teachers:
            who = {"role": "หัวหน้า"}
        elif (md := re.search(r"ครูแผนก\s*([ก-๙A-Za-z]+?)(?:ทุกคน|ต้อง|ทุก|$|\s)", c)):
            who = {"dept": md.group(1)}
        elif teachers:
            who = {"teacher": teachers[0][0]}
        if who:
            unit = r"(?:ช\.?\s*ม\.?|ชั่วโมง|ชม\.?|คาบ)"
            mr = re.search(r"(\d+)\s*(?:-|–|ถึง)\s*(\d+)\s*" + unit, c)
            mmin = re.search(r"(?:อย่างน้อย|ขั้นต่ำ|ไม่น้อยกว่า)\s*(\d+)\s*" + unit, c)
            if mr and re.search(r"ชั่วโมงสอน|สอน|ชม", c):
                actions.append({"action": "teacher_hours", "who": who, "min": int(mr.group(1)), "max": int(mr.group(2))})
                continue
            if mmin:
                actions.append({"action": "teacher_hours", "who": who, "min": int(mmin.group(1))})
                continue
            if re.search(r"สอนทุกวัน|มีชั่วโมงสอนทุกวัน|มีคาบสอนทุกวัน", c):
                actions.append({"action": "teacher_every_day", "who": who})
                continue

        # --- limits per day / week
        m = re.search(r"สอน\s*(?:ได้\s*)?ไม่เกิน\s*(\d+)\s*(คาบ|ชั่วโมง|ช\.?\s*ม\.?|ชม\.?)(?:\s*(?:ต่อ|/)\s*(วัน|สัปดาห์|อาทิตย์))?", c)
        if m and teachers:
            kind = "teacher_max_per_week" if (m.group(3) in ("สัปดาห์", "อาทิตย์") or re.search(r"ต่อสัปดาห์|ต่ออาทิตย์|/สัปดาห์", c)) else "teacher_max_per_day"
            n = int(m.group(1))
            if m.group(2) != "คาบ":   # hours -> periods using the length of a period in this timetable (60 min = 1 for 1)
                n = max(1, round(n * 60 / (cfg.minutes or 60)))
            actions.append({"action": kind, "teacher": teachers[0][0], "value": n})
            continue

        # --- "<group> และ <group> เรียนวิชาสามัญรวมกัน": the subjects with practice hours only, studied together, one teacher
        if re.search(r"สามัญ", c) and re.search(KW_JOINT + r"|รวมกัน|ร่วมกัน|เรียนร่วม", c):
            gids = [g[0] for g in groups]
            gids += [i for i in find_groups_short(prob, c) if i not in gids]
            if re.search(r"เป็นคู่|ทุกคู่|จับคู่|ทุกกลุ่ม|ทุกห้อง", c):   # "every pair": the numbers in the sentence are only examples
                gids = []
            if len(gids) == 1:
                need = need or "วิชาสามัญให้กลุ่มไหนเรียนรวมกับกลุ่มนี้ครับ (ระบุอีกกลุ่ม เช่น สทส.1/1 และ สทส.1/2) หรือไม่ระบุกลุ่มเลยเพื่อจับคู่ให้ทุกกลุ่ม (1/1+1/2, 1/3+1/4 ...)"
                continue
            actions.append({"action": "groups_joint_common", **({"groups": gids} if gids else {}),
                            **({"only_practice": True} if re.search(r"มีแต่คาบปฏิบัติ|ไม่มีทฤษฎี|เฉพาะคาบปฏิบัติ|เฉพาะปฏิบัติ", c) else {})})
            continue

        # --- subject: periods / cancel / pin / forbid
        if subjects:
            sid = subjects[0][0]
            base = {"subject": sid, **({"group": groups[0][0]} if groups else {})}
            m = re.search(r"(?:เหลือ|ปรับเป็น|ลดเป็น|เปลี่ยนเป็น|เพิ่มเป็น)\s*(\d+)\s*(?:คาบ|ชั่วโมง|ชม)", c)
            if m:
                actions.append({"action": "subject_periods", **base, "value": int(m.group(1))})
                continue
            if re.search(r"ยกเลิก|ไม่เปิดสอน|ปิดวิชา|งดสอน", c):
                actions.append({"action": "subject_periods", **base, "value": 0})
                continue
            at_time = bool(tf.get("days")) and "from" in tf and tf["days"] != ["ทุกวัน"]
            if re.search(KW_JOINT, c):   # "<subject> เรียนรวมทุกกลุ่ม [พุธ 15:00-17:00]": one shared session, and the time too when it is given
                joint = {"action": "subject_joint", "subject": sid}
                if len(groups) >= 2:
                    joint["groups"] = [g[0] for g in groups]
                actions.append(joint)
                if at_time:
                    actions.append({"action": "subject_pin", "subject": sid, "day": tf["days"][0], "period": tf["from"]})
                elif re.search(KW_PIN, c):
                    need = need or "ให้เริ่มเรียนวันไหน คาบที่เท่าไรครับ (เช่น วันพุธ คาบ 8)"
                continue
            # a subject that "meets" on a day and time ("ลูกเสือ เรียนวันพุธ 15:00-17:00") is a lock too, with no "ล็อก" needed,
            # unless the sentence forbids or closes something
            studies = bool(re.search(r"เรียน", c)) and not re.search("|".join((KW_FORBID, KW_BLOCK, KW_CLOSE, KW_UNAVAIL)), c)
            if (re.search(KW_PIN, c) or studies) and at_time:
                q = _need_group(prob, sid, groups)   # several separate groups and none named: the action is still read, the question is asked
                if q:
                    need = need or q
                actions.append({"action": "subject_pin", **base, "day": tf["days"][0], "period": tf["from"], "period_to": tf.get("to")})
                continue
            if re.search(KW_PIN, c):
                need = need or "ให้เริ่มเรียนวันไหน คาบที่เท่าไรครับ (เช่น วันอังคาร คาบ 3)"
                continue
            if re.search(KW_FORBID, c):
                q = _need_time("subject_forbid", tf, c)
                if q:
                    need = need or q
                    continue
                actions.append({"action": "subject_forbid", **base, **tf})
                continue

        # --- unavailable / closed
        if rooms and not teachers and re.search(KW_CLOSE + "|" + KW_UNAVAIL, c):
            if not tf:
                tf = {"days": ["ทุกวัน"]}  # "ห้อง X ปิดซ่อม" = out of service all week (the confirm screen shows it)
            q = _need_time("room_unavailable", tf, c)
            if q:
                need = need or q
                continue
            actions.append({"action": "room_unavailable", "room": rooms[0][0], **tf})
            continue
        if groups and not teachers and re.search(KW_UNAVAIL + "|ไม่เรียน|หยุด", c):
            q = _need_time("group_unavailable", tf, c)
            if q:
                need = need or q
                continue
            actions.append({"action": "group_unavailable", "group": groups[0][0], **tf})
            continue
        if teachers and re.search(_FREE_ONLY, c) and not re.search(KW_UNAVAIL, c):   # "ว่างเฉพาะวันจันทร์" = every other day is closed
            only = []
            for m in re.finditer(_FREE_ONLY + r"\s*(.*?)(?=\s*(?:แต่|ไม่|ยกเว้น)|$)", c):
                only += parse_days(m.group(1)) or []
            others = [d for d in DAY_NAMES[:cfg.days] if d not in only]
            if only and "ทุกวัน" not in only and others:
                actions.append({"action": "teacher_unavailable", "teacher": teachers[0][0], "days": others})
            else:
                need = need or "ว่างเฉพาะวันไหนครับ (เช่น ว่างเฉพาะวันจันทร์)"
            continue
        if teachers and re.search(KW_UNAVAIL, c) and len(_day_time_pairs(c, cfg)) >= 2:   # a different time range for each day
            for day, per in _day_time_pairs(c, cfg):
                actions.append({"action": "teacher_unavailable", "teacher": teachers[0][0], "days": [day], **per})
            continue
        if teachers and re.search(KW_UNAVAIL, c):
            leave = bool(re.search(KW_LEAVE, c))
            free = _free_days(c)
            if free and tf.get("days"):   # a day said to be free is not closed, even though it is in the same sentence
                kept = [d for d in tf["days"] if d not in free]
                if kept:
                    tf = {**tf, "days": kept}
                else:
                    need = need or "ข้อความขัดกัน (ว่างและไม่ว่างวันเดียวกัน) ช่วยบอกใหม่ว่าไม่ว่างวันไหนครับ"
                    continue
            q = _need_time("teacher_unavailable", tf, c, leave=leave)
            if q:
                need = need or q
                continue
            actions.append({"action": "teacher_unavailable", "teacher": teachers[0][0], **tf})
            if leave:
                last_away = teachers[0][0]
            continue

        # --- close time for everybody
        if not (teachers or rooms or groups or subjects) and re.search(KW_BLOCK, c):
            if re.search(r"เลิกไม่เกิน", c):  # "เลิกไม่เกิน 17:00" = nothing after 17:00
                cl = _clock(c)
                if cl:
                    ps = [p for p, s, e in _period_starts(cfg) if s >= cl[0][1]]
                    if ps:
                        tf = {**{k: v for k, v in tf.items() if k == "days"}, "from": ps[0], "to": cfg.periods}
            if not tf.get("days") and ("from" in tf or "days" not in tf):
                tf.setdefault("days", ["ทุกวัน"]) if "from" in tf else None
            if tf.get("days"):
                actions.append({"action": "block_time", **tf})
            else:
                need = need or "ปิดวันไหน หรือช่วงเวลาใดครับ"
            continue
    if prev:
        _soften(actions, prev[1], prev[0], cfg)
    if prev and len(actions) == prev[1] and (need is None) == prev[2] and re.search(_WORTH, prev[0]):
        skipped.append(prev[0])
    return actions, (need if not actions else (need if need else None)), skipped
