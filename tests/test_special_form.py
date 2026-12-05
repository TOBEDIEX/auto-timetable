"""The form for the lottery rules of the round: lists to pick from, one rule checked at a time, nothing saved until applied."""
import os
import tempfile

os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())

from fastapi.testclient import TestClient

from app.main import app
from tests.test_room_kinds import _files


def _client():
    c = TestClient(app)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    assert c.post("/api/auto/import", files=[("files", (n, d)) for n, d in _files()], data={"start": "false"}).status_code == 200
    return c


def test_options_list_everything_the_form_needs_and_checking_saves_nothing():
    c = _client()
    o = c.get("/api/special/options").json()
    assert o["teachers"] and o["rooms"] and o["groups"] and o["subjects"] and len(o["days"]) == 5 and o["periods"][0]["n"] == 1
    before = len(c.get("/api/conditions").json())
    ok = c.post("/api/special/check", json={"action": {"action": "teacher_unavailable", "teacher": o["teachers"][0]["id"], "days": ["ศุกร์"], "from": 6, "to": len(o["periods"])}})
    assert ok.status_code == 200 and "ศุกร์" in ok.json()["text"]
    assert len(c.get("/api/conditions").json()) == before


def test_a_rule_that_cannot_be_applied_is_explained_not_accepted():
    c = _client()
    r = c.post("/api/special/check", json={"action": {"action": "teacher_unavailable", "teacher": "NOBODY", "days": ["ศุกร์"]}})
    assert r.status_code == 400 and r.json()["detail"]
    r = c.post("/api/special/check", json={"action": {"action": "room_unavailable", "room": c.get("/api/special/options").json()["rooms"][0]["id"], "days": ["วันที่ไม่มี"]}})
    assert r.status_code == 400
    assert c.post("/api/special/check", json={"action": {"action": "group_practice_limit", "days": ["จันทร์"], "limit": 1, "practice_kind": "9-9"}}).status_code == 400


def test_the_rules_apply_as_ordinary_removable_conditions():
    c = _client()
    o = c.get("/api/special/options").json()
    acts = [{"action": "teacher_unavailable", "teacher": o["teachers"][0]["id"], "days": ["ศุกร์"], "from": 6, "to": len(o["periods"])},
            {"action": "room_unavailable", "room": o["rooms"][0]["id"], "days": ["ทุกวัน"]}]
    r = c.post("/api/assistant/apply", json={"actions": acts}).json()
    assert len(r["applied"]) == 2 and not r["skipped"]
    for cond in [x for x in r["conditions"] if x["action"] in ("teacher_unavailable", "room_unavailable")]:
        assert c.delete(f"/api/conditions/{cond['id']}").status_code == 200
