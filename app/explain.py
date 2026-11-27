"""'What did the assistant read, what does it know, how did it get there' for one chat turn.

Built by plain code from the user's own words, the data and the checked actions, never by asking the model to describe its
own thinking (a model can invent a convincing story; this cannot). It shows:
  spans   the parts of the message the system recognised, with what each means (rendered as coloured highlights)
  unused  parts it could not use (so the user sees which words had no effect)
  known   facts from the uploaded data about what the request touches
  steps   the path from the words to the proposed condition and the checks it passed
  tips    what to change in the sentence when something was not understood
"""
from __future__ import annotations

import difflib
import re

from . import rules_th
from .model import DAY_NAMES, Problem

FILLER = r"(?:ให้|ได้|ที่|ของ|แก|เขา|หน่อย|ด้วย|นะ|ครับ|ค่ะ|คะ|จะ|ก็|และ|แต่|กับ|ใน|คือ|ว่า|อยาก|ช่วย|ขอ|ๆ|ที|เลย|สัก|นิด|ก่อน|ตอน|วัน|ช่วง|เวลา)"
STOP = ("ไม่ว่าง", "ว่าง", "ไม่สะดวก", "ไม่มา", "ลา", "สอน", "ปิด", "ห้าม", "เป็น", "ให้", "ไม่", "ติด", "ไป", "มา", "จะ", "ขอ", "อยู่")
VERBS = [
    (rules_th.KW_UNAVAIL, "ไม่ว่าง = ห้ามจัดสอนในเวลานั้น"),
    (r"สอนแทน|แทนครู|มาแทน|เปลี่ยน\s*(?:ครู|อาจารย์)", "เปลี่ยนตัวครู"),
    (r"สอน\s*(?:ได้\s*)?ไม่เกิน", "สอนไม่เกิน = จำกัดจำนวนคาบ"),
    (r"เหลือ|ลดเป็น|ปรับเป็น|เพิ่มเป็น", "เปลี่ยนจำนวนคาบของวิชา"),
    (r"ยกเลิก|ไม่เปิดสอน|ปิดวิชา|งดสอน", "ยกเลิกวิชา (0 คาบ)"),
    (r"ล็อก|ล็อค|กำหนดให้เรียน|ให้เริ่มเรียน", "ล็อกให้เรียนเวลานี้"),
    (r"ห้ามจัด|ไม่จัด|ไม่ให้จัด|ห้ามเรียน|ไม่ให้เรียน", "ห้ามจัดเวลานี้"),
    (rules_th.KW_BLOCK + "|" + rules_th.KW_CLOSE, "ปิด = ห้ามใช้/ห้ามเรียนในเวลานั้น"),
    (r"เป็น\s*(?:หัวหน้า|รองหัวหน้า|ผู้ช่วยหัวหน้า)(?:แผนก\S*)?", "บอกตำแหน่ง/แผนกของครู (ระบบจดจำไว้ใช้กับเงื่อนไขถัดไป)"),
    (r"(?:ครู)?ที่ปรึกษา", "ครูที่ปรึกษาของกลุ่มเรียน"),
    (r"อย่างน้อย|ขั้นต่ำ|ไม่น้อยกว่า", "อย่างน้อย = ขั้นต่ำ (ไม่ใช่ เพดานสูงสุด)"),
    (r"สอนทุกวัน|ทุกวัน(?=\s*$)|มีชั่วโมงสอนทุกวัน", "ต้องมีคาบสอนทุกวัน"),
    (r"(?<!ไม่)(?<!เวลา)(?<!ต้องการ)(?<!อยาก)(?<!ขอ)ว่าง", "ว่าง = เวลาที่ไม่ต้องปิด"),
]
KIND_ORDER = {"teacher": 0, "group": 0, "room": 0, "subject": 0, "name_unknown": 0, "number": 1, "period": 1, "time": 1, "day": 2,
              "daypart": 2, "unit": 2, "verb": 3}


