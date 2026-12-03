"""OpenAI-compatible LLM path (e.g. gpt-oss-120b) with the HTTP call mocked."""
import json

import httpx
import pytest

from app import assistant, sample
from app.loader import auto_load


def _prob():
    return auto_load(sample.sample_files("small"))[0]


@pytest.fixture
def env(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("TT_LLM_BASE_URL", "https://llm.example.invalid/openai/v1/")
    monkeypatch.setenv("TT_LLM_API_KEY", "k")
    monkeypatch.setattr(assistant, "llm_available", lambda: assistant.llm_configured())   # the admin switch is OFF by default; these tests are about the LLM path


def _mock(monkeypatch, content, seen):
    def post(url, **kw):
        seen.update(url=url, json=kw["json"], headers=kw["headers"])
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]}, request=httpx.Request("POST", url))
    monkeypatch.setattr(httpx, "post", post)


def test_provider_and_request_shape(env, monkeypatch):
    seen = {}
    _mock(monkeypatch, "<think>x</think>[]", seen)
    assert assistant.llm_available() and assistant.llm_info()["model"] == "openai/gpt-oss-120b"
    assert assistant.call_llm("s", "u", 100) == "[]"
    assert seen["url"] == "https://llm.example.invalid/openai/v1/chat/completions"
    assert seen["headers"]["Authorization"] == "Bearer k"
    assert seen["json"]["reasoning_effort"] == "low" and seen["json"]["max_tokens"] > 100


def test_actions_are_still_validated(env, monkeypatch):
    prob = _prob()
    t = next(iter(prob.teachers.values()))
    bad = json.dumps([{"action": "teacher_max_per_day", "teacher": t.id, "value": 3},
                      {"action": "drop_database"}, {"action": "teacher_max_per_day", "teacher": "ghost", "value": 2}])
    _mock(monkeypatch, bad, {})
    out = assistant.propose(prob, "x")
    assert out["mode"] == "llm" and len(out["actions"]) == 1 and len(out["rejected"]) == 2


def test_failure_falls_back_to_rules(env, monkeypatch):
    def boom(*a, **k):
        raise httpx.ConnectError("down")
    monkeypatch.setattr(httpx, "post", boom)
    prob = _prob()
    assert assistant.propose(prob, "เพิ่มน้ำหนักคาบว่างครู 10")["mode"].startswith("rule")


def test_prompt_has_period_times_and_empty_llm_reply_explains(env, monkeypatch):
    seen = {}
    prob = _prob()
    _mock(monkeypatch, "[]", seen)
    out = assistant.propose(prob, "อาจารย์สมชายไม่ว่างวันศุกร์ช่วงบ่าย")
    user = seen["json"]["messages"][1]["content"]
    assert "6=13:00" in user and "5=12:00(พักกลางวัน)" in user
    assert out["mode"] == "llm" and "LLM ไม่พบคำสั่ง" in out["rejected"][0]["error"]


# ---------------- chat with memory + clarifying questions ----------------
def _scripted(monkeypatch, replies, log):
    it = iter(replies)

    def post(url, **kw):
        log.append(kw["json"])
        c = next(it)
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(c, ensure_ascii=False)}}]},
                              request=httpx.Request("POST", url))
    monkeypatch.setattr(httpx, "post", post)


def test_chat_asks_then_proposes_with_memory(env, monkeypatch):
    prob = _prob()
    t = next(iter(prob.teachers.values()))
    log = []
    _scripted(monkeypatch, [
        {"type": "ask", "text": "วันไหนครับ"},
        {"type": "propose", "text": "ทุกวันจันทร์ คาบ 2", "actions": [{"action": "teacher_unavailable", "teacher": t.id, "slots": "จ.2"}]},
    ], log)
    h = [{"role": "user", "content": f"{t.name} ไม่ว่างตอน 9 โมง"}]
    r1 = assistant.chat(prob, h)
    assert r1["type"] == "ask" and r1["actions"] == []
    h += [{"role": "assistant", "content": r1["text"], "kind": "ask"}, {"role": "user", "content": "วันจันทร์"}]
    r2 = assistant.chat(prob, h)
    assert r2["type"] == "propose" and r2["actions"][0]["slots"] == "จ.2"
    sent = log[1]["messages"]  # memory: second call carries the whole conversation
    assert [m["role"] for m in sent] == ["system", "user", "assistant", "user"]
    assert "6=13:00" in sent[0]["content"]


