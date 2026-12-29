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
import time
from collections import defaultdict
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


def llm_configured() -> bool:
    """A key is set on the server (whatever the administrator chose in the settings page)."""
    return bool(_openai_cfg() or os.environ.get("ANTHROPIC_API_KEY"))


def llm_available() -> bool:
    from . import admin as _adm
    return llm_configured() and bool(_adm.get("llm_enabled"))


def llm_info() -> dict:
    if _openai_cfg():
        return {"provider": "openai-compatible", "model": os.environ.get("TT_LLM_MODEL", DEFAULT_OPENAI_MODEL)}
    if os.environ.get("ANTHROPIC_API_KEY"):
        return {"provider": "anthropic", "model": os.environ.get("TT_LLM_MODEL", "claude-haiku-5-5")}
    return {"provider": None, "model": None}


def _retry_after(r) -> float:
    """Seconds the host asks us to wait after a 429 (Retry-After header, or 'try again in 7.5s' in the body)."""
    try:
        return float(r.headers.get("retry-after"))
    except (TypeError, ValueError):
        pass
    m = re.search(r"try again in (?:(\d+)m)?\s*([\d.]+)s", getattr(r, "text", "") or "")
    return (int(m.group(1) or 0) * 60 + float(m.group(2))) if m else 5.0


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
        spare = os.environ.get("TT_LLM_FALLBACK_MODEL", "openai/gpt-oss-20b" if "groq.com" in base else "").strip()
        for attempt in (0, 1, 2):
            r = httpx.post(f"{base}/chat/completions", timeout=60, json=body,
                           headers={"Authorization": f"Bearer {key}", "content-type": "application/json"})
            wait = _retry_after(r) if r.status_code == 429 else None
            if wait is None or attempt == 2:
                break
            if spare and spare != body["model"]:   # limits are counted per model: the smaller one answers now (the code checks its proposal all the same)
                body["model"] = spare
                continue
            if wait > 25:
                break
            time.sleep(wait + 0.5)  # free tiers refill within seconds: wait once instead of failing the demo
            spare = ""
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
from . import conditions, rules_th  # noqa: E402
from .privacy import Mask  # noqa: E402
from .conditions import describe_slots, find_teacher as _find_teacher  # noqa: E402,F401  (re-exported)

CHAT_ACTIONS = conditions.KINDS  # soft-rule weights are no longer offered to users


def validate_action(prob: Problem, a: dict) -> tuple[Optional[dict], str]:
    """Return (clean_action, error). Anything not recognised or out of range is rejected."""
    kind = a.get("action")
    if kind in conditions.KINDS:
        return conditions.validate(prob, a)
    if kind == "set_weight":  # kept for the old single-shot API; the chat does not offer it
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
        mask = Mask(prob)   # names stay here: the outside model sees codes
        try:
            reply = mask.show(call_llm(LLM_SYSTEM, mask.hide(f"{_schedule_hint(prob)}\nTeachers: {names}\n\nRequest:\n{text}"), 600))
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
    """Old API: apply and return the texts (no undo records). The UI uses conditions.apply_conditions."""
    done = []
    for a in actions:
        clean, err = validate_action(prob, a)  # re-validate: never trust the client
        if not clean:
            continue
        if clean["action"] == "set_weight":
            weights[clean["key"]] = clean["value"]
            done.append(clean["text"])
        else:
            recs, _ = conditions.apply_conditions(prob, [clean], [])
            done += [r["text"] for r in recs]
    return done


apply_conditions = conditions.apply_conditions
revert_condition = conditions.revert_condition
impact = conditions.impact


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


