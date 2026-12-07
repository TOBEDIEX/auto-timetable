"""Master-data pages: teachers / groups / subjects / rooms listed from the college's own files, with checked add / edit / delete."""
import os
import sys
import tempfile
from urllib.parse import quote

os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import pytest
from fastapi.testclient import TestClient

from app import official
from app.main import app


@pytest.fixture()
def api():
    c = TestClient(app, raise_server_exceptions=False)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    files = [("files", (n, d, "text/csv")) for n, d in official.sample_files()]
    r = c.post("/api/auto/import", files=files, data={"start": "false"}, headers={"X-College-New": quote("วิทยาลัยจัดการข้อมูล" + os.urandom(3).hex())})
    assert r.status_code == 200, r.text
    h = {"X-College": r.headers["x-college"]}
    return c, h


def _tab(c, h, role):
    return next(t for t in c.get("/api/manage", headers=h).json()["tables"] if t["role"] == role)


def _rows(c, h, key, **kw):
    return c.get("/api/manage/rows", params={"key": key, **kw}, headers=h).json()


def _save(c, h, tab, **body):
    return c.post("/api/manage/save", json={"key": tab["key"], "version": body.pop("version", None) or _rows(c, h, tab["key"])["version"], **body}, headers=h)


def test_tables_are_named_in_thai_and_only_admin_sees_them(api):
    c, h = api
    roles = {t["role"] for t in c.get("/api/manage", headers=h).json()["tables"]}
    assert {"teachers", "groups", "subjects", "rooms", "teach", "register"} <= roles
    t = _tab(c, h, "teachers")
    assert [x["label"] for x in t["columns"]] == ["รหัสครู", "ชื่อครู"] and t["count"] == 10
    s = TestClient(app, raise_server_exceptions=False)
    s.post("/api/login", json={"username": "teacher", "password": "teacher1234"})
    assert s.get("/api/manage", headers=h).status_code == 403


def test_add_edit_and_the_data_is_read_again(api):
    c, h = api
    t = _tab(c, h, "teachers")
    r = _save(c, h, t, op="add", values={"0": "T99", "1": "ครูใหม่"})
    assert r.status_code == 200, r.text
    assert c.get("/api/status", headers=h).json()["summary"]["teachers"] == 11
    assert _save(c, h, t, op="add", values={"0": "t99", "1": "ซ้ำ"}).status_code == 422          # the code exists (any letter case)
    assert _save(c, h, t, op="add", values={"0": "", "1": "ไม่มีรหัส"}).status_code == 422
    row = next(x for x in _rows(c, h, t["key"], q="T99")["rows"])
    assert _save(c, h, t, op="edit", row=row["r"], values={"0": "CHANGED", "1": "ครูแก้ชื่อ"}).status_code == 200
    got = next(x for x in _rows(c, h, t["key"], q="ครูแก้ชื่อ")["rows"])
    assert got["cells"] == ["T99", "ครูแก้ชื่อ"]                                                   # the code cannot be changed
    assert _save(c, h, t, op="edit", row=row["r"], values={"0": "T99", "1": "ครูแก้ชื่อ"}).status_code == 422   # nothing changed


def test_references_are_checked_and_delete_warns(api):
    c, h = api
    g = _tab(c, h, "groups")
    first = _rows(c, h, g["key"])["rows"][0]
    assert _save(c, h, g, op="edit", row=first["r"], values={"0": first["cells"][0], "1": "x", "2": "30", "3": "NOPE"}).status_code == 422   # advisor must exist
    assert _save(c, h, g, op="edit", row=first["r"], values={"0": first["cells"][0], "1": "x", "2": "abc", "3": "T02"}).status_code == 422    # a number
    assert _save(c, h, g, op="edit", row=first["r"], values={"0": first["cells"][0], "1": "กลุ่มใหม่", "2": "31", "3": "T02"}).status_code == 200
    t = _tab(c, h, "teachers")
    used = next(x for x in _rows(c, h, t["key"])["rows"] if x["used"])
    r = _save(c, h, t, op="delete", row=used["r"])
    assert r.status_code == 409 and r.headers.get("x-error-code") == "in_use"
    assert _save(c, h, t, op="delete", row=used["r"], force=True).status_code == 200
    assert c.get("/api/status", headers=h).json()["summary"]["teachers"] == 9


def test_stale_page_is_refused(api):
    c, h = api
    t = _tab(c, h, "rooms")
    assert _save(c, h, t, op="add", values={"0": "R9", "1": "ห้องใหม่"}, version="stale").status_code == 422


JD = os.path.join(os.path.dirname(__file__), "fixtures", "judges_ds")


def _judges(c):
    files = [("files", (n, open(os.path.join(JD, n), "rb").read(), "text/csv")) for n in sorted(os.listdir(JD)) if n.endswith(".csv")]
    r = c.post("/api/auto/import", files=files, data={"start": "false"}, headers={"X-College-New": quote("วิทยาลัยกรรมการ" + os.urandom(3).hex())})
    assert r.status_code == 200, r.text
    return {"X-College": r.headers["x-college"]}


def test_the_judges_own_columns_are_named_in_thai_and_the_next_code_is_offered(api):
    c, _ = api
    h = _judges(c)
    g = _tab(c, h, "groups")
    assert [x["label"] for x in g["columns"]] == ["รหัสกลุ่ม", "รหัสกลุ่มตามทะเบียน", "ชื่อกลุ่ม", "ครูที่ปรึกษา"]
    adv = next(x for x in g["columns"] if x["label"] == "ครูที่ปรึกษา")
    assert adv["ref"] == "teachers" and adv["free"]                      # a list of teachers, not a box to type in
    d = _rows(c, h, g["key"])
    assert d["next_code"] == "G06"                                       # the new group's code is suggested
    assert {o["label"] for o in d["refs"]["teachers"]}                    # the teachers to choose from
    room = _tab(c, h, "rooms")
    assert "ประเภทห้อง" in [x["label"] for x in room["columns"]]
    assert [x["label"] for x in _tab(c, h, "subjects")["columns"]][-3:] == ["ทฤษฎี (ชม.)", "ปฏิบัติ (ชม.)", "หน่วยกิต"]


def test_next_code_follows_the_codes_already_there():
    from app.manage import next_code
    assert next_code(["G01", "G02", "G05"]) == "G06" and next_code(["T009", "T010"]) == "T011" and next_code([]) == "" and next_code(["ครู", "ก"]) == ""