def _entity_spans(prob: Problem, text: str) -> list[dict]:
    out = []
    groups = [([(t.id, t.name) for t in prob.teachers.values()], rules_th.TITLE, "teacher", "ครู"),
              ([(g.id, g.name) for g in prob.groups.values()], r"กลุ่ม(?:เรียน)?", "group", "กลุ่ม"),
              ([(r.id, r.name) for r in prob.rooms.values()], r"ห้อง(?:เรียน)?", "room", "ห้อง")]
    subj, seen = [], set()
    for c in prob.courses.values():
        for key in {c.code, c.subject}:
            if key and key not in seen:
                seen.add(key)
                subj.append((key, key))
    groups.append((subj, r"วิชา", "subject", "วิชา"))
    for items, prefix, kind, label in groups:
        for iid, name in items:
            core = rules_th._title_free(name)
            if len(core) < (1 if kind == "room" else 2):
                continue
            m = re.search((prefix + r"\s*" if prefix else "") + re.escape(core), text, re.I) or (re.search(re.escape(core), text, re.I) if len(core) >= 4 else None)
            if m:
                out.append({"s": m.start(), "e": m.end(), "kind": kind, "text": m.group(0), "id": iid, "name": name,
                            "means": f"{label} «{name}» ตรงกับในไฟล์ (รหัส {iid})" if kind != "subject" else f"วิชา «{name}» ตรงกับในไฟล์"})
    return out


def _unknown_names(prob: Problem, text: str, taken: list[dict]) -> list[dict]:
    names = [rules_th._title_free(t.name) for t in prob.teachers.values()]
    out = []
    for m in re.finditer(r"(?:ครู|อาจารย์|อ\.)\s*([ก-๙]{2,})", text):
        if any(not (m.end() <= t["s"] or m.start() >= t["e"]) for t in taken):
            continue
        word = m.group(1)
        cut = min([i for s in STOP if (i := word.find(s, 2)) > 0] or [len(word)])
        cand = word[:cut]
        if len(cand) < 2:
            continue
        near = difflib.get_close_matches(cand, names, n=3, cutoff=0.6)
        end = m.start(1) + cut
        out.append({"s": m.start(), "e": end, "kind": "name_unknown", "text": text[m.start():end],
                    "means": f"ไม่พบชื่อ «{cand}» ในข้อมูลครู" + (f" (ใกล้เคียง: {', '.join('ครู' + n for n in near)})" if near else ""),
                    "near": near})
    return out


def _time_spans(prob: Problem, text: str) -> list[dict]:
    cfg, out = prob.config, []
    for pos, minutes, end in rules_th._clock(text):
        out.append({"s": pos, "e": end, "kind": "time", "text": text[pos:end], "means": f"เวลา {minutes // 60:02d}:{minutes % 60:02d} น."})
    for m in re.finditer(r"คาบ(?:ที่)?\s*(\d{1,2})(?:\s*(?:-|–|ถึง)\s*(\d{1,2}))?", text):
        a = int(m.group(1)); b = int(m.group(2) or a)
        a, b = min(a, b), max(a, b)
        t0, t1 = cfg.time_of(a - 1), cfg.time_of(b)
        out.append({"s": m.start(), "e": m.end(), "kind": "period", "text": m.group(0), "means": f"คาบ {a}" + (f"–{b}" if b != a else "") + f" ({t0}–{t1} น.)"})
    for word in ("เช้า", "บ่าย", "เย็น"):
        for m in re.finditer(word, text):
            rng = rules_th.parse_periods(word, cfg)
            means = f"ช่วง{word}" + (f" = คาบ {rng['from']}–{rng['to']} ({cfg.time_of(rng['from'] - 1)}–{cfg.time_of(rng['to'])} น.)" if rng else "")
            out.append({"s": m.start(), "e": m.end(), "kind": "daypart", "text": word, "means": means})
    return out


def _day_spans(text: str) -> list[dict]:
    out = []
    for m in re.finditer(rules_th._ALL_DAYS, text):
        out.append({"s": m.start(), "e": m.end(), "kind": "day", "text": m.group(0), "means": "ทุกวัน (จันทร์–ศุกร์)"})
    for m in re.finditer(rules_th._DAY, text):
        out.append({"s": m.start(), "e": m.end(), "kind": "day", "text": m.group(0), "means": f"วัน{DAY_NAMES[rules_th._DAY_IDX[m.group(1)]]}"})
    return out


def _number_spans(prob: Problem, text: str) -> list[dict]:
    mins = prob.config.minutes or 60
    out = []
    for m in re.finditer(r"(\d+)\s*(ช\.?\s*ม\.?|ชั่วโมง|ชม\.?|คาบ|ครั้ง)", text):
        n, unit = int(m.group(1)), m.group(2)
        if unit.startswith("ค") or unit.startswith("ครั้ง"):
            means = f"{n} คาบ"
        else:
            periods = n * 60 / mins
            means = f"{n} ชั่วโมง นับเป็น {periods:g} คาบ (ตารางนี้คาบละ {mins} นาที)"
        out.append({"s": m.start(), "e": m.end(), "kind": "number", "text": m.group(0), "means": means, "hours": not (unit.startswith("ค")), "n": n})
    for m in re.finditer(r"(?:ต่อ|/)\s*(สัปดาห์|อาทิตย์|วัน)", text):
        out.append({"s": m.start(), "e": m.end(), "kind": "unit", "text": m.group(0), "means": "ต่อสัปดาห์ = รวมทั้งสัปดาห์" if m.group(1) != "วัน" else "ต่อวัน = นับแยกแต่ละวัน"})
    return out