def explain(report: dict, use_llm: bool = True, prob: Optional[Problem] = None) -> dict:
    lines, un = summary_lines(report)
    text = "\n".join(lines)
    mode = "rule"
    if use_llm and llm_available():
        try:
            facts = json.dumps({"summary": lines, "unplaced_reasons": [u["reasons"] for u in un[:10]]}, ensure_ascii=False)
            mask = Mask(prob)
            text = call_llm("คุณคือผู้ช่วยอธิบายผลการจัดตารางสอนให้ผู้ดูแลระบบฟังเป็นภาษาไทย กระชับ 5-8 บรรทัด ใช้เฉพาะข้อเท็จจริงที่ให้มา ห้ามแต่งตัวเลขเพิ่ม",
                            mask.hide(facts), 500)
            text = mask.show(text)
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
Time-based actions take "days" (full Thai day names, or "ทุกวัน" for every day) and optional "from"/"to" (period numbers from the
period table). Omit "from"/"to" when the whole day is meant.
 day/time:  {"action":"block_time","days":[..],"from":n,"to":n}                 nobody can use these periods (close a day, cut late periods)
            {"action":"group_unavailable","group":"<group id>","days":[..],"from":n,"to":n}
 rooms:     {"action":"room_unavailable","room":"<room id>","days":[..],"from":n,"to":n}
 subjects:  {"action":"subject_periods","subject":"<subject id or name>","group":"<group id, optional>","value":<periods per week, 0 = cancel>}
            {"action":"subject_pin","subject":"..","group":"<required when the subject exists in several groups>","day":"ศุกร์","period":3}
            {"action":"subject_forbid","subject":"..","group":"..","days":[..],"from":n,"to":n}
 facts:     {"action":"teacher_role","teachers":["<teacher id>",..],"role":"หัวหน้า","dept":"<แผนก, optional>"}   (tell the system who is head / which department)
            {"action":"group_advisor","group":"<group id>","teachers":["<teacher id>",..]}                       (class advisor)
            {"action":"room_type","rooms":["<room id>",..],"type":"คอมพิวเตอร์"}                                (what kind of room it is)
            {"action":"subject_type","subject":"..","group":"<optional>","room_type":"<kind>"}                  (what kind of room the subject needs)
 rules:     {"action":"teacher_hours","who":{"teacher":"<id>"}|{"role":"หัวหน้า"}|{"dept":"คอมพิวเตอร์"}|{"all":true},"min":n,"max":n}   (weekly teaching hours; 1 ชั่วโมง = 1 คาบ; min and/or max)
            {"action":"teacher_every_day","who":{ same choices as teacher_hours }}                                (must teach on every day)
            {"action":"subject_advisor_only","subject":"..","group":"<optional>"}                              (only the class advisor may teach it)
            {"action":"group_practice_limit","days":[..],"limit":n,"practice_kind":"T-P" (optional: only subjects of T theory + P practice hours, e.g. "1-4")}                                            (every class: at most n PRACTICE subjects on those days; "ทุกวัน" = every day)
            {"action":"subject_joint","subject":"..","groups":["<group id>",..optional]}                       (several groups attend this subject TOGETHER: same time, one shared room)
 wishes ("ถ้าเป็นไปได้ / ควร" - the system tries but NEVER gives up a placed class or a strict rule for them):
            {"action":"teacher_avoid","who":{ same choices as teacher_hours },"days":[..],"from":n,"to":n}      (would like to be free then)
            {"action":"soft_end","time":"17:00"}                                                               (students should not study from this time on)
            {"action":"teachers_even","who":{"role":"ครูประจำ"}|{"dept":".."}|{"all":true}}                    (similar weekly hours among them)
            {"action":"subject_same_teacher","subject":"<optional: omit = every subject>"}                     (one teacher for the same subject in every group)
 teachers:  {"action":"teacher_unavailable","teacher":"<teacher id>","days":[..],"from":n,"to":n}   (a teacher on leave: days ["ทุกวัน"])
            {"action":"teacher_max_per_day","teacher":"<teacher id>","value":<int>}
            {"action":"teacher_max_per_week","teacher":"<teacher id>","value":<int>}
            {"action":"teacher_replace","from_teacher":"<id>","to_teacher":"<id>","subject":"<optional>","group":"<optional>"}
