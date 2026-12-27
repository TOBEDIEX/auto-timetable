"""PDPA: consent on sign-up, a student sees only their own record, names do not go to the outside model."""
import os
import sys
import tempfile
import time
from urllib.parse import quote

os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from fastapi.testclient import TestClient

from app import assistant, sections_sample
from app.main import app


def _login(user, pw):
    c = TestClient(app, raise_server_exceptions=False)
    assert c.post("/api/login", json={"username": user, "password": pw}).status_code == 200
    return c


_H: dict = {}


def _college():
    a = _login("admin", "admin1234")
    if not _H:
        name = f"sections_small.xlsx"
        r = a.post("/api/auto/import", files=[("files", (name, sections_sample.workbook("small"), "application/octet-stream"))],
                   data={"start": "true", "quality": "fast"}, headers={"X-College-New": quote("วิทยาลัยความเป็นส่วนตัว")})
        assert r.status_code == 200, r.text
        _H["X-College"] = r.headers["x-college"]
        for _ in range(300):
            if a.get("/api/status", headers=_H).json().get("has_schedule"):
                break
            time.sleep(0.5)
    return a, dict(_H)


def _student_account(a, h, sid):
    name = f"stu{sid}"
    r = a.post("/api/admin/users", json={"username": name, "password": "longenough1", "role": "student", "display_name": "นักศึกษาทดสอบ",
                                         "ref_id": sid, "scope": "some", "colleges": [int(h["X-College"])]})
    if r.status_code == 200:
        c = _login(name, "longenough1")
        assert c.post("/api/me/password", json={"current": "longenough1", "new": "longenough2"}).status_code == 200
        return c
    return _login(name, "longenough2")


def test_a_student_sees_only_their_own_record():
    a, h = _college()
    everyone = a.get("/api/problem", headers=h).json()["data"]["students"]
    mine, other = everyone[0]["id"], everyone[1]["id"]
    s = _student_account(a, h, mine)
    assert s.get(f"/api/student/{mine}", headers=h).status_code == 200
    assert s.get(f"/api/student/{other}", headers=h).status_code == 403
    assert [x["id"] for x in s.get("/api/people", headers=h).json()["items"]] == [mine]
    d = s.get("/api/problem", headers=h).json()["data"]
    assert [x["id"] for x in d["students"]] == [mine] and d["clashes"] == []
    assert all(set(t) <= {"id", "name", "dept", "role"} for t in d["teachers"])
    assert s.post("/api/identity", json={"id": other}, headers=h).status_code == 404


def test_a_student_login_without_a_student_id_gets_classes_not_names():
    a, h = _college()
    s = _login("student", "student1234")
    ppl = s.get("/api/people", headers=h).json()
    assert ppl["kind"] == "group"
    sid = a.get("/api/problem", headers=h).json()["data"]["students"][0]["id"]
    assert s.get(f"/api/student/{sid}", headers=h).status_code == 403
    assert s.get("/api/problem", headers=h).json()["data"]["students"] == []


def test_own_data_and_delete_request():
    a, h = _college()
    sid = a.get("/api/problem", headers=h).json()["data"]["students"][2]["id"]
    s = _student_account(a, h, sid)
    r = s.get("/api/me/data", headers=h)
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    body = r.json()
    assert body["student"]["id"] == sid and "pw_hash" not in r.text
    assert s.post("/api/me/delete-request").status_code == 200
    row = next(u for u in a.get("/api/admin/users").json()["users"] if u["username"] == f"stu{sid}")
    assert row["delete_requested"]
    assert _login("student", "student1234").post("/api/me/delete-request").status_code == 409


def test_sign_up_needs_consent():
    a = _login("admin", "admin1234")
    assert a.put("/api/admin/settings", json={"settings": {"signup_open": True}}).status_code == 200
    body = {"username": "noconsent", "display_name": "สมศรี ใจดี", "ref_id": "1", "role": "student",
            "affiliation": "วิทยาลัยความเป็นส่วนตัว", "password": "longenough1"}
    r = TestClient(app).post("/api/signup", json=body)
    assert r.status_code == 422 and "ยินยอม" in r.json()["detail"]
    assert TestClient(app).get("/api/privacy").json()["sections"]


def test_teacher_names_do_not_leave_the_server(monkeypatch):
    a, h = _college()
    teacher = a.get("/api/problem", headers=h).json()["data"]["teachers"][0]["name"]
    sent = []

    def fake(system, messages, max_tokens=900):
        sent.append(system + " ".join(m["content"] for m in messages))
        code = messages[-1]["content"].split()[0]
        return '{"type": "answer", "text": "รับทราบ ' + code + '"}'

    monkeypatch.setattr(assistant, "llm_available", lambda: True)
    monkeypatch.setattr(assistant, "call_llm_chat", fake)
    r = a.post("/api/assistant/chat", json={"messages": [{"role": "user", "content": f"{teacher} สอนกี่คาบ"}]}, headers=h)
    assert r.status_code == 200, r.text
    assert sent and teacher not in sent[0] and "ครูP" in sent[0]
    assert teacher in r.json()["text"] or teacher.split()[0] in r.json()["text"]


def test_the_notice_and_my_data_work_without_a_college_chosen():
    a, h = _college()
    a2 = _login("admin", "admin1234")
    assert a2.post("/api/colleges/{}/open".format(h["X-College"])).status_code == 200
    a2.post("/api/auto/import", files=[("files", ("s.xlsx", sections_sample.workbook("small"), "application/octet-stream"))],
            data={"start": "false"}, headers={"X-College-New": quote("วิทยาลัยที่สอง")})
    fresh = _login("admin", "admin1234")
    assert fresh.get("/api/privacy").status_code == 200
    assert TestClient(app).get("/api/privacy").status_code == 200
    assert fresh.get("/api/me/data").status_code == 200