def test_chat_stops_asking_after_three_and_never_applies_unvalidated(env, monkeypatch):
    prob = _prob()
    log = []
    _scripted(monkeypatch, [{"type": "answer", "text": "ทำไม่ได้"}], log)
    h = [{"role": "user", "content": "a"}]
    for _ in range(3):
        h += [{"role": "assistant", "content": "q", "kind": "ask"}, {"role": "user", "content": "b"}]
    assistant.chat(prob, h)
    assert "Do NOT ask again" in log[0]["messages"][0]["content"]


def test_chat_self_corrects_once_when_checker_rejects(env, monkeypatch):
    prob = _prob()
    t = next(iter(prob.teachers.values()))
    log = []
    _scripted(monkeypatch, [
        {"type": "propose", "text": "x", "actions": [{"action": "teacher_max_per_day", "teacher": "ghost", "value": 3}]},
        {"type": "ask", "text": "ครูคนไหนครับ"},
    ], log)
    r = assistant.chat(prob, [{"role": "user", "content": "ผีสอนไม่เกิน 3"}])
    assert len(log) == 2 and "rejected" in log[1]["messages"][-1]["content"]
    assert r["type"] == "ask" and r["actions"] == []


def test_chat_endpoint_requires_admin_and_data(monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app)
    assert c.post("/api/assistant/chat", json={"messages": []}).status_code in (401, 403)


def test_structured_days_are_converted_and_shown_readably():
    prob = _prob()
    t = next(iter(prob.teachers.values()))
    ok, err = assistant.validate_action(prob, {"action": "teacher_unavailable", "teacher": t.id, "days": ["จันทร์", "วันพุธ"], "from": 2, "to": 2})
    assert not err and "จันทร์ คาบ 2 (09:00)" in ok["text"] and "พุธ คาบ 2" in ok["text"] and ok["slots"] == "จ.2-2;พ.2-2"
    whole, _ = assistant.validate_action(prob, {"action": "teacher_unavailable", "teacher": t.id, "days": ["ศุกร์"]})
    assert "ศุกร์ คาบ 1-" in whole["text"]
    bad, e = assistant.validate_action(prob, {"action": "teacher_unavailable", "teacher": t.id, "days": ["วันพรุ่งนี้"], "from": 1, "to": 2})
    assert bad is None and "ไม่รู้จักวัน" in e


def test_big_teacher_lists_are_trimmed_to_named_teachers():
    from app.model import Teacher
    prob = _prob()
    for i in range(100):
        prob.teachers[f"X{i}"] = Teacher(f"X{i}", f"ครูทดสอบ{i:03d}", 6, set(), 0)
    ctx = assistant._chat_context(prob, None, [{"role": "user", "content": "ครูทดสอบ042 ไม่ว่างวันศุกร์"}])
    assert "X42=ครูทดสอบ042" in ctx and "X7=" not in ctx and len(ctx) < 1500
    ctx2 = assistant._chat_context(prob, None, [{"role": "user", "content": "ครูไม่มีจริง"}])
    assert "ask for the exact name" in ctx2


def test_index_versions_static_assets():
    from fastapi.testclient import TestClient
    from app.main import app
    r = TestClient(app).get("/")
    assert r.status_code == 200 and "/static/app.js?v=" in r.text and "/static/app.css?v=" in r.text
    assert r.headers["cache-control"] == "no-cache"