Wording hints: "X เป็นหัวหน้า / หัวหน้าแผนก Y" = teacher_role; "ครูที่ปรึกษา" = group_advisor; "ห้อง X คือห้องคอมพิวเตอร์ / สนาม" = room_type;
"วิชา X ต้องเรียนห้องคอมพิวเตอร์ / ที่สนาม" = subject_type (and room_type too when the user just named which room it is);
"ต้องสอน อย่างน้อย N / ไม่เกิน N / N–M ชั่วโมง" = teacher_hours (min / max); "ต้องสอนทุกวัน" = teacher_every_day;
"นักเรียนไม่ควรเรียนเกิน 17.00" = soft_end; "ชั่วโมงสอนใกล้เคียงกัน" = teachers_even; "วิชาเดียวกันควรเป็นครูคนเดียวกัน" = subject_same_teacher;
"ครูผู้สอนต้องเป็นครูที่ปรึกษา" = subject_advisor_only; "เรียนรวมกัน / เรียนพร้อมกันทุกกลุ่ม" = subject_joint. A message may tell a fact AND set a rule ("ครูสมศรีเป็นหัวหน้าแผนก สอนได้ไม่เกิน 6 ชม."):
emit both actions, the fact first. If a rule needs a fact the user has not told yet (e.g. the head teachers), ask who first.
Example: "ครูสมศรี เป็นหัวหน้าแผนก ให้แกสอนได้ไม่เกิน 6 ช.ม ต่อสัปดาห์" -> actions [{"action":"teacher_role","teachers":["<id of สมศรี>"],"role":"หัวหน้า"},
{"action":"teacher_hours","who":{"teacher":"<id of สมศรี>"},"max":6}]  (the person is named, so the rule is about her, not about every head).
Scope: a rule about ONE named teacher uses who {"teacher":"<id>"} even when the same message makes that teacher the head; use who {"role":..}
only when the user speaks about all people with that role. When a message says a subject is taught "ที่สนาม / ที่ห้องคอมพิวเตอร์" you MUST
emit subject_type for that subject (and room_type when the room was just named) in addition to any subject_pin for its day and time.
"ล็อก / กำหนดให้เรียน / ย้ายไปเรียนที่ <day> คาบ n" = subject_pin; "ยกเลิกวิชา" = subject_periods with value 0;
"ลา / ไม่มา / ออก" (teacher) = teacher_unavailable with days ["ทุกวัน"], and if someone is named to cover, also teacher_replace.
For subject actions never ask about teachers or clashes: the checker validates availability itself, just emit the action.
Rules: never invent or guess a teacher - if the name matches none or several, ask. If a time is given without a day, ask which
day(s) (do not assume every day). Remember what the user already told you in this conversation and do not ask for it again.
Convert times to period numbers yourself with the period table, do not ask the user for periods: "ช่วงเช้า" = the periods before the lunch
break, "ช่วงบ่าย" = the periods after it, "9 โมง" = the period that starts at 09:00. Ask one question at a time.
For a question about the data or results, answer directly from the facts (type "answer"); do not ask a question back unless the
question itself is unclear. If the facts do not contain the answer, say so.
ALWAYS ENFORCED by the system (nothing to set; reply type "answer" that it is already guaranteed and can be checked in the tab สรุปผล):
a group never has two subjects at the same time; a teacher never teaches two subjects or two groups at the same time; a room never hosts
two subjects at the same time; the lunch break is never used; a subject only uses a room of its own type; a teacher only teaches subjects
he/she is allowed to teach; days start at the first period of the timetable.
ALREADY OPTIMISED (type "answer": the system already tries, nothing to set): finishing late, gaps in the day of students and teachers,
keeping the periods of one subject together in a block ("ไม่ควรฉีกคาบเรียน": answer that the system already keeps them together as far as the
lunch break and the 17:00 wish allow; nothing to set).
A wish that is only "if possible" / "ถ้าเป็นไปได้" / "ควร" uses the wish actions (teacher_avoid, soft_end, teachers_even, subject_same_teacher):
say in the text that it is a wish, not a rule. Never turn a wish into teacher_unavailable / block_time (those are strict: a class that
cannot be placed is simply dropped). Use the strict action only when the user says it must hold ("ไม่ว่าง", "ห้าม", "ต้อง", "ปิด").
NOT SUPPORTED (reply type "answer": say plainly that this cannot be set in chat yet and name the closest supported action; NEVER turn it
into a different action): anything not listed in the actions above.
The lunch break (the period marked พักกลางวัน in the period table) is already free for everybody: never emit an action for it.
"I want free time on <day> <hours>" (ต้องการเวลาว่าง): with "ถ้าเป็นไปได้" it is teacher_avoid; stated as fact ("ไม่ว่าง") it is teacher_unavailable;
one action per day when the hours differ.
Direction matters: "อย่างน้อย / ขั้นต่ำ / ไม่น้อยกว่า" means a MINIMUM: use teacher_hours with "min", never teacher_max_per_day / teacher_max_per_week.
"ไม่เกิน / สูงสุด" is a MAXIMUM: "max"."""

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


def _named_list(items, hist: list[dict], limit: int = 40) -> str:
    """items = [(id, name)]. Everything when short, otherwise only the entries the user mentioned by name."""
    if len(items) <= limit:
        return ", ".join(f"{i}={n}" for i, n in items)
    said = _fz(" ".join(m["content"] for m in hist if m["role"] == "user"))
    hit = [(i, n) for i, n in items if len(_fz(n)) >= 2 and (_fz(n) in said or _fz(str(i)) in said)]
    if hit:
        return ", ".join(f"{i}={n}" for i, n in hit[:limit]) + f" (matches only; {len(items)} in total)"
    return f"(none matches what the user typed; {len(items)} in total - ask for the exact name)"


def _chat_context(prob: Problem, facts: Optional[list[str]], hist: Optional[list[dict]] = None) -> str:
    hist = hist or []
    subjects = {}
    for c in prob.courses.values():
        subjects.setdefault(c.subject, c.code or c.id)
    def tag(t):
        bits = [x for x in (t.role, t.dept and f"แผนก{t.dept}", t.min_per_week is not None and f"min {t.min_per_week}h", t.max_per_week is not None and f"max {t.max_per_week}h",
                            t.every_day and "every day") if x]
        return f"{t.id}={t.name}" + (f" [{', '.join(map(str, bits))}]" if bits else "")

    def gtag(g):
        adv = ", ".join(prob.teachers[i].name for i in g.advisors if i in prob.teachers)
        return f"{g.id}={g.name} ({g.size} คน" + (f"; advisor: {adv}" if adv else "") + ")"

    def rtag(r):
        return f"{r.id}={r.name}" + (f" [{r.type}]" if r.type != "ทั่วไป" else "")

    kinds = defaultdict(list)
    for c in prob.courses.values():
        kinds[c.subject].append(c)
    stag = lambda name, code: f"{code}={name}" + (lambda cs: (f" [{cs[0].room_type}" + ("; joint class" if cs[0].joint else "") + "]") if cs[0].room_type != "ทั่วไป" or cs[0].joint else "")(kinds[name])
    parts = [_schedule_hint(prob), "Teachers: " + (", ".join(tag(t) for t in prob.teachers.values()) if len(prob.teachers) <= 60 else _teacher_list(prob, hist)),
             "Groups: " + (", ".join(gtag(g) for g in prob.groups.values()) if len(prob.groups) <= 40 else _named_list([(g.id, g.name) for g in prob.groups.values()], hist)),
             "Rooms: " + (", ".join(rtag(r) for r in prob.rooms.values()) if len(prob.rooms) <= 40 else _named_list([(r.id, r.name) for r in prob.rooms.values()], hist)),
             "Subjects: " + (", ".join(stag(n, c) for n, c in subjects.items()) if len(subjects) <= 40 else _named_list([(code, name) for name, code in subjects.items()], hist)),
             "Facts already known to the system are shown in [..] and (advisor: ..): never ask for them again."]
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


def _entities_of(prob: Problem, a: dict) -> list[tuple[str, str, str]]:
    """(kind, id, name) of everything an action points at (people, classes, rooms)."""
    out = []
    for key, table, kind in (("teacher", prob.teachers, "ครู"), ("from_teacher", prob.teachers, "ครู"), ("to_teacher", prob.teachers, "ครู"),
                             ("group", prob.groups, "กลุ่ม"), ("room", prob.rooms, "ห้อง")):
        x = table.get(a.get(key)) if a.get(key) else None
        if x is not None:
            out.append((kind, x.id, x.name))
    by_selector = str(a.get("who_label", "")).startswith(("ครูตำแหน่ง", "ครูแผนก", "ครูทุกคน"))   # "all heads" are not named in the text
    for key, table, kind in (("teachers", prob.teachers, "ครู"), ("rooms", prob.rooms, "ห้อง")):
        if not by_selector:
            out += [(kind, i, table[i].name) for i in a.get(key) or [] if i in table]
    return out


def _courses_of(prob: Problem, a: dict) -> list[tuple[str, str]]:
    """(code, subject) of the courses a SUBJECT action targets. A teacher swap lists the teacher's courses too, but the
    user named a person there, not subjects, so those are not checked."""
    if a.get("action") == "teacher_replace" or a.get("all_subjects"):   # "every subject" is not named one by one in the text
        return []
    return [(c.code or c.id, c.subject) for cid in a.get("course_ids") or [] if (c := prob.courses.get(cid)) is not None]


def _mentioned(blob: str, ident: str, name: str) -> bool:
    core = re.sub(r"^วิชา\s*", "", rules_th._title_free(name))   # "วิชาภาษาไทย" is mentioned by "ภาษาไทย"
    low = blob.lower()
    return (len(core) >= 2 and core.lower() in low) or (len(str(ident)) >= 3 and str(ident).lower() in low)


def _slot_set(prob: Problem, a: dict):
    if a.get("slots"):
        return frozenset(parse_slots(a["slots"], prob.config)[0])
    if a.get("day") in DAY_NAMES and a.get("period"):
        return frozenset({(DAY_NAMES.index(a["day"]), int(a["period"]) - 1)})
    return None


def _target(a: dict):
    return (a.get("action"), a.get("teacher"), a.get("from_teacher"), a.get("to_teacher"), a.get("group"), a.get("room"), tuple(a.get("course_ids") or ()),
            tuple(a.get("teachers") or ()))


def _second_opinion(prob: Problem, actions: list[dict], texts: list[str]) -> None:
    """The Thai rule parser is a second, independent reader. When it reads the same request about the same target but
    gets different times or numbers, the model's action is flagged (never rejected: either reading could be the right one)."""
    ruled = []
    for cand in dict.fromkeys([texts[-1], " ".join(texts)]):
        raw, _q, _sk = rules_th.parse_ex(prob, cand)
        ok, _rej = _validate_all(prob, raw)
        ruled += ok
    groups: dict = {}
    for a in actions:
        groups.setdefault(_target(a), []).append(a)
    for tgt, mine in groups.items():
        theirs = [r for r in ruled if _target(r) == tgt]
        if not theirs:
            continue
        # a request for two days may come back as one action or as two: compare the whole of what each reading closes
        union = lambda xs: frozenset().union(*[_slot_set(prob, x) or frozenset() for x in xs])
        vals = lambda xs: {x.get("value") for x in xs}
        if union(mine) != union(theirs) or vals(mine) != vals(theirs):
            said = "; ".join(dict.fromkeys(t.get("text", "") for t in theirs))
            only_mine = [a for a in mine if (_slot_set(prob, a) or frozenset()) - union(theirs)]   # slots the rule reader did not see
            for a in (only_mine or mine):   # name the action that goes beyond what was typed; when nothing does, the reading is just narrower
                a["warn"] = (a.get("warn", "") + ("; " if a.get("warn") else "ตรวจก่อนยืนยัน: ") +
                             "ตัวแปลงแบบกฎอ่านข้อความนี้ต่างจากโมเดล คือ “" + said + "”").strip()


