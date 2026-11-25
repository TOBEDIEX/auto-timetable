"""Optional AI assistant.

* Works without any key: rule-based Thai parsing and rule-based explanations.
* With a key set (TT_LLM_BASE_URL+TT_LLM_API_KEY for e.g. gpt-oss-120b, or ANTHROPIC_API_KEY), a language model is used for (a) turning free-text
  requests into structured constraint changes and (b) writing the result explanation.

The model never changes anything by itself. It only *proposes* actions; every action is
validated by code against the real data (teacher exists, value ranges, slot syntax) and
the user must confirm before anything is applied.
"""
from __future__ import annotations

import json
import os
import re
from typing import Optional

from .loader import _fz, parse_slots
from .model import DAY_NAMES, DAY_SHORT, Problem

LLM_URL = "https://api.anthropic.com/v1/messages"
SOFT_KEYS = {"group_gaps": "คาบว่างของกลุ่มเรียน", "teacher_gaps": "คาบว่างของครู", "spread": "วิชาเดียวกันซ้ำวันเดียวกัน",
             "late": "คาบดึก (หลัง 16:00)"}

# Provider selection (first match wins):
#   1. TT_LLM_BASE_URL + TT_LLM_API_KEY  -> any OpenAI-compatible /chat/completions endpoint
#      (Groq, OpenRouter, Cerebras, Together, a local vLLM/Ollama ... e.g. model openai/gpt-oss-120b)
#   2. ANTHROPIC_API_KEY                 -> Anthropic Messages API
DEFAULT_OPENAI_MODEL = "openai/gpt-oss-120b"


def _openai_cfg() -> Optional[tuple[str, str]]:
    base, key = os.environ.get("TT_LLM_BASE_URL", "").strip(), os.environ.get("TT_LLM_API_KEY", "").strip()
    return (base.rstrip("/"), key) if base and key else None


def llm_available() -> bool:
    return bool(_openai_cfg() or os.environ.get("ANTHROPIC_API_KEY"))


def llm_info() -> dict:
    if _openai_cfg():
        return {"provider": "openai-compatible", "model": os.environ.get("TT_LLM_MODEL", DEFAULT_OPENAI_MODEL)}
    if os.environ.get("ANTHROPIC_API_KEY"):
        return {"provider": "anthropic", "model": os.environ.get("TT_LLM_MODEL", "claude-haiku-5-5")}
    return {"provider": None, "model": None}


def call_llm(system: str, user: str, max_tokens: int = 900) -> str:
    return call_llm_chat(system, [{"role": "user", "content": user}], max_tokens)


def call_llm_chat(system: str, messages: list[dict], max_tokens: int = 900) -> str:
    """messages = [{"role": "user"|"assistant", "content": str}, ...]"""
    import httpx
    cfg = _openai_cfg()
    if cfg:
        base, key = cfg
        # gpt-oss is a reasoning model: hidden reasoning tokens count against max_tokens, so leave headroom
        # (but not too much: free tiers count the reserved max_tokens against the per-minute token limit).
        body = {"model": os.environ.get("TT_LLM_MODEL", DEFAULT_OPENAI_MODEL), "max_tokens": max_tokens + 800,
                "temperature": 0.2, "messages": [{"role": "system", "content": system}] + messages}
        effort = os.environ.get("TT_LLM_EFFORT", "low").strip()
        if effort:
            body["reasoning_effort"] = effort
        r = httpx.post(f"{base}/chat/completions", timeout=60, json=body,
                       headers={"Authorization": f"Bearer {key}", "content-type": "application/json"})
        r.raise_for_status()
        msg = (r.json().get("choices") or [{}])[0].get("message") or {}
        text = (msg.get("content") or "").strip()
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()  # some hosts inline the reasoning
        if not text:
            raise ValueError("empty LLM reply")
        return text
    r = httpx.post(
        LLM_URL, timeout=40,
        headers={"x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01",
                 "content-type": "application/json"},
        json={"model": os.environ.get("TT_LLM_MODEL", "claude-haiku-5-5"), "max_tokens": max_tokens,
              "system": system, "messages": messages},
    )
    r.raise_for_status()
    return "".join(b.get("text", "") for b in r.json().get("content", []) if b.get("type") == "text")


