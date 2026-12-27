"""Sign-up: a teacher or student asks for an account, the administrator approves every one of them; a forgotten password is reset by the administrator."""
import os
import sqlite3
import sys
import tempfile
import uuid
from urllib.parse import quote

os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import pytest
from fastapi.testclient import TestClient

from app import admin as adm, official, store, users
from app.main import app


@pytest.fixture(autouse=True)
def clean():
    store.settings_forget(list(adm.SPEC))
    adm.invalidate()
    adm.reset_login_failures()
    users.invalidate()
    users.reset_signup_limits()
    yield
    store.settings_forget(list(adm.SPEC))
    adm.invalidate()
    adm.reset_login_failures()
    users.reset_signup_limits()


def _client():
    return TestClient(app, raise_server_exceptions=False)


def _login(user="admin", pw="admin1234"):
    c = _client()
    return c, c.post("/api/login", json={"username": user, "password": pw})


def _admin():
    c, r = _login()
    assert r.status_code == 200, r.text
    return c


def _open(a, **extra):
    r = a.put("/api/admin/settings", json={"settings": {"signup_open": True, **extra}})
    assert r.status_code == 200, r.text
    adm.invalidate()


def _name(prefix="s"):
    return f"{prefix}{uuid.uuid4().hex[:8]}"


_NAMES: dict = {}   # college id -> its name: a sign-up names the college the person belongs to, as text


def _college(a, name):
    files = [("files", (n, d, "text/csv")) for n, d in official.sample_files()]
    r = a.post("/api/auto/import", files=files, data={"start": "false"}, headers={"X-College-New": quote(name)})
    assert r.status_code == 200, r.text
    cid = int(r.headers["x-college"])
    _NAMES[cid] = name
    return cid


def _form(cid, **kw):
    return {"username": _name(), "display_name": "สมศรี ใจดี", "ref_id": "6401234", "role": "student", "affiliation": _NAMES.get(cid, "วิทยาลัยเทคนิคร้อยเอ็ด"), "password": "longenough1", "consent": True, **kw}


def _pending(a, **kw):
    cid = kw.pop("college", None) or _college(a, _name("วิทยาลัย-"))
    body = _form(cid, **kw)
    r = _client().post("/api/signup", json=body)
    assert r.status_code == 200, r.text
    row = next(u for u in a.get("/api/admin/users").json()["users"] if u["username"] == body["username"])
    return body, row, cid


# ---------------------------------------------------------------- open / closed
def test_sign_up_is_closed_until_the_administrator_opens_it():
    a = _admin()
    cid = _college(a, _name("วิทยาลัย-"))
    c = _client()
    assert c.get("/api/signup/info").json() == {"open": False}
    r = c.post("/api/signup", json=_form(cid))
    assert r.status_code == 403 and "ไม่เปิดรับสมัคร" in r.json()["detail"]
    _open(a)
    info = c.get("/api/signup/info").json()
    assert info == {"open": True}                                       # nothing about the colleges in the system is told to a stranger


# ---------------------------------------------------------------- asking
def test_the_college_is_a_name_and_a_name_that_is_not_in_the_system_waits_for_the_administrator():
    a = _admin()
    _open(a)
    cid = _college(a, _name("วิทยาลัย-"))
    # a name from the national list, with spaces and letter case differing from the college in the system: linked
    body, row, _ = _pending(a, college=cid, affiliation=" " + _NAMES[cid].upper().replace("-", " - ") + " ")
    assert row["affiliation"] == " ".join((" " + _NAMES[cid].upper().replace("-", " - ") + " ").split())
    # a college that is not in the system: nothing is opened for the person until the administrator chooses
    body2, row2, _ = _pending(a, affiliation="วิทยาลัยเทคนิคร้อยเอ็ด")
    assert row2["affiliation"] == "วิทยาลัยเทคนิคร้อยเอ็ด" and row2["scope"] == "some" and row2["colleges"] == []
    r = a.post(f"/api/admin/users/{row2['id']}/approve", json={"scope": "some", "colleges": [cid]})
    assert r.status_code == 200 and r.json()["user"]["colleges"] == [cid] and r.json()["user"]["affiliation"] == "วิทยาลัยเทคนิคร้อยเอ็ด"
    c, r = _login(body2["username"], body2["password"])
    assert r.status_code == 200
    assert [x["id"] for x in c.get("/api/colleges").json()["colleges"]] == [cid]