MIN_WORDS = r"อย่างน้อย|ขั้นต่ำ|ไม่น้อยกว่า|ต้องไม่ต่ำกว่า|อย่างต่ำ"
SOFT_WORDS = r"ถ้าเป็นไปได้|ถ้าได้|ถ้าสะดวก|ควร(?!ปรึกษา)|น่าจะ|พยายาม|หากเป็นไปได้"


def _semantic_guard(prob: Problem, actions: list[dict], rejected: list[dict], blob: str) -> list[dict]:
    """Checks on MEANING that names and days cannot catch.
    - The user said 'at least' (a minimum) but the model proposed a cap ('at most'): the opposite rule is dropped.
    - Two proposals that pin the same subject at different times: the later one would silently replace the first, so only
      the first is kept.
    - The user said 'if possible' but every action here is a strict rule: warn that it is stricter than asked."""
    kept, seen_pin = [], {}
    for a in actions:
        if re.search(MIN_WORDS, blob) and (a.get("action") in ("teacher_max_per_week", "teacher_max_per_day") or (a.get("action") == "teacher_hours" and a.get("min") is None)):
            rejected.append({"error": "ข้อความบอก “อย่างน้อย” (ขั้นต่ำ) แต่ผมแปลงเป็น “ไม่เกิน” (เพดาน) ซึ่งความหมายตรงข้ามกัน จึงไม่เสนอ · ถ้าหมายถึงขั้นต่ำ ให้พิมพ์ใหม่เช่น “ครูสมศรีต้องสอนอย่างน้อย 18 ชั่วโมง”", "raw": a})
            continue
        if a.get("action") == "subject_pin":
            key = tuple(a.get("course_ids") or ())
            if key in seen_pin:
                rejected.append({"error": f"ล็อกวิชาเดียวกันซ้ำสองเวลา ({seen_pin[key]} และ {a.get('day')} คาบ {a.get('period')}) ใช้ได้แค่เวลาเริ่มเดียว จึงเก็บอันแรกไว้", "raw": a})
                continue
            seen_pin[key] = f"{a.get('day')} คาบ {a.get('period')}"
        kept.append(a)
    if re.search(SOFT_WORDS, blob):
        for a in kept:
            if a.get("action") in ("block_time", "teacher_unavailable", "group_unavailable", "room_unavailable", "subject_forbid", "subject_pin"):
                note = ("ข้อความบอก “ถ้าเป็นไปได้/ควร” (ไม่บังคับ) แต่ตั้งเป็นข้อบังคับเด็ดขาด ถ้าเวลานี้ทำให้จัดไม่ครบ ผลจะไม่ครบ"
                        + (" · ถ้าต้องการเป็นแค่ความต้องการ ให้พิมพ์ว่า “ถ้าเป็นไปได้ ... ต้องการเวลาว่าง”" if a.get("action") == "teacher_unavailable" else ""))
                a["warn"] = (a.get("warn", "") + "; " if a.get("warn") else "ตรวจก่อนยืนยัน: ") + note
    return kept


