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
from .model import DAY_SHORT, Problem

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
    import httpx
    cfg = _openai_cfg()
    if cfg:
        base, key = cfg
        # gpt-oss is a reasoning model: hidden reasoning tokens count against max_tokens, so leave headroom.
        body = {"model": os.environ.get("TT_LLM_MODEL", DEFAULT_OPENAI_MODEL), "max_tokens": max_tokens + 1500,
                "temperature": 0.2,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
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
              "system": system, "messages": [{"role": "user", "content": user}]},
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


def validate_action(prob: Problem, a: dict) -> tuple[Optional[dict], str]:
    """Return (clean_action, error). Anything not recognised or out of range is rejected."""
    kind = a.get("action")
    if kind in ("teacher_unavailable", "teacher_max_per_day"):
        t = _find_teacher(prob, a.get("teacher"))
        if t is None:
            return None, f"ไม่พบครู '{a.get('teacher')}' (หรือชื่อกำกวมหลายคน)"
        if kind == "teacher_unavailable":
            slots, bad = parse_slots(str(a.get("slots", "")), prob.config)
            if bad or not slots:
                return None, f"อ่านช่วงเวลา '{a.get('slots')}' ไม่ได้"
            lab = ";".join(sorted({f"{DAY_SHORT[d]}{p + 1}" for d, p in slots}))
            return ({"action": kind, "teacher": t.id, "slots": str(a["slots"]),
                     "text": f"ครู {t.name} ไม่ว่าง {a['slots']} ({len(slots)} คาบ)"}, "")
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


# ------------------------------------------------------------------ explanation
def explain(report: dict, use_llm: bool = True) -> dict:
    v, m = report["verification"], report["metrics"]
    lines = []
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
