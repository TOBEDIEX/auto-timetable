"""Thai rule parser, the no-LLM chat, 429 retry, and the local-repair re-solve."""
import os
import sys
import tempfile

os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import httpx
import pytest

from app import assistant, conditions, rules_th, sample
from app.agent import run_agent
from app.loader import auto_load


@pytest.fixture(scope="module")
def prob():
    return auto_load(sample.sample_files("small"))[0]


def _kinds(prob, text):
    acts, need = rules_th.parse(prob, text)
    return [a["action"] for a in acts], need


CASES = [
    ("ครูสมศรีไม่ว่างวันศุกร์ช่วงบ่าย", ["teacher_unavailable"], "ศุกร์ คาบ 6-12"),
    ("ครูสมศรีไม่ว่างตอน 9 โมง วันจันทร์และวันพุธ", ["teacher_unavailable"], "จันทร์ คาบ 2 (09:00); พุธ คาบ 2"),
    ("ครูนภาไม่ว่างจันทร์-ศุกร์ คาบ 1-2", ["teacher_unavailable"], "ศุกร์ คาบ 1-2"),
    ("ครูวิชัยสอนไม่เกิน 4 คาบต่อวัน", ["teacher_max_per_day"], "4 คาบ/วัน"),
    ("ครูมานะสอนไม่เกิน 12 คาบต่อสัปดาห์", ["teacher_max_per_week"], "12 คาบ/สัปดาห์"),
    ("ห้อง LAB1 ปิดวันพุธ", ["room_unavailable"], "LAB1 ปิดใช้ พุธ"),
    ("ห้อง 201 ใช้ไม่ได้วันจันทร์ช่วงเช้า", ["room_unavailable"], "ห้อง 201 ปิดใช้ จันทร์ คาบ 1-4"),
    ("ปิดวันศุกร์ทุกกลุ่ม", ["block_time"], "ศุกร์ คาบ 1-12"),
    ("ห้ามจัดเรียนหลัง 17:00 ทุกกลุ่ม", ["block_time"], "คาบ 10-12 (17:00)"),
    ("เลิกไม่เกิน 17:00", ["block_time"], "คาบ 10-12"),
    ("กลุ่ม ปวส.1/1 ไม่ว่างบ่ายวันพฤหัส", ["group_unavailable"], "พฤหัสบดี คาบ 6-12"),
    ("วิชาการบริหารธุรกิจเบื้องต้น เหลือ 1 คาบ", ["subject_periods"], "ปรับเป็น 1 คาบ"),
    ("ยกเลิกวิชาการพัฒนาเว็บ", ["subject_periods"], "ยกเลิกวิชา การพัฒนาเว็บ"),
    ("วิชาภาษาไทยเพื่อการสื่อสาร ไม่จัดวันจันทร์ช่วงเช้า", ["subject_forbid"], "จันทร์ คาบ 1-4"),
    ("เปลี่ยนครูสมศรีเป็นครูวิชัย", ["teacher_replace"], "เปลี่ยนครู ครูสมศรี เป็น ครูวิชัย"),
    ("ครูวิชัยสอนแทนครูสมศรี", ["teacher_replace"], "เปลี่ยนครู ครูสมศรี เป็น ครูวิชัย"),
    ("ครูสมศรีลา ให้ครูวิชัยสอนแทน", ["teacher_unavailable", "teacher_replace"], "เปลี่ยนครู ครูสมศรี เป็น ครูวิชัย"),
]


@pytest.mark.parametrize("text,kinds,shown", CASES)
def test_sentences_become_the_right_actions(prob, text, kinds, shown):
    acts, need = rules_th.parse(prob, text)
    assert [a["action"] for a in acts] == kinds and need is None, (acts, need)
    texts = []
    for a in acts:
        c, err = conditions.validate(prob, a)
        assert c, err
        texts.append(c["text"])
    assert any(shown in t for t in texts), texts


def test_pin_with_day_and_period(prob):
    t = prob.teachers
    c = next(c for c in prob.courses.values() if c.subject == "การพัฒนาเว็บ")
    g = prob.groups[c.group_id]
    acts, need = rules_th.parse(prob, f"ล็อกวิชาการพัฒนาเว็บของ {g.name} ให้เรียนวันอังคารคาบ 3")
    assert acts and acts[0]["action"] == "subject_pin" and acts[0]["day"] == "อังคาร" and acts[0]["period"] == 3 and need is None