def _feasibility_warn(prob: Problem, actions: list[dict]) -> None:
    """Apply the proposal to a scratch copy and run the proofs: a rule that no timetable could satisfy (e.g. everybody at least
    18 hours when the data holds fewer periods than that) is flagged at once, before the user confirms. The real data is untouched."""
    import copy

    from . import filecheck
    rules = [a for a in actions if (a.get("action") in conditions.NEW_KINDS and a.get("action") not in conditions.SOFT_KINDS)
             or a.get("action") in ("teacher_max_per_week", "teacher_max_per_day")]   # a wish can never make the data impossible
    if not rules:
        return
    sim = copy.deepcopy(prob)
    before = {f["message"] for f in filecheck.feasibility(sim) if f["level"] == "error"}
    conditions.apply_conditions(sim, actions, [])
    new = [f["message"] for f in filecheck.feasibility(sim) if f["level"] == "error" and f["message"] not in before]
    if new:
        for a in rules:
            if a.get("action") in ("teacher_hours", "teacher_every_day", "subject_type", "room_type", "subject_advisor_only") and not a.get("soft"):
                a["warn"] = (a.get("warn", "") + "; " if a.get("warn") else "ตรวจก่อนยืนยัน: ") + "ทำไม่ได้แน่นอนตามข้อมูล: " + new[0][:230]
                break


