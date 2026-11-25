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