def test_the_national_list_of_colleges_is_served_and_searchable_by_name_and_province():
    import json
    d = json.loads((__import__("pathlib").Path(__file__).resolve().parent.parent / "app" / "static" / "colleges_th.json").read_text(encoding="utf-8"))
    items = d["items"]
    names = [i[0] for i in items]
    assert len(items) >= 400 and len(set(names)) == len(names)
    assert all(len(i) == 4 and i[0].strip() for i in items)
    assert "วิทยาลัยเทคนิคร้อยเอ็ด" in names
    assert any(i[1] == "ร้อยเอ็ด" and "เทคนิค" in i[0] for i in items)
    assert _client().get("/static/colleges_th.json").status_code == 200   # the sign-up form loads it before anybody has signed in


def test_a_request_waits_and_cannot_sign_in():
    a = _admin()
    _open(a)
    body, row, cid = _pending(a)
    assert row["status"] == "pending" and row["active"] is False and row["scope"] == "some" and row["colleges"] == [cid]
    assert row["ref_id"] == "6401234" and row["requested"] and "pw_hash" not in row
    r = _login(body["username"], body["password"])[1]
    assert r.status_code == 403 and "รอผู้ดูแล" in r.json()["detail"]
    assert _login(body["username"], "wrongwrong")[1].status_code == 401   # without the right password nobody learns that the name exists
    assert a.get("/api/me").json()["pending_signups"] >= 1


def test_refused_requests():
    a = _admin()
    _open(a)
    cid = _college(a, _name("วิทยาลัย-"))
    post = lambda **kw: _client().post("/api/signup", json=_form(cid, **kw))
    assert post(role="admin").status_code == 422                       # never an administrator
    assert post(username="admin").status_code == 422 and post(username="TEACHER").status_code == 422
    assert post(password="short").status_code == 422
    assert post(display_name="ก").status_code == 422                   # a real name, so the administrator can look it up
    assert post(ref_id="").status_code == 422                           # a student needs a student number
    assert post(role="teacher", ref_id="").status_code == 200          # a teacher may leave it empty
    assert post(affiliation="").status_code == 422 and post(affiliation="ก").status_code == 422 and post(affiliation="ก" * 121).status_code == 422
    n = _name()
    assert post(username=n).status_code == 200
    assert post(username=n.upper()).status_code == 422                 # the name is taken (any letter case)


def test_too_many_waiting_and_too_many_from_one_machine():
    a = _admin()
    cid = _college(a, _name("วิทยาลัย-"))
    _open(a, signup_max_pending=store.user_pending_count() + 1)
    assert _client().post("/api/signup", json=_form(cid)).status_code == 200
    r = _client().post("/api/signup", json=_form(cid))
    assert r.status_code == 422 and "จำนวนมาก" in r.json()["detail"]
    _open(a, signup_max_pending=500)
    users.reset_signup_limits()
    codes = [_client().post("/api/signup", json=_form(cid)).status_code for _ in range(users.SIGNUP_PER_HOUR + 1)]
    assert codes[:users.SIGNUP_PER_HOUR] == [200] * users.SIGNUP_PER_HOUR and codes[-1] == 422


# ---------------------------------------------------------------- the administrator decides
def test_approve_opens_the_account_with_only_the_chosen_college():
    a = _admin()
    _open(a)
    other = _college(a, _name("วิทยาลัยอื่น-"))
    body, row, cid = _pending(a)
    r = a.post(f"/api/admin/users/{row['id']}/approve", json={})
    assert r.status_code == 200 and r.json()["user"]["status"] == "active" and r.json()["user"]["active"] is True
    c, login = _login(body["username"], body["password"])
    assert login.status_code == 200 and login.json()["role"] == "student"
    ids = [x["id"] for x in c.get("/api/colleges").json()["colleges"]]
    assert cid in ids and other not in ids
    assert c.post(f"/api/colleges/{other}/open").status_code == 403
    assert a.post(f"/api/admin/users/{row['id']}/approve", json={}).status_code == 422   # only once


def test_approve_may_correct_the_role_the_name_and_the_colleges():
    a = _admin()
    _open(a)
    other = _college(a, _name("วิทยาลัยอื่น-"))
    body, row, cid = _pending(a)
    r = a.post(f"/api/admin/users/{row['id']}/approve", json={"role": "teacher", "display_name": "ครูสมศรี ใจดี", "scope": "some", "colleges": [cid, other]})
    assert r.status_code == 200
    u = r.json()["user"]
    assert u["role"] == "teacher" and u["display_name"] == "ครูสมศรี ใจดี" and sorted(u["colleges"]) == sorted([cid, other])
    assert a.post(f"/api/admin/users/{_pending(a)[1]['id']}/approve", json={"role": "admin"}).status_code == 422   # not from this button