def _ground(prob: Problem, actions: list[dict], texts: list[str]) -> list[dict]:
    """The model's proposal is checked against what the user actually typed. A person, class, room, subject or day that
    does not appear in the messages gets a warning and is left unticked on the confirm screen: the model may have misread
    or invented it. Nothing is applied before the user confirms either way."""
    blob = " ".join(texts)
    said = rules_th.parse_days(blob) or []
    all_days = "ทุกวัน" in said
    said_idx = {DAY_NAMES.index(d) for d in said if d in DAY_NAMES}
    free_idx = {DAY_NAMES.index(d) for d in rules_th._free_days(blob) if d in DAY_NAMES}
    complement = bool(re.search(rules_th._FREE_ONLY + r"|ยกเว้น|เว้นวัน", blob))   # "free only on Monday" closes the other days
    for a in actions:
        warn = []
        for kind, ident, name in _entities_of(prob, a):
            if not _mentioned(blob, ident, name):
                warn.append(f"{kind} {name} ไม่อยู่ในข้อความที่พิมพ์")
        cs = _courses_of(prob, a)
        if cs and not any(_mentioned(blob, code, subj) for code, subj in cs):
            warn.append(f"วิชา {cs[0][1]} ไม่อยู่ในข้อความที่พิมพ์")
        days = set()
        if a.get("slots"):
            days = {d for d, _p in parse_slots(a["slots"], prob.config)[0]}
        if a.get("day") in DAY_NAMES:
            days.add(DAY_NAMES.index(a["day"]))
        if days and len(days) < prob.config.days and not all_days:
            if free_idx & days:
                warn.append("วัน" + ", ".join(DAY_NAMES[d] for d in sorted(free_idx & days)) + " ผู้ใช้บอกว่าว่าง แต่โมเดลปิดไว้")
            elif not complement:
                extra = sorted(d for d in days if d not in said_idx)
                if extra:
                    warn.append("วัน" + ", ".join(DAY_NAMES[d] for d in extra) + " ไม่อยู่ในข้อความที่พิมพ์")
        if warn:
            a["warn"] = "ตรวจก่อนยืนยัน: " + "; ".join(warn) + " (ผมอาจตีความผิด)"
    _second_opinion(prob, actions, texts)
    return actions


