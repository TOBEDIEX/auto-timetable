"""Accounts made on the administrator's page, and the colleges each of them may open."""
import os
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
    yield
    store.settings_forget(list(adm.SPEC))
    adm.invalidate()
    adm.reset_login_failures()


def _client():
    return TestClient(app, raise_server_exceptions=False)


def _login(user="admin", pw="admin1234"):
    c = _client()
    r = c.post("/api/login", json={"username": user, "password": pw})
    return c, r


def _admin():
    c, r = _login()
    assert r.status_code == 200, r.text
    return c


def _name(prefix="u"):
    return f"{prefix}{uuid.uuid4().hex[:8]}"


def _make(c, role="teacher", password="longenough1", **kw):
    r = c.post("/api/admin/users", json={"username": kw.pop("username", _name()), "display_name": kw.pop("display_name", "ทดสอบ"), "role": role,
                                          "password": password, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def _college(c, name):
    files = [("files", (n, d, "text/csv")) for n, d in official.sample_files()]
    r = c.post("/api/auto/import", files=files, data={"start": "false"}, headers={"X-College-New": quote(name)})
    assert r.status_code == 200, r.text
    return int(r.headers["x-college"])


# ---------------------------------------------------------------- the pieces
def test_password_is_hashed_and_checked():
    h = users.hash_password("correct horse")
    assert h.startswith("pbkdf2_sha256$") and "correct horse" not in h
    assert users.verify_password("correct horse", h) and not users.verify_password("wrong", h)
    assert users.hash_password("correct horse") != h            # a salt of its own every time
    assert not users.verify_password("x", "garbage") and not users.verify_password("x", "")


def test_names_and_passwords_are_validated():
    for bad in ("ab", "a b c", "x" * 33, "ครู/สมศรี", ""):
        with pytest.raises(users.UserError):
            users.valid_username(bad, ("admin",))
    with pytest.raises(users.UserError):
        users.valid_username("Admin", ("admin", "teacher"))     # a built-in name in any letter case
    assert users.valid_username("สมศรี.ใจดี", ()) == "สมศรี.ใจดี"
    with pytest.raises(users.UserError):
        users.valid_password("short")
    assert len(users.temp_password()) == 10 and users.temp_password() != users.temp_password()


# ---------------------------------------------------------------- the page's API
def test_only_the_administrator_reaches_the_account_pages():
    assert _client().get("/api/admin/users").status_code == 401
    t, r = _login("teacher", "teacher1234")
    assert r.status_code == 200
    for method, path in (("get", "/api/admin/users"), ("post", "/api/admin/users"), ("put", "/api/admin/users/1"),
                         ("delete", "/api/admin/users/1"), ("post", "/api/admin/users/1/reset")):
        assert getattr(t, method)(path).status_code == 403, (method, path)


def test_create_login_and_the_list_shows_the_builtin_accounts_too():
    a = _admin()
    made = _make(a, "teacher", username="T-" + _name())
    c, r = _login(made["user"]["username"], "longenough1")
    assert r.status_code == 200 and r.json()["role"] == "teacher"
    me = c.get("/api/me").json()
    assert me["username"] == made["user"]["username"] and me["can_change_password"] is True and "uid" not in me
    listing = a.get("/api/admin/users").json()
    assert {b["username"] for b in listing["builtin"]} == {"admin", "teacher", "student"}
    row = next(u for u in listing["users"] if u["id"] == made["user"]["id"])
    assert row["role_th"] == "ครู" and row["last_login"] and "pw_hash" not in row
    assert _login(made["user"]["username"], "wrongpass")[1].status_code == 401


def test_refused_names_and_passwords():
    a = _admin()
    post = lambda **kw: a.post("/api/admin/users", json={"username": _name(), "role": "teacher", "password": "longenough1", **kw})
    assert post(username="admin").status_code == 422           # a built-in name
    assert post(username="TEACHER").status_code == 422
    assert post(password="short").status_code == 422
    assert post(role="boss").status_code == 422
    n = _name()
    assert post(username=n).status_code == 200
    assert post(username=n.upper()).status_code == 422          # same name in another letter case
    assert "ชื่อ" in post(username=n).json()["detail"]


def test_blank_password_makes_a_temporary_one_shown_once():
    a = _admin()
    made = _make(a, password="")
    tmp = made["temp_password"]
    assert len(tmp) == 10
    assert _login(made["user"]["username"], tmp)[1].status_code == 200
    assert "temp_password" not in a.get("/api/admin/users").text


def test_reset_replaces_the_password():
    a = _admin()
    made = _make(a)
    uid, name = made["user"]["id"], made["user"]["username"]
    new = a.post(f"/api/admin/users/{uid}/reset").json()["temp_password"]
    assert _login(name, "longenough1")[1].status_code == 401
    assert _login(name, new)[1].status_code == 200
    assert a.post("/api/admin/users/999999/reset").status_code == 422


def test_a_closed_account_stops_at_its_next_request_and_cannot_log_in():
    a = _admin()
    made = _make(a)
    uid, name = made["user"]["id"], made["user"]["username"]
    c, _ = _login(name, "longenough1")
    assert c.get("/api/me").status_code == 200
    assert a.put(f"/api/admin/users/{uid}", json={"active": False}).status_code == 200
    users.invalidate()
    assert c.get("/api/me").status_code == 401
    r = _login(name, "longenough1")[1]
    assert r.status_code == 403 and "ปิด" in r.json()["detail"]
    assert _login(name, "badbadbad")[1].status_code == 401     # a closed account is not told apart from a wrong password without the right one
    a.put(f"/api/admin/users/{uid}", json={"active": True})
    assert _login(name, "longenough1")[1].status_code == 200


def test_a_deleted_account_stops_at_its_next_request():
    a = _admin()
    made = _make(a)
    c, _ = _login(made["user"]["username"], "longenough1")
    assert a.delete(f"/api/admin/users/{made['user']['id']}").status_code == 200
    users.invalidate()
    assert c.get("/api/me").status_code == 401
    assert _login(made["user"]["username"], "longenough1")[1].status_code == 401


def test_a_new_role_applies_at_once():
    a = _admin()
    made = _make(a, "teacher")
    uid = made["user"]["id"]
    c, _ = _login(made["user"]["username"], "longenough1")
    assert c.get("/api/admin/settings").status_code == 403
    a.put(f"/api/admin/users/{uid}", json={"role": "admin"})
    users.invalidate()
    assert c.get("/api/admin/settings").status_code == 200
    a.put(f"/api/admin/users/{uid}", json={"role": "student"})
    users.invalidate()
    assert c.get("/api/admin/settings").status_code == 403


def test_nobody_closes_deletes_or_demotes_themself():
    a = _admin()
    made = _make(a, "admin")
    uid = made["user"]["id"]
    me, _ = _login(made["user"]["username"], "longenough1")
    assert me.put(f"/api/admin/users/{uid}", json={"active": False}).status_code == 422
    assert me.put(f"/api/admin/users/{uid}", json={"role": "teacher"}).status_code == 422
    assert me.delete(f"/api/admin/users/{uid}").status_code == 422
    assert me.put(f"/api/admin/users/{uid}", json={"display_name": "ชื่อใหม่"}).status_code == 200   # renaming itself is fine
    assert a.delete(f"/api/admin/users/{uid}").status_code == 200                                       # another administrator may


def test_change_own_password():
    a = _admin()
    made = _make(a)
    name = made["user"]["username"]
    c, _ = _login(name, "longenough1")
    assert c.post("/api/me/password", json={"current": "nope", "new": "anotherpass1"}).status_code == 422
    assert c.post("/api/me/password", json={"current": "longenough1", "new": "short"}).status_code == 422
    assert c.post("/api/me/password", json={"current": "longenough1", "new": "longenough1"}).status_code == 422
    assert c.post("/api/me/password", json={"current": "longenough1", "new": "anotherpass1"}).status_code == 200
    assert _login(name, "longenough1")[1].status_code == 401 and _login(name, "anotherpass1")[1].status_code == 200
    b, _ = _login("teacher", "teacher1234")
    assert b.post("/api/me/password", json={"current": "teacher1234", "new": "something-else"}).status_code == 400   # built-in: set in the environment


def test_the_builtin_teacher_and_student_can_be_switched_off():
    a = _admin()
    t, _ = _login("teacher", "teacher1234")
    assert t.get("/api/me").status_code == 200
    assert a.put("/api/admin/settings", json={"settings": {"builtin_off": True}}).status_code == 200
    adm.invalidate()
    assert t.get("/api/me").status_code == 401                              # the session that was open stops too
    assert _login("teacher", "teacher1234")[1].status_code == 401
    assert _login("student", "student1234")[1].status_code == 401
    assert _login("admin", "admin1234")[1].status_code == 200              # the administrator never locks itself out
    made = _make(a)
    assert _login(made["user"]["username"], "longenough1")[1].status_code == 200


# ---------------------------------------------------------------- which colleges
def test_an_administrator_always_sees_every_college():
    a = _admin()
    made = _make(a, "admin", scope="some", colleges=[1])
    assert made["user"]["scope"] == "all" and made["user"]["colleges"] == []


def test_a_limited_account_sees_and_opens_only_its_colleges():
    a = _admin()
    ca, cb = _college(a, _name("วิทยาลัยก-")), _college(a, _name("วิทยาลัยข-"))
    made = _make(a, "teacher", scope="some", colleges=[ca])
    assert made["user"]["colleges"] == [ca]
    c, _ = _login(made["user"]["username"], "longenough1")
    ids = [x["id"] for x in c.get("/api/colleges").json()["colleges"]]
    assert ca in ids and cb not in ids
    assert c.post(f"/api/colleges/{ca}/open").status_code == 200
    assert c.post(f"/api/colleges/{cb}/open").status_code == 403
    assert c.get("/api/report", headers={"X-College": str(ca)}).status_code in (200, 404)
    r = c.get("/api/report", headers={"X-College": str(cb)})
    assert r.status_code == 403 and r.json()["code"] == "college_forbidden"
    assert c.get(f"/api/report?college={cb}").status_code == 403
    c.cookies.set("tt_college", str(cb))                                    # a cookie that names a forbidden college binds nothing: at most the allowed one answers
    r = c.get("/api/overview")
    assert r.status_code == 200 and r.headers.get("x-college") in (None, str(ca))


def test_nothing_leaks_through_the_college_opened_last():
    a = _admin()
    cb = _college(a, _name("วิทยาลัยลับ-"))
    a.post(f"/api/colleges/{cb}/open")                                       # now the "last opened" one
    made = _make(a, "student", scope="some", colleges=[])
    c, _ = _login(made["user"]["username"], "longenough1")
    assert c.get("/api/colleges").json()["colleges"] == []
    assert c.get("/api/overview").json().get("loaded") in (False, None)
    assert c.get("/api/entities?view=group").status_code in (200, 404, 409)


def test_changing_the_colleges_applies_and_deleting_a_college_removes_it():
    a = _admin()
    ca, cb = _college(a, _name("วิทยาลัยค-")), _college(a, _name("วิทยาลัยง-"))
    made = _make(a, "teacher", scope="some", colleges=[ca])
    uid = made["user"]["id"]
    c, _ = _login(made["user"]["username"], "longenough1")
    assert c.post(f"/api/colleges/{cb}/open").status_code == 403
    a.put(f"/api/admin/users/{uid}", json={"scope": "some", "colleges": [ca, cb]})
    users.invalidate()
    assert c.post(f"/api/colleges/{cb}/open").status_code == 200
    a.put(f"/api/admin/users/{uid}", json={"scope": "all"})
    users.invalidate()
    assert store.user_get(uid)["colleges"] == []
    a.put(f"/api/admin/users/{uid}", json={"scope": "some", "colleges": [cb]})
    store.delete(cb)
    assert store.user_get(uid)["colleges"] == []
    assert store.user_get(uid)["scope"] == "some"                            # limited to nothing: sees no college at all