def test_reject_keeps_the_record_and_the_person_is_told():
    a = _admin()
    _open(a)
    body, row, _ = _pending(a)
    assert a.post(f"/api/admin/users/{row['id']}/reject").json()["user"]["status"] == "rejected"
    r = _login(body["username"], body["password"])[1]
    assert r.status_code == 403 and "ไม่ได้รับการอนุมัติ" in r.json()["detail"]
    assert a.post(f"/api/admin/users/{row['id']}/reject").status_code == 422        # no longer waiting
    assert a.delete(f"/api/admin/users/{row['id']}").status_code == 200


def test_only_the_administrator_decides():
    a = _admin()
    _open(a)
    _, row, _ = _pending(a)
    assert _client().post(f"/api/admin/users/{row['id']}/approve", json={}).status_code == 401
    t, _ = _login("teacher", "teacher1234")
    assert t.post(f"/api/admin/users/{row['id']}/approve", json={}).status_code == 403
    assert t.post(f"/api/admin/users/{row['id']}/reject").status_code == 403


def test_a_closed_signup_does_not_break_the_people_already_waiting():
    a = _admin()
    _open(a)
    body, row, _ = _pending(a)
    a.put("/api/admin/settings", json={"settings": {"signup_open": False}})
    adm.invalidate()
    assert a.post(f"/api/admin/users/{row['id']}/approve", json={}).status_code == 200
    assert _login(body["username"], body["password"])[1].status_code == 200


# ---------------------------------------------------------------- forgotten password: the administrator resets it
def test_after_a_reset_the_owner_must_choose_a_new_password():
    a = _admin()
    made = a.post("/api/admin/users", json={"username": _name("t"), "display_name": "ครูทดสอบ", "role": "teacher", "password": "longenough1"}).json()["user"]
    tmp = a.post(f"/api/admin/users/{made['id']}/reset").json()["temp_password"]
    c, r = _login(made["username"], tmp)
    assert r.status_code == 200
    assert c.get("/api/me").json()["must_change"] is True
    blocked = c.get("/api/colleges")
    assert blocked.status_code == 403 and blocked.headers.get("x-error-code") == "must_change_password"
    assert c.post("/api/me/password", json={"current": tmp, "new": tmp}).status_code == 422          # not the same one again
    assert c.post("/api/me/password", json={"current": tmp, "new": "my-own-password"}).status_code == 200
    assert c.get("/api/me").json()["must_change"] is False
    assert c.get("/api/colleges").status_code == 200
    assert _login(made["username"], "my-own-password")[1].status_code == 200


def test_the_account_can_be_found_by_name_or_student_number():
    a = _admin()
    _open(a)
    body, row, _ = _pending(a, display_name="ทดสอบ ค้นหา " + _name(), ref_id="9" + str(uuid.uuid4().int)[:6])
    users_list = a.get("/api/admin/users").json()["users"]
    found = [u for u in users_list if body["display_name"] in u["display_name"] or u["ref_id"] == body["ref_id"]]
    assert [u["id"] for u in found] == [row["id"]] and found[0]["ref_id"] == body["ref_id"]


# ---------------------------------------------------------------- a database made before sign-up existed
def test_an_older_database_gets_the_new_columns_and_keeps_its_accounts():
    keep = store.db_path()
    old = os.path.join(tempfile.mkdtemp(), "old.db")
    db = sqlite3.connect(old)
    db.executescript("""
CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL, uname TEXT NOT NULL UNIQUE, display_name TEXT NOT NULL DEFAULT '',
  role TEXT NOT NULL, pw_hash TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, scope TEXT NOT NULL DEFAULT 'all', created REAL NOT NULL,
  created_by TEXT NOT NULL DEFAULT '', last_login REAL, last_ip TEXT NOT NULL DEFAULT '');
INSERT INTO users(username, uname, role, pw_hash, created) VALUES('มาก่อน', 'มาก่อน', 'teacher', 'x', 1.0);""")
    db.commit()
    db.close()
    try:
        store.init(old)
        row = store.user_by_name("มาก่อน")
        assert row["status"] == "active" and row["active"] is True and row["ref_id"] == "" and row["must_change"] is False
        assert store.user_pending_count() == 0
    finally:
        store.init(keep)