def _uncovered_lines(prob: Problem, actions: list[dict], text: str) -> list[str]:
    """In a message of several lines: lines that name a person/room/class/subject no proposed action points at (e.g. a
    misspelt teacher). A single line, or a line without such a name, is never reported here."""
    lines = [x.strip() for x in re.split(r"[\n;]+", text) if x.strip()]
    if len(lines) < 2:
        return []
    ents = [e for a in actions for e in _entities_of(prob, a)] + [("วิชา", c, n) for a in actions for c, n in _courses_of(prob, a)]
    out = []
    for line in lines:
        if not re.search(r"(?:ครู|อาจารย์|อ\.|ห้อง|กลุ่ม|วิชา)\s*[ก-๙A-Za-z0-9]", line) or not re.search(rules_th._WORTH, line):
            continue
        if not any(_mentioned(line, i, n) for _k, i, n in ents):
            out.append(line)
    return out


def _skipped_note(lines: list[str]) -> str:
    return (" แต่ยังตีความประโยคนี้ไม่ได้ จึงข้ามไว้: " + " / ".join(f"“{x[:60]}”" for x in lines[:3]) + " ช่วยพิมพ์ใหม่ให้ชัด (เช่น ตรวจชื่อครูสะกดถูกไหม)") if lines else ""


def _validate_all(prob: Problem, raw) -> tuple[list[dict], list[dict]]:
    """Validate the proposed actions one after the other. A FACT earlier in the same message (e.g. 'X is the head') is applied
    to a scratch copy so that a later action can rely on it ('the head teaches 18-24 hours'); nothing real changes here."""
    import copy
    items = [a for a in raw if isinstance(a, dict)] if isinstance(raw, list) else []
    sim = copy.deepcopy(prob) if any(a.get("action") in conditions.FACT_KINDS for a in items) else None
    actions, rejected = [], []
    for a in items:
        clean, err = validate_action(sim or prob, a)
        if clean and clean["action"] not in CHAT_ACTIONS:
            clean, err = None, "เงื่อนไขชนิดนี้ไม่เปิดให้ตั้งผ่านแชท"
        if clean and sim is not None and clean["action"] in conditions.FACT_KINDS:
            conditions.apply_conditions(sim, [clean], [])
        (actions if clean else rejected).append(clean or {"error": err, "raw": a})
    return actions, rejected


def _rule_chat(prob: Problem, hist: list[dict], facts: Optional[list[str]] = None, note: str = "") -> dict:
    """The same chat turn without a language model: Thai patterns (rules_th), a follow-up question when the day is missing,
    and the stored result summary for 'why' questions."""
    mode = f"rule ({note})" if note else "rule"
    pre = f"{note} จึงใช้ตัวแปลงแบบกฎแทน " if note else ""
    last_ai = max([i for i, m in enumerate(hist) if m["role"] == "assistant" and m.get("kind") != "ask"], default=-1)
    texts = [m["content"] for m in hist[last_ai + 1:] if m["role"] == "user"] or [hist[-1]["content"]]
    last = texts[-1]
    if facts and re.search(r"ทำไม|สาเหตุ|ไม่ครบ|วางไม่ได้|ผลเป็น|สรุป", last) and not re.search(r"ปิด|ไม่ว่าง|ลา|ล็อก|ยกเลิก", last):
        return {"mode": mode, "type": "answer", "text": pre + "\n".join(facts), "actions": [], "rejected": []}
    need, rejected = None, []
    for cand in dict.fromkeys([last] + ([" ".join(texts)] if len(texts) > 1 else [])):
        raw, q, skipped = rules_th.parse_ex(prob, cand)
        need = need or q
        if raw:
            actions, rej = _validate_all(prob, raw)
            if actions:
                return {"mode": mode, "type": "propose", "text": pre + "แปลงเป็นเงื่อนไขได้ดังนี้ ตรวจรายการก่อนกดยืนยัน" + _skipped_note(skipped), "actions": actions, "rejected": rej}
            rejected += rej
    if need and (not rejected or getattr(need, "choices", None)):   # a group question beats the plain "name the group" refusal
        out = {"mode": mode, "type": "ask", "text": pre + need, "actions": [], "rejected": []}
        if getattr(need, "choices", None):
            out["choices"] = list(need.choices)     # the answers the page can offer as buttons (which group is meant)
        return out
    return {"mode": mode, "type": "answer", "rejected": rejected, "actions": [],
            "text": pre + "ไม่แน่ใจว่าหมายถึงอะไร ลองพิมพ์ให้ชัดขึ้น เช่น ครูสมศรี ไม่ว่างวันศุกร์ช่วงบ่าย / ปิดวันศุกร์ทุกกลุ่ม / ห้อง LAB1 ปิดวันพุธ / วิชาการพัฒนาเว็บ เหลือ 2 คาบ"}