# ------------------------------------------------------------------ instructions -> actions
def _find_teacher(prob: Problem, ref: str):
    ref = str(ref or "").strip()
    if ref in prob.teachers:
        return prob.teachers[ref]
    key = _fz(re.sub(r"^(ครู|อาจารย์|อ\.|คุณครู)", "", ref))
    hits = [t for t in prob.teachers.values() if key and (_fz(re.sub(r"^(ครู|อาจารย์)", "", t.name)) == key or _fz(t.name) == _fz(ref))]
    if len(hits) == 1:
        return hits[0]
    hits = [t for t in prob.teachers.values() if key and key in _fz(t.name)]
    return hits[0] if len(hits) == 1 else None


_DAY_ALIASES = {"พฤหัส": 3, "mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


def _day_index(name) -> Optional[int]:
    n = re.sub(r"^วัน", "", str(name or "").strip().lower())
    for i, full in enumerate(DAY_NAMES):
        if n == full or n == DAY_SHORT[i].rstrip(".") or (len(n) >= 3 and n[:3] == full[:3] and n.startswith(full[:3]) and len(n) <= len(full)):
            return i
    return _DAY_ALIASES.get(n) if n in _DAY_ALIASES else _DAY_ALIASES.get(n[:3])


def _slots_from_days(a: dict) -> tuple[Optional[str], str]:
    """Structured form {"days":["จันทร์","พุธ"],"from":2,"to":2} -> 'จ.2-2;พ.2-2'. No 'from' = the whole day."""
    days = a.get("days")
    if not isinstance(days, list) or not days:
        return None, "ต้องระบุวัน"
    idx = []
    for dn in days:
        i = _day_index(dn)
        if i is None:
            return None, f"ไม่รู้จักวัน '{dn}'"
        idx.append(i)
    f, t = a.get("from"), a.get("to", a.get("from"))
    toks = []
    for i in idx:
        letter = DAY_SHORT[i].rstrip(".")
        if f is None:
            toks.append(letter)
        else:
            try:
                f_, t_ = int(f), int(t)
            except (TypeError, ValueError):
                return None, "คาบต้องเป็นจำนวนเต็ม"
            toks.append(f"{letter}.{f_}-{t_}")
    return ";".join(toks), ""


def describe_slots(slots: set, cfg) -> str:
    """Readable form of {(day, period)} for the confirm screen, e.g. 'จันทร์ คาบ 2 (09:00); พุธ คาบ 2 (09:00)'.
    Built from the parsed slots, not from the model's own wording, so a wrong day cannot hide behind a nice sentence."""
    out = []
    for d in sorted({d for d, _ in slots}):
        ps = sorted(p for dd, p in slots if dd == d)
        runs, start = [], ps[0]
        for prev, cur in zip(ps, ps[1:] + [None]):
            if cur is None or cur != prev + 1:
                runs.append((start, prev))
                start = cur
        name = DAY_NAMES[d] if d < len(DAY_NAMES) else str(d + 1)
        for a, b in runs:
            out.append(f"{name} คาบ {a + 1}" + (f"-{b + 1}" if b != a else "") + f" ({cfg.time_of(a)})")
    return "; ".join(out)


def validate_action(prob: Problem, a: dict) -> tuple[Optional[dict], str]:
    """Return (clean_action, error). Anything not recognised or out of range is rejected."""
    kind = a.get("action")
    if kind in ("teacher_unavailable", "teacher_max_per_day"):
        t = _find_teacher(prob, a.get("teacher"))
        if t is None:
            return None, f"ไม่พบครู '{a.get('teacher')}' (หรือชื่อกำกวมหลายคน)"
        if kind == "teacher_unavailable":
            if a.get("days") is not None:
                built, derr = _slots_from_days(a)
                if built is None:
                    return None, derr
                a = {**a, "slots": built}
            slots, bad = parse_slots(str(a.get("slots", "")), prob.config)
            if bad or not slots:
                return None, f"อ่านช่วงเวลา '{a.get('slots')}' ไม่ได้"
            lab = ";".join(sorted({f"{DAY_SHORT[d]}{p + 1}" for d, p in slots}))
            return ({"action": kind, "teacher": t.id, "slots": str(a["slots"]),
                     "text": f"ครู {t.name} ไม่ว่าง {describe_slots(slots, prob.config)} ({len(slots)} คาบ)"}, "")
        try:
            v = int(a.get("value"))
        except (TypeError, ValueError):
            return None, "ค่าคาบสูงสุดต้องเป็นจำนวนเต็ม"
        if not 1 <= v <= prob.config.periods:
            return None, f"ค่าต้องอยู่ระหว่าง 1-{prob.config.periods}"
        return {"action": kind, "teacher": t.id, "value": v, "text": f"ครู {t.name} สอนไม่เกิน {v} คาบ/วัน"}, ""
    if kind == "set_weight":
        k = a.get("key")
        if k not in SOFT_KEYS:
            return None, f"ไม่รู้จักเงื่อนไขเสริม '{k}'"
        try:
            v = int(a.get("value"))
        except (TypeError, ValueError):
            return None, "น้ำหนักต้องเป็นจำนวนเต็ม"
        if not 0 <= v <= 20:
            return None, "น้ำหนักต้องอยู่ระหว่าง 0-20"
        return {"action": kind, "key": k, "value": v, "text": f"น้ำหนัก '{SOFT_KEYS[k]}' = {v}"}, ""
    return None, f"ไม่รู้จักคำสั่ง '{kind}'"


_DAYS = r"(จันทร์|อังคาร|พุธ|พฤหัสบดี|พฤหัส|ศุกร์|เสาร์|อาทิตย์)"


def rule_based_parse(prob: Problem, text: str) -> list[dict]:
    """Small Thai pattern parser used when no LLM key is configured."""
    out = []
    for line in re.split(r"[\n;]+", text):
        line = line.strip()
        if not line:
            continue
        m = re.search(r"(?:ครู|อาจารย์|อ\.)\s*([^\s]+(?:\s\d+)?)\s*ไม่ว่าง\s*(?:วัน)?\s*" + _DAYS + r"(?:\s*คาบ\s*(\d+)(?:\s*-\s*(\d+))?)?", line)
        if m:
            day = {"พฤหัส": "พฤหัสบดี"}.get(m.group(2), m.group(2))
            slots = day if not m.group(3) else f"{day}.{m.group(3)}" + (f"-{m.group(4)}" if m.group(4) else "")
            out.append({"action": "teacher_unavailable", "teacher": m.group(1), "slots": slots})
            continue
        m = re.search(r"(?:ครู|อาจารย์|อ\.)\s*([^\s]+(?:\s\d+)?)\s*สอน\s*ไม่เกิน\s*(\d+)\s*คาบ", line)
        if m:
            out.append({"action": "teacher_max_per_day", "teacher": m.group(1), "value": int(m.group(2))})
            continue
        m = re.search(r"(เพิ่ม|ลด)\s*น้ำหนัก\s*(คาบว่างครู|คาบว่างกลุ่ม|คาบว่าง|กระจายวิชา|วิชาซ้ำ)\s*(?:เป็น|=)?\s*(\d+)?", line)
        if m:
            key = {"คาบว่างครู": "teacher_gaps", "คาบว่างกลุ่ม": "group_gaps", "คาบว่าง": "group_gaps",
                   "กระจายวิชา": "spread", "วิชาซ้ำ": "spread"}[m.group(2)]
            out.append({"action": "set_weight", "key": key, "value": int(m.group(3)) if m.group(3) else (12 if m.group(1) == "เพิ่ม" else 2)})
    return out


LLM_SYSTEM = """You convert Thai/English timetable requests into JSON actions. Reply with ONLY a JSON array.
Allowed actions:
{"action":"teacher_unavailable","teacher":"<teacher id or name>","slots":"<slot list>"}
{"action":"teacher_max_per_day","teacher":"<id or name>","value":<int>}
{"action":"set_weight","key":"group_gaps|teacher_gaps|spread|late","value":<0-20>}
Slot list = items joined by ';'. Day letters: จ อ พ พฤ ศ ส อา. Item forms: "ศ" (whole Friday), "ศ.3" (period 3), "ศ.6-12" (periods 6 to 12).
Periods are numbered from 1 and the college timetable is described in the user message (use it to turn "morning",
"afternoon", "after 15:00" into period numbers). Only use teachers from the given list; never invent one.
If a request cannot be expressed with these actions, return []."""


def _schedule_hint(prob: Problem) -> str:
    c = prob.config
    rows = [f"{i + 1}={c.time_of(i)}" + ("(พักกลางวัน)" if c.is_break(i) else "") for i in range(c.periods)]
    return "Periods: " + ", ".join(rows) + f". Days: {c.days} per week starting Monday."


def propose(prob: Problem, text: str, use_llm: bool = True) -> dict:
    raw: list = []
    mode = "rule"
    if use_llm and llm_available():
        names = ", ".join(f"{t.id}={t.name}" for t in list(prob.teachers.values())[:200])
        try:
            reply = call_llm(LLM_SYSTEM, f"{_schedule_hint(prob)}\nTeachers: {names}\n\nRequest:\n{text}", 600)
            a, b = reply.find("["), reply.rfind("]")
            raw = json.loads(reply[a:b + 1]) if a >= 0 <= b else []
            mode = "llm"
        except Exception as e:  # network/model failure must not break the feature
            raw = rule_based_parse(prob, text)
            mode = f"rule (LLM ใช้ไม่ได้: {type(e).__name__})"
    else:
        raw = rule_based_parse(prob, text)
    actions, rejected = [], []
    for a in raw if isinstance(raw, list) else []:
        if not isinstance(a, dict):
            continue
        clean, err = validate_action(prob, a)
        (actions if clean else rejected).append(clean or {"error": err, "raw": a})
    if not raw and mode == "llm":
        sample = ", ".join(t.name for t in list(prob.teachers.values())[:5])
        rejected.append({"error": f"LLM ไม่พบคำสั่งที่ทำได้ ตรวจชื่อครูให้ตรงกับข้อมูล (เช่น {sample}) หรือระบุวัน/คาบให้ชัด", "raw": text})
    elif not raw:
        rejected.append({"error": "ไม่พบคำสั่งที่ระบบเข้าใจ ลองรูปแบบ: ครูสมศรี ไม่ว่างวันศุกร์ / ครูวิชัย สอนไม่เกิน 4 คาบ / เพิ่มน้ำหนักคาบว่างครู 10", "raw": text})
    return {"mode": mode, "actions": actions, "rejected": rejected}


def apply_actions(prob: Problem, weights: dict, actions: list[dict]) -> list[str]:
    done = []
    for a in actions:
        clean, err = validate_action(prob, a)  # re-validate: never trust the client
        if not clean:
            continue
        if clean["action"] == "teacher_unavailable":
            slots, _ = parse_slots(clean["slots"], prob.config)
            prob.teachers[clean["teacher"]].unavailable |= slots
        elif clean["action"] == "teacher_max_per_day":
            prob.teachers[clean["teacher"]].max_per_day = clean["value"]
        else:
            weights[clean["key"]] = clean["value"]
        done.append(clean["text"])
    return done


# ------------------------------------------------------------------ recorded conditions (can be undone)
CHAT_ACTIONS = ("teacher_unavailable", "teacher_max_per_day")  # soft-rule weights are no longer offered to users


def apply_conditions(prob: Problem, actions: list[dict]) -> tuple[list[dict], list[str]]:
    """Apply validated actions and return (records, skipped_texts). A record keeps what is needed to undo it later."""
    import uuid
    out, skipped = [], []
    for a in actions:
        clean, _err = validate_action(prob, a)  # re-validate: never trust the client
        if not clean or clean["action"] not in CHAT_ACTIONS:
            continue
        t = prob.teachers[clean["teacher"]]
        rec = {"id": uuid.uuid4().hex[:8], "action": clean["action"], "teacher": t.id, "text": clean["text"]}
        if clean["action"] == "teacher_unavailable":
            slots, _ = parse_slots(clean["slots"], prob.config)
            added = sorted(slots - t.unavailable)
            if not added:
                skipped.append(clean["text"] + " (มีอยู่แล้ว)")
                continue
            t.unavailable |= slots
            rec["added"] = [list(x) for x in added]
        else:
            rec["prev"], rec["value"] = t.max_per_day, clean["value"]
            if rec["prev"] == clean["value"]:
                skipped.append(clean["text"] + " (เป็นค่านี้อยู่แล้ว)")
                continue
            t.max_per_day = clean["value"]
        out.append(rec)
    return out, skipped


def revert_condition(prob: Problem, rec: dict) -> None:
    t = prob.teachers.get(rec.get("teacher"))
    if t is None:
        return
    if rec["action"] == "teacher_unavailable":
        t.unavailable -= {tuple(x) for x in rec.get("added", [])}
    elif rec["action"] == "teacher_max_per_day":
        t.max_per_day = rec.get("prev", t.max_per_day)


# ------------------------------------------------------------------ explanation
def summary_lines(report: dict) -> tuple[list[str], list]:
    v, m = report["verification"], report["metrics"]
    lines: list[str] = []
    lines.append(f"วางได้ {m['placed_periods']}/{m['demand_periods']} คาบ, conflict {v['conflicts']} จุด, อัตราใช้ห้อง {m['room_utilization_pct']}%.")
    bad = [c["label"] for c in v["checks"] if not c["ok"]]
    lines.append("เงื่อนไขที่ยังไม่ผ่าน: " + ", ".join(bad) if bad else "เงื่อนไขบังคับผ่านครบทุกข้อ")
    un = report.get("unplaced") or []
    if un:
        lines.append(f"มี {len(un)} บล็อกที่วางไม่ได้ สาเหตุที่พบบ่อย:")
        seen = {}
        for u in un:
            for r in u["reasons"]:
                seen[r] = seen.get(r, 0) + 1
        for r, n in sorted(seen.items(), key=lambda x: -x[1])[:4]:
            lines.append(f"  - {r} ({n} บล็อก)")
        lines.append("ทางแก้: เพิ่มห้อง/ลดคาบของวิชาที่ติด, ย้ายวิชาไปครูที่โหลดน้อยกว่า, หรือเพิ่มเวลาประมวลผลแล้วจัดใหม่")
    cmp_ = report.get("comparison") or []
    base = next((c for c in cmp_ if c["method"] == "greedy"), None)
    main = next((c for c in cmp_ if c["method"] == "cpsat"), None)
    if base and main and base["soft"]:
        lines.append(f"เทียบ baseline (greedy): โทษ soft {base['soft']} → {main['soft']} (ลด {round(100 * (base['soft'] - main['soft']) / base['soft'])}%), conflict {base['conflicts']} → {main['conflicts']}")
    return lines, un


def explain(report: dict, use_llm: bool = True) -> dict:
    lines, un = summary_lines(report)
    text = "\n".join(lines)
    mode = "rule"
    if use_llm and llm_available():
        try:
            facts = json.dumps({"summary": lines, "unplaced_reasons": [u["reasons"] for u in un[:10]]}, ensure_ascii=False)
            text = call_llm("คุณคือผู้ช่วยอธิบายผลการจัดตารางสอนให้ผู้ดูแลระบบฟังเป็นภาษาไทย กระชับ 5-8 บรรทัด ใช้เฉพาะข้อเท็จจริงที่ให้มา ห้ามแต่งตัวเลขเพิ่ม",
                            facts, 500)
            mode = "llm"
        except Exception as e:
            mode = f"rule (LLM ใช้ไม่ได้: {type(e).__name__})"
    return {"mode": mode, "text": text}


# ------------------------------------------------------------------ chat with memory + clarifying questions
CHAT_SYSTEM = """You are the timetable assistant of a college scheduling system. You talk with the administrator in Thai.
Reply with ONLY one JSON object, no other text. Its shape depends on "type":
{"type":"ask","text":"<ONE short Thai question>"}
   -> use when the request is ambiguous or incomplete (which day? which teacher, several match? which period?).
{"type":"propose","text":"<Thai: what you will do + every assumption you made>","actions":[ ...actions... ]}
   -> use only when you are sure what is meant.
{"type":"answer","text":"<Thai answer>"}
   -> for questions about the data or the latest results. Use ONLY the facts given below; if the fact is not given, say you do not know.
Allowed actions:
{"action":"teacher_unavailable","teacher":"<teacher id>","days":["จันทร์","พุธ"],"from":<first period>,"to":<last period>}
   (days = full Thai day names; "from"/"to" are period numbers from the period table; omit both when the whole day is unavailable)
{"action":"teacher_max_per_day","teacher":"<teacher id>","value":<int>}
Rules: never invent or guess a teacher - if the name matches none or several, ask. If a time is given without a day, ask which
day(s) (do not assume every day). Remember what the user already told you in this conversation and do not ask for it again.
Convert times to period numbers yourself with the period table, do not ask the user for periods: "ช่วงเช้า" = the periods before the lunch
break, "ช่วงบ่าย" = the periods after it, "9 โมง" = the period that starts at 09:00. Ask one question at a time.
For a question about the data or results, answer directly from the facts (type "answer"); do not ask a question back unless the
question itself is unclear. If the facts do not contain the answer, say so."""

MAX_HISTORY = 12
MAX_ASKS = 3  # after this many questions in a row the model must stop asking


def _teacher_list(prob: Problem, hist: list[dict]) -> str:
    """All teachers when there are few; otherwise only those mentioned by name (keeps the prompt small)."""
    ts = list(prob.teachers.values())
    if len(ts) <= 60:
        return ", ".join(f"{t.id}={t.name}" for t in ts)
    said = _fz(" ".join(m["content"] for m in hist if m["role"] == "user"))
    hit = [t for t in ts if len(_fz(re.sub(r"^(ครู|อาจารย์)", "", t.name))) >= 2 and _fz(re.sub(r"^(ครู|อาจารย์)", "", t.name)) in said]
    if hit:
        return ", ".join(f"{t.id}={t.name}" for t in hit[:40]) + f" (matches only; {len(ts)} teachers in total)"
    return f"(none matches the name the user typed; {len(ts)} teachers in total - ask for the exact name)"


def _chat_context(prob: Problem, facts: Optional[list[str]], hist: Optional[list[dict]] = None) -> str:
    parts = [_schedule_hint(prob), "Teachers: " + _teacher_list(prob, hist or [])]
    if facts:
        parts.append("Latest results (facts):\n" + "\n".join(facts))
    else:
        parts.append("No timetable has been generated yet.")
    return "\n".join(parts)


def _parse_json_object(text: str) -> Optional[dict]:
    a, b = text.find("{"), text.rfind("}")
    if a < 0 or b <= a:
        return None
    try:
        obj = json.loads(text[a:b + 1])
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def _clean_history(messages) -> list[dict]:
    out = []
    for m in (messages or [])[-MAX_HISTORY:]:
        if isinstance(m, dict) and m.get("role") in ("user", "assistant") and str(m.get("content", "")).strip():
            out.append({"role": m["role"], "content": str(m["content"]).strip()[:1000], "kind": m.get("kind")})
    while out and out[0]["role"] != "user":
        out.pop(0)
    return out


def _trailing_asks(hist: list[dict]) -> int:
    n = 0
    for m in reversed(hist):
        if m["role"] == "user":
            continue
        if m.get("kind") == "ask":
            n += 1
        else:
            break
    return n


def _validate_all(prob: Problem, raw) -> tuple[list[dict], list[dict]]:
    actions, rejected = [], []
    for a in raw if isinstance(raw, list) else []:
        if not isinstance(a, dict):
            continue
        clean, err = validate_action(prob, a)
        if clean and clean["action"] not in CHAT_ACTIONS:
            clean, err = None, "เงื่อนไขชนิดนี้ไม่เปิดให้ตั้งผ่านแชท"
        (actions if clean else rejected).append(clean or {"error": err, "raw": a})
    return actions, rejected


def chat(prob: Problem, messages, facts: Optional[list[str]] = None) -> dict:
    """One assistant turn. Returns {"mode","type":"ask|propose|answer","text","actions","rejected"}."""
    hist = _clean_history(messages)
    if not hist or hist[-1]["role"] != "user":
        return {"mode": "rule", "type": "answer", "text": "พิมพ์คำสั่งหรือคำถามได้เลย", "actions": [], "rejected": []}
    last = hist[-1]["content"]

    if not llm_available():  # no key: single-shot rule parser, nothing to remember
        actions, rejected = _validate_all(prob, rule_based_parse(prob, last))
        if actions:
            return {"mode": "rule", "type": "propose", "text": "แปลงคำสั่งได้ดังนี้ (โหมดไม่มี LLM)", "actions": actions, "rejected": rejected}
        return {"mode": "rule", "type": "answer", "rejected": rejected, "actions": [],
                "text": "ยังไม่ได้ตั้งค่า LLM จึงคุยต่อเนื่องไม่ได้ ลองรูปแบบ: ครูสมศรี ไม่ว่างวันศุกร์ / ครูวิชัย สอนไม่เกิน 4 คาบ / เพิ่มน้ำหนักคาบว่างครู 10"}

    system = CHAT_SYSTEM + "\n\n" + _chat_context(prob, facts, hist)
    if _trailing_asks(hist) >= MAX_ASKS:
        system += "\n\nYou have already asked several questions. Do NOT ask again: either propose with your assumptions stated in text, or answer that you cannot."
    msgs = [{"role": m["role"], "content": m["content"]} for m in hist]
    try:
        reply = call_llm_chat(system, msgs, 700)
        obj = _parse_json_object(reply)
        if obj is None:  # plain text instead of JSON: show it, do not act on it
            return {"mode": "llm", "type": "answer", "text": reply[:1500], "actions": [], "rejected": []}
        typ = obj.get("type") if obj.get("type") in ("ask", "propose", "answer") else "answer"
        actions, rejected = ([], [])
        if typ == "propose":
            actions, rejected = _validate_all(prob, obj.get("actions"))
            if rejected:  # one self-correction round: tell the model what the checker rejected
                fix = "The checker rejected: " + "; ".join(x["error"] for x in rejected) + \
                      ". Reply again with the JSON object: fix it, or ask the user if you need more information."
                reply2 = call_llm_chat(system, msgs + [{"role": "assistant", "content": reply}, {"role": "user", "content": fix}], 700)
                obj2 = _parse_json_object(reply2)
                if obj2 is not None:
                    obj = obj2
                    typ = obj.get("type") if obj.get("type") in ("ask", "propose", "answer") else "answer"
                    actions, rejected = _validate_all(prob, obj.get("actions")) if typ == "propose" else ([], [])
            if typ == "propose" and not actions:
                typ = "ask" if not rejected else "answer"
        text = str(obj.get("text") or "").strip()[:1500]
        if typ == "propose" and not text:
            text = "ผมเสนอเงื่อนไขดังนี้"
        if not text:
            text = "ไม่แน่ใจว่าหมายถึงอะไร ช่วยบอกให้ชัดขึ้นอีกนิดได้ไหม" if typ != "answer" else "ไม่มีข้อมูลพอจะตอบ"
        return {"mode": "llm", "type": typ, "text": text, "actions": actions, "rejected": rejected}
    except Exception as e:  # network/model failure must not break the feature
        actions, rejected = _validate_all(prob, rule_based_parse(prob, last))
        code = getattr(getattr(e, "response", None), "status_code", None)
        why = {429: "โควตา/ความถี่ของ API เต็ม รอสักครู่แล้วลองใหม่", 401: "API key ไม่ถูกต้อง", 403: "API key ไม่มีสิทธิ์หรือเครือข่ายถูกบล็อก"}.get(code, type(e).__name__)
        note = f"LLM ใช้ไม่ได้ ({why})"
        if actions:
            return {"mode": f"rule ({note})", "type": "propose", "text": f"{note} จึงแปลงด้วยกฎแทน", "actions": actions, "rejected": rejected}
        return {"mode": f"rule ({note})", "type": "answer", "text": f"{note} หรือใช้รูปแบบ: ครูสมศรี ไม่ว่างวันศุกร์", "actions": [], "rejected": rejected}