def _verb_spans(text: str) -> list[dict]:
    out = []
    for pat, means in VERBS:
        for m in re.finditer(pat, text):
            out.append({"s": m.start(), "e": m.end(), "kind": "verb", "text": m.group(0), "means": means})
    return out


def annotate(prob: Problem, text: str) -> list[dict]:
    cand = _entity_spans(prob, text)
    cand += _unknown_names(prob, text, cand)
    cand += _time_spans(prob, text) + _day_spans(text) + _number_spans(prob, text) + _verb_spans(text)
    cand.sort(key=lambda x: (KIND_ORDER.get(x["kind"], 9), -(x["e"] - x["s"]), x["s"]))
    taken: list[dict] = []
    for c in cand:
        if c["e"] > c["s"] and all(c["e"] <= t["s"] or c["s"] >= t["e"] for t in taken):
            taken.append(c)
    return sorted(taken, key=lambda x: x["s"])


def unused_parts(text: str, spans: list[dict]) -> list[str]:
    mask = [False] * len(text)
    for s in spans:
        for i in range(s["s"], min(s["e"], len(text))):
            mask[i] = True
    runs, cur = [], ""
    for i, ch in enumerate(text):
        if mask[i] or ch in " \t\n,.;:()!?-/":
            if cur.strip():
                runs.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        runs.append(cur.strip())
    out = []
    for r in runs:
        core = re.sub(rf"^(?:{FILLER})+|(?:{FILLER})+$", "", r)
        if len(re.sub(r"[^ก-๙A-Za-z0-9]", "", core)) >= 3:
            out.append(core)
    return out