def chat(prob: Problem, messages, facts: Optional[list[str]] = None) -> dict:
    """One assistant turn. Returns {"mode","type":"ask|propose|answer","text","actions","rejected"}."""
    hist = _clean_history(messages)
    if not hist or hist[-1]["role"] != "user":
        return {"mode": "rule", "type": "answer", "text": "พิมพ์คำสั่งหรือคำถามได้เลย", "actions": [], "rejected": []}
    last = hist[-1]["content"]

    if not llm_available():  # no key: Thai rules, with a short follow-up question when something is missing
        return _rule_chat(prob, hist, facts)

    system = CHAT_SYSTEM + "\n\n" + _chat_context(prob, facts, hist)
    if _trailing_asks(hist) >= MAX_ASKS:
        system += "\n\nYou have already asked several questions. Do NOT ask again: either propose with your assumptions stated in text, or answer that you cannot."
    msgs = [{"role": m["role"], "content": m["content"]} for m in hist]
    mask = Mask(prob)   # names stay here: the outside model sees codes
    system, msgs = mask.chat(system, msgs)
    try:
        reply = mask.show(call_llm_chat(system, msgs, 700))
        obj = _parse_json_object(reply)
        if obj is None:  # plain text instead of JSON: show it, do not act on it
            return {"mode": "llm", "type": "answer", "text": reply[:1500], "actions": [], "rejected": []}
        typ = obj.get("type") if obj.get("type") in ("ask", "propose", "answer") else "answer"
        actions, rejected = ([], [])
        if typ == "propose":
            actions, rejected = _validate_all(prob, obj.get("actions"))
            first_rejected = list(rejected)
            if rejected:  # one self-correction round: tell the model what the checker rejected
                fix = "The checker rejected: " + "; ".join(x["error"] for x in rejected) + \
                      ". Reply again with the JSON object: fix it, or ask the user if you need more information."
                reply2 = mask.show(call_llm_chat(system, msgs + [{"role": "assistant", "content": mask.hide(reply)}, {"role": "user", "content": mask.hide(fix)}], 700))
                obj2 = _parse_json_object(reply2)
                if obj2 is not None:
                    obj = obj2
                    typ = obj.get("type") if obj.get("type") in ("ask", "propose", "answer") else "answer"
                    actions, rejected = _validate_all(prob, obj.get("actions")) if typ == "propose" else ([], first_rejected)
            if typ == "propose" and not actions:
                typ = "ask" if not rejected else "answer"
        text = str(obj.get("text") or "").strip()[:1500]
        if typ == "propose" and not text:
            text = "ผมเสนอเงื่อนไขดังนี้"
        if typ == "propose" and actions:
            user_texts = [m["content"] for m in hist if m["role"] == "user"][-6:]
            actions = _semantic_guard(prob, actions, rejected, " ".join(user_texts))
            if not actions:
                typ = "answer"
                text = "ผมยังตั้งเงื่อนไขนี้ให้ไม่ได้ (ดูเหตุผลด้านล่าง) " + text[:200]
            _ground(prob, actions, user_texts)
            try:
                _feasibility_warn(prob, actions)
            except Exception:
                pass
            text += _skipped_note(_uncovered_lines(prob, actions, hist[-1]["content"]))
        if not text:
            text = "ไม่แน่ใจว่าหมายถึงอะไร ช่วยบอกให้ชัดขึ้นอีกนิดได้ไหม" if typ != "answer" else "ไม่มีข้อมูลพอจะตอบ"
        return {"mode": "llm", "type": typ, "text": text, "actions": actions, "rejected": rejected}
    except Exception as e:  # network/model failure must not break the feature
        code = getattr(getattr(e, "response", None), "status_code", None)
        why = {429: "โควตา/ความถี่ของ API เต็ม", 401: "API key ไม่ถูกต้อง", 403: "API key ไม่มีสิทธิ์หรือเครือข่ายถูกบล็อก"}.get(code, type(e).__name__)
        return _rule_chat(prob, hist, facts, note=f"LLM ใช้ไม่ได้ ({why})")