# ---------------------------------------------------------------- the back office knows about it
def test_the_status_page_warns_about_requests_waiting():
    a = _admin()
    _open(a)
    texts = lambda: [c["text"] for c in a.get("/api/admin/status").json()["checks"]]
    before = store.user_pending_count()
    _pending(a)
    mine = [t for t in texts() if "คำขอสมัคร" in t]
    assert mine and str(before + 1) in mine[0]
    chk = next(c for c in a.get("/api/admin/status").json()["checks"] if "คำขอสมัคร" in c["text"])
    assert chk["ok"] is False and "ผู้ใช้" in chk["hint"]
    for u in a.get("/api/admin/users").json()["users"]:
        if u["status"] == "pending":
            a.post(f"/api/admin/users/{u['id']}/reject")
    assert any("เปิดรับสมัครสมาชิกอยู่" in t for t in texts())


def test_the_new_settings_are_on_the_settings_page():
    a = _admin()
    keys = {x["key"] for x in a.get("/api/admin/settings").json()["settings"]}
    assert {"signup_open", "signup_max_pending", "builtin_off"} <= keys
    assert a.put("/api/admin/settings", json={"settings": {"signup_max_pending": 0}}).status_code == 422   # a limit below 1 is refused with a reason


# ---------------------------------------------------------------- the administrator manages an account that signed up
def _active(a):
    body, row, cid = _pending(a)
    a.post(f"/api/admin/users/{row['id']}/approve", json={})
    return body, row["id"], cid


def test_the_user_name_and_the_number_can_be_corrected():
    a = _admin()
    _open(a)
    body, uid, _ = _active(a)
    c, _ = _login(body["username"], body["password"])
    new = _name("n")
    r = a.put(f"/api/admin/users/{uid}", json={"username": new, "ref_id": " 64 01 999 ", "display_name": "สมศรี  ใจดี "})
    assert r.status_code == 200
    u = r.json()["user"]
    assert u["username"] == new and u["ref_id"] == "6401999" and u["display_name"] == "สมศรี ใจดี"
    users.invalidate()
    assert _login(body["username"], body["password"])[1].status_code == 401                 # the old name no longer signs in
    assert _login(new, body["password"])[1].status_code == 200
    assert c.get("/api/me").json()["username"] == new                                          # an open session follows the new name


def test_a_renamed_user_name_follows_the_same_rules():
    a = _admin()
    _open(a)
    b1, u1, _ = _active(a)
    b2, u2, _ = _active(a)
    put = lambda uid, name: a.put(f"/api/admin/users/{uid}", json={"username": name})
    assert put(u1, b2["username"]).status_code == 422 and "อยู่แล้ว" in put(u1, b2["username"]).json()["detail"]
    assert put(u1, b2["username"].upper()).status_code == 422          # taken in another letter case
    assert put(u1, "admin").status_code == 422 and put(u1, "Teacher").status_code == 422
    assert put(u1, "a b").status_code == 422 and put(u1, "ab").status_code == 422
    assert put(u1, b1["username"]).status_code == 200                   # the same name again is no change, not an error


def test_the_administrator_may_choose_the_new_password_or_let_the_system_make_one():
    a = _admin()
    _open(a)
    body, uid, _ = _active(a)
    r = a.post(f"/api/admin/users/{uid}/reset", json={"password": "chosen-by-admin"})
    assert r.status_code == 200 and r.json()["temp_password"] == ""                               # nothing to show: the administrator typed it
    c, login = _login(body["username"], "chosen-by-admin")
    assert login.status_code == 200 and c.get("/api/me").json()["must_change"] is True            # still must be replaced by the owner
    assert a.post(f"/api/admin/users/{uid}/reset", json={"password": "short"}).status_code == 422
    assert _login(body["username"], "chosen-by-admin")[1].status_code == 200                      # a refused one changed nothing
    random_ = a.post(f"/api/admin/users/{uid}/reset", json={}).json()["temp_password"]
    assert len(random_) == 10 and _login(body["username"], random_)[1].status_code == 200


def test_approve_can_fix_a_typo_in_the_number_and_the_user_name():
    a = _admin()
    _open(a)
    body, row, _ = _pending(a)
    new = _name("fix")
    r = a.post(f"/api/admin/users/{row['id']}/approve", json={"ref_id": "6400000", "username": new})
    assert r.status_code == 200 and r.json()["user"]["ref_id"] == "6400000" and r.json()["user"]["username"] == new
    assert _login(new, body["password"])[1].status_code == 200


def test_an_account_the_administrator_made_may_carry_a_number_too():
    a = _admin()
    r = a.post("/api/admin/users", json={"username": _name("m"), "display_name": "ครูทดสอบ", "role": "teacher", "password": "longenough1", "ref_id": "T-0042"})
    assert r.status_code == 200 and r.json()["user"]["ref_id"] == "T-0042"