# ------------------------------------------------------------------ facts about what the request touches
def _known(prob: Problem, a: dict) -> list[str]:
    cfg, out = prob.config, []
    t = prob.teachers.get(a.get("teacher") or a.get("from_teacher") or "")
    if t is not None:
        cs = [c for c in prob.courses.values() if c.teacher_id == t.id]
        load = sum(c.periods for c in cs)
        out.append(f"ครู{rules_th._title_free(t.name)} ({t.id}) ตอนนี้ต้องสอน {load} คาบ/สัปดาห์ จาก {len(cs)} วิชา · เพดานเดิม {t.max_per_day} คาบ/วัน"
                   + (f" · ไม่ว่างอยู่แล้ว {len(t.unavailable)} คาบ" if t.unavailable else ""))
        v = a.get("value")
        if a.get("action") == "teacher_max_per_week" and v is not None:
            out.append(f"ตั้งเพดาน {v} คาบ/สัปดาห์ " + (f"น้อยกว่าที่ต้องสอน {load} คาบ: ต้องย้าย/ลดอย่างน้อย {load - v} คาบ ไม่งั้นจัดไม่ครบ" if v < load else f"ไม่น้อยกว่าที่ต้องสอน ({load} คาบ) จึงไม่กระทบโดยตรง"))
        if a.get("action") == "teacher_max_per_day" and v is not None:
            out.append(f"ตั้งเพดาน {v} คาบ/วัน × {cfg.days} วัน = {v * cfg.days} คาบ/สัปดาห์ " + (f"น้อยกว่าที่ต้องสอน {load} คาบ จัดไม่ครบแน่นอน" if v * cfg.days < load else f"พอสำหรับที่ต้องสอน {load} คาบ"))
    g = prob.groups.get(a.get("group") or "")
    if g is not None:
        gl = sum(c.periods for c in prob.courses.values() if c.group_id == g.id)
        out.append(f"กลุ่ม {g.name} ({g.id}) มี {g.size} คน เรียน {gl} คาบ/สัปดาห์")
    r = prob.rooms.get(a.get("room") or "")
    if r is not None:
        out.append(f"ห้อง {r.name} ({r.id}) จุ {r.capacity if r.capacity < 10 ** 5 else 'ไม่ระบุ'} ชนิด {r.type}")
    kind = a.get("action")
    if kind == "teacher_hours":
        ts = [prob.teachers[i] for i in a.get("teachers") or [] if i in prob.teachers]
        total = sum(c.periods for c in prob.courses.values())
        out.append(f"{a.get('who_label', 'ครู')}: {len(ts)} คน · ข้อมูลทั้งหมดมี {total} คาบ/สัปดาห์ ใน {len(prob.courses)} วิชา")
        if a.get("min") is not None and ts:
            out.append(f"ขั้นต่ำ {a['min']} × {len(ts)} คน = {a['min'] * len(ts)} คาบ " + ("มากกว่าคาบทั้งหมดในข้อมูล ทำไม่ได้แน่นอน" if a["min"] * len(ts) > total else "ไม่เกินคาบทั้งหมดในข้อมูล (ยังต้องดูว่าแต่ละคนสอนวิชาอะไรได้)"))
    elif kind == "teacher_every_day":
        for i in (a.get("teachers") or [])[:3]:
            tt = prob.teachers.get(i)
            if tt is not None:
                blocks = sum(c.periods // max(1, c.block) + (1 if c.periods % max(1, c.block) else 0) for c in prob.courses.values() if c.teacher_id == tt.id or tt.id in (c.candidates or []))
                out.append(f"ครู{rules_th._title_free(tt.name)} สอนได้สูงสุด {blocks} ช่วงเรียน/สัปดาห์ (หนึ่งช่วงต่อหนึ่งวัน) ต้องมี ≥ {cfg.days} ช่วงถึงจะสอนทุกวันได้")
    elif kind == "subject_advisor_only":
        for cid, ids in list((a.get("plan") or {}).items())[:3]:
            c = prob.courses.get(cid)
            if c is not None:
                out.append(f"วิชา {c.subject}: ครูที่ปรึกษาที่สอนได้ตามข้อมูล = {', '.join(prob.teachers[i].name for i in ids)}")
    elif a.get("soft") or kind in ("teacher_avoid", "soft_end", "teachers_even", "subject_same_teacher"):
        out.append("นี่คือ “ความต้องการ” (ถ้าเป็นไปได้) ไม่ใช่ข้อบังคับ: ระบบพยายามทำให้ แต่จะไม่ยอมให้วิชาใดจัดไม่ครบ หรือผิดกติกาข้อบังคับเพราะเรื่องนี้")
        if kind == "teacher_avoid":
            out.append("ผลลัพธ์จะบอกในแท็บสรุปผลว่าได้ตามขอกี่คาบ และคาบไหนที่เลี่ยงไม่ได้")
        elif kind == "teachers_even":
            out.append("ระบบเทียบชั่วโมงสอนระหว่างครูกลุ่มนี้ตอนเลือกว่าใครสอนวิชาไหน ชั่วโมงสูงสุด/ขั้นต่ำที่ตั้งไว้ยังมาก่อนเสมอ")
        elif kind == "subject_same_teacher":
            out.append("วิชาที่เรียนรวมหลายกลุ่มพร้อมกันต้องใช้ครูต่างคน (ครูสอนสองที่พร้อมกันไม่ได้) จึงเป็นข้อยกเว้นที่เลี่ยงไม่ได้")
    elif kind == "group_advisor":
        out.append("ครูที่ปรึกษาใช้กับเงื่อนไข “วิชา…ต้องสอนโดยครูที่ปรึกษา”")
    cs = [prob.courses[c] for c in a.get("course_ids") or [] if c in prob.courses]
    if cs and a.get("action") != "teacher_replace":
        out.append(f"วิชา {cs[0].subject} ตอนนี้ {cs[0].periods} คาบ/สัปดาห์ ใน {len(cs)} กลุ่ม")
    if a.get("action") == "teacher_replace":
        out.append(f"ครูเดิมสอน {len(cs)} วิชา ที่จะย้ายไปให้ครูคนใหม่ (ครูใหม่ต้องว่างในเวลาเดียวกัน)")
    if a.get("slots"):
        from .loader import parse_slots
        slots = parse_slots(a["slots"], cfg)[0]
        out.append(f"เวลาที่แตะ: {len(slots)} คาบในสัปดาห์ (จากทั้งหมด {cfg.total_slots} คาบที่จัดได้)")
    return out


def build(prob: Problem, texts: list[str], reply: dict) -> dict:
    """texts = what the user typed in this exchange (the last message is the one analysed); reply = the chat result."""
    text = texts[-1] if texts else ""
    spans = annotate(prob, text)
    unused = unused_parts(text, spans)
    actions = reply.get("actions") or []
    steps, tips, known = [], [], []
    kinds = {s["kind"] for s in spans}
    steps.append(f"อ่านข้อความ: จับส่วนที่รู้จักได้ {len(spans)} ส่วน (ดูตัวที่ไฮไลต์สีด้านบน แต่ละสีคือชนิดข้อมูลต่างกัน)")
    ents = [s for s in spans if s["kind"] in ("teacher", "group", "room", "subject")]
    if ents:
        steps.append("จับคู่กับข้อมูลในไฟล์: " + " · ".join(f"«{s['text']}» → {s['name']} (รหัส {s['id']})" for s in ents))
    for s in spans:
        if s["kind"] == "name_unknown":
            steps.append(f"ชื่อ «{s['text']}» ไม่พบในข้อมูลครู" + (f" (ใกล้เคียง: {', '.join('ครู' + n for n in s['near'])})" if s.get("near") else ""))
            tips.append(f"พิมพ์ชื่อให้ตรงกับที่อยู่ในไฟล์" + (f" เช่น «ครู{s['near'][0]}»" if s.get("near") else " (ดูรายชื่อที่ขั้นตรวจสอบไฟล์)"))
    mode = reply.get("mode", "")
    who = "โมเดล LLM ช่วยตีความ แล้วตัวตรวจของระบบตรวจซ้ำ" if mode.startswith("llm") else "ตัวแปลงแบบกฎ (ไม่ใช้ LLM) ตีความจากรูปประโยคและชื่อในไฟล์"
    typ = reply.get("type")
    if actions:
        steps.append(f"{who} ได้เงื่อนไข {len(actions)} ข้อ: " + " ; ".join(a.get("text", "") for a in actions))
        for a in actions:
            known += _known(prob, a)
        bad = [a["warn"] for a in actions if a.get("warn")]
        steps.append("ตรวจกับกติกาของระบบ: " + ("ผ่าน (ครู/ห้อง/กลุ่ม/เวลาอยู่ในข้อมูลจริง)" if not reply.get("rejected") else "บางข้อถูกปฏิเสธ ดูข้อความสีแดง") +
                     (" · มีคำเตือน " + str(len(bad)) + " ข้อ ดูข้อความสีเหลือง" if bad else ""))
        steps.append("ระบบจะไม่เปลี่ยนแปลงข้อมูลจนกว่าจะคลิก ยืนยัน")
        if bad:
            tips.append("เงื่อนไขที่มีคำเตือนถูกปล่อยว่างไว้ เลือกเครื่องหมายเองหากถูกต้อง หรือพิมพ์ชื่อ/วันให้ชัดเจนแล้วลองใหม่")
    elif typ == "ask":
        steps.append("ข้อมูลยังไม่ครบ จึงถามกลับแทนการสันนิษฐาน: " + str(reply.get("text", ""))[:160])
    else:
        steps.append("ตีความเป็นเงื่อนไขไม่ได้ จึงยังไม่เสนออะไร" if typ != "answer" or not re.search(r"ทำไม|สาเหตุ|สรุป", text) else "เป็นคำถาม ไม่ใช่คำสั่ง: ตอบจากผลที่ระบบคำนวณจริง")
    for s in spans:
        if s["kind"] == "number" and s.get("hours"):
            tips.append("ถ้าหมายถึงจำนวนคาบ พิมพ์ว่า «%d คาบ» จะชัดกว่า «%s»" % (s["n"], s["text"]))
            break
    question = bool(re.search(r"ทำไม|สาเหตุ|สรุป|เท่าไร|กี่|ไหม|หรือเปล่า|อะไร", text))
    if not actions and not (typ == "answer" and question):
        if "verb" in kinds and not ents and "name_unknown" not in kinds:
            tips.append("ยังไม่ได้บอกว่าเรื่องนี้เกี่ยวกับใคร/ห้องไหน/กลุ่มไหน เติมชื่อ เช่น «ครูสมศรี» หรือ «ห้อง 201»")
        if "verb" in kinds and ents and not ({"day", "daypart", "time", "period", "number"} & kinds):
            tips.append("ยังไม่ได้บอกวันหรือเวลา เติม เช่น «วันศุกร์» หรือ «ช่วงบ่าย» หรือ «คาบ 3-5»")
        if "verb" not in kinds and ents:
            tips.append("เจอชื่อแล้วแต่ไม่รู้ว่าจะให้ทำอะไร เติมคำสั่ง เช่น «ไม่ว่าง» «ปิดใช้» «สอนไม่เกิน 4 คาบต่อวัน»")
    for u in unused[:3]:
        tips.append(f"ส่วน «{u}» ระบบไม่ได้ใช้ จึงไม่มีผลกับเงื่อนไข (ถ้าตั้งใจให้มีผล ลองเรียบเรียงเป็นคำสั่งสั้น ๆ)")
    return {"message": text, "spans": spans, "unused": unused, "known": known, "steps": steps, "tips": list(dict.fromkeys(tips)),
            "open": bool(tips or any(a.get("warn") for a in actions) or reply.get("rejected"))}