def test_missing_day_is_asked_not_guessed(prob):
    acts, need = rules_th.parse(prob, "ครูสมศรีไม่ว่างตอน 9 โมง")
    assert acts == [] and "วัน" in need
    acts, need = rules_th.parse(prob, "ครูสมศรีลา")  # leave with no day = the whole week, shown on the confirm screen
    assert acts[0]["days"] == ["ทุกวัน"]


@pytest.fixture
def no_llm(monkeypatch):
    for k in ("TT_LLM_BASE_URL", "TT_LLM_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(k, raising=False)


def test_chat_without_llm_asks_then_proposes(prob, no_llm):
    h = [{"role": "user", "content": "ครูสมศรีไม่ว่างตอน 9 โมง"}]
    r1 = assistant.chat(prob, h)
    assert r1["type"] == "ask" and r1["mode"] == "rule"
    h += [{"role": "assistant", "content": r1["text"], "kind": "ask"}, {"role": "user", "content": "วันจันทร์"}]
    r2 = assistant.chat(prob, h)
    assert r2["type"] == "propose" and "จันทร์ คาบ 2 (09:00)" in r2["actions"][0]["text"]


def test_chat_without_llm_answers_why_from_the_facts_and_explains_when_lost(prob, no_llm):
    facts = ["วางได้ 40/42 คาบ", "มี 1 บล็อกที่วางไม่ได้"]
    r = assistant.chat(prob, [{"role": "user", "content": "ทำไมจัดตารางไม่ครบ"}], facts)
    assert r["type"] == "answer" and "40/42" in r["text"]
    r = assistant.chat(prob, [{"role": "user", "content": "สวัสดีครับ"}])
    assert r["type"] == "answer" and r["actions"] == [] and "เช่น" in r["text"]


def test_llm_failure_falls_back_to_the_rules(prob, monkeypatch):
    monkeypatch.setenv("TT_LLM_BASE_URL", "https://llm.invalid/v1")
    monkeypatch.setenv("TT_LLM_API_KEY", "k")

    def post(url, **kw):
        return httpx.Response(401, request=httpx.Request("POST", url), json={"error": "bad key"})
    monkeypatch.setattr(httpx, "post", post)
    r = assistant.chat(prob, [{"role": "user", "content": "ปิดวันศุกร์ทุกกลุ่ม"}])
    assert r["mode"].startswith("rule") and r["type"] == "propose" and "API key ไม่ถูกต้อง" in r["text"]


def test_rate_limit_waits_once_then_succeeds(monkeypatch):
    monkeypatch.setenv("TT_LLM_BASE_URL", "https://llm.invalid/v1")
    monkeypatch.setenv("TT_LLM_API_KEY", "k")
    calls, slept = [], []

    def post(url, **kw):
        calls.append(1)
        req = httpx.Request("POST", url)
        if len(calls) == 1:
            return httpx.Response(429, request=req, headers={"retry-after": "2"}, json={"error": "slow down"})
        return httpx.Response(200, request=req, json={"choices": [{"message": {"content": "ok"}}]})
    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr(assistant.time, "sleep", lambda s: slept.append(s))
    assert assistant.call_llm("s", "u", 50) == "ok" and len(calls) == 2 and slept == [2.5]
    # a wait longer than we are willing to sit through is reported, not waited out
    calls.clear(), slept.clear()

    def post_long(url, **kw):
        calls.append(1)
        return httpx.Response(429, request=httpx.Request("POST", url), headers={"retry-after": "120"}, json={})
    monkeypatch.setattr(httpx, "post", post_long)
    with pytest.raises(httpx.HTTPStatusError):
        assistant.call_llm("s", "u", 50)
    assert len(calls) == 1 and slept == []


def test_local_repair_moves_almost_nothing():
    key = lambda p: (p.course_id, p.index, p.day, p.start, p.room_id)
    prob = auto_load(sample.sample_files("small"))[0]
    base = run_agent(prob, "cpsat", 42, 6)
    ts = sorted(prob.teachers.values(), key=lambda t: -sum(c.periods for c in prob.courses.values() if c.teacher_id == t.id))
    ex: list = []
    conditions.apply_conditions(prob, [{"action": "teacher_unavailable", "teacher": ts[0].id, "days": ["พฤหัสบดี", "ศุกร์"], "from": 3, "to": 4},
                                       {"action": "block_time", "days": ["พุธ"], "from": 1, "to": 1}], ex)
    old = {key(p) for p in base.placements}
    r = run_agent(prob, "cpsat", 7, 6, keep=base.placements)
    moved = sum(1 for p in r.placements if key(p) not in old)
    assert r.verification["conflicts"] == 0 and next(c for c in r.verification["checks"] if c["key"] == "unavailable")["ok"]
    assert moved <= 0.15 * len(r.placements), moved
