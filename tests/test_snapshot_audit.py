"""Safety copies before a delete / replace, bringing ONE college back, and the audit log."""
import glob
import hashlib
import os
import tempfile
import threading
from urllib.parse import quote

os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())

import pytest
from fastapi.testclient import TestClient

from app import store
from app.main import app, S
from tests.test_room_kinds import _files


def _admin():
    c = TestClient(app)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    return c


def _college(c, name):
    r = c.post("/api/auto/import", files=[("files", (n, d)) for n, d in _files()], data={"start": "false"}, headers={"X-College-New": quote(name)})
    assert r.status_code == 200, r.text
    return int(r.headers["x-college"])


def _digest(cid):
    st = store.load_state(cid)
    src, _ = store.load_sources(cid)
    return hashlib.sha256((str(st) + "".join(n + d.hex() for n, d in src)).encode()).hexdigest()


def test_delete_makes_a_copy_first_and_the_college_comes_back_identical_under_a_new_name():
    c = _admin()
    cid = _college(c, "วิทยาลัยทดสอบกู้คืน")
    before = _digest(cid)
    assert c.request("DELETE", f"/api/colleges/{cid}", json={"confirm_name": "วิทยาลัยทดสอบกู้คืน"}).status_code == 200
    assert store.get(cid) is None
    snap = next(x for x in c.get("/api/admin/snapshots").json()["snapshots"] if x["reason"] == "delete")
    cols = c.get(f"/api/admin/snapshots/{snap['name']}/colleges").json()["colleges"]
    old = next(x for x in cols if x["name"] == "วิทยาลัยทดสอบกู้คืน")
    r = c.post(f"/api/admin/snapshots/{snap['name']}/restore-college", json={"college_id": old["id"]})
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["name"] == "วิทยาลัยทดสอบกู้คืน (กู้คืน)" and got["id"] != cid
    assert _digest(got["id"]) == before                              # same data set, conditions, timetable and uploaded files
    r2 = c.post(f"/api/admin/snapshots/{snap['name']}/restore-college", json={"college_id": old["id"]})
    assert r2.json()["name"].endswith("(กู้คืน) 2")                  # a second restore never overwrites the first
    acts = [x["action"] for x in c.get("/api/admin/audit").json()["rows"]]
    assert "college_delete" in acts and acts.count("college_restore") == 2


def test_no_copy_no_delete(monkeypatch):
    c = _admin()
    cid = _college(c, "วิทยาลัยลบไม่ได้")
    def boom(reason):
        raise store.StoreError("พื้นที่ดิสก์ไม่พอ")
    monkeypatch.setattr(store, "snapshot", boom)
    r = c.request("DELETE", f"/api/colleges/{cid}", json={"confirm_name": "วิทยาลัยลบไม่ได้"})
    assert r.status_code == 503 and store.get(cid) is not None
    r = c.post("/api/auto/import", files=[("files", (n, d)) for n, d in _files()], data={"start": "false"}, headers={"X-College": str(cid)})
    assert r.status_code == 503                                       # an upload over existing data is refused too


def test_an_upload_over_existing_data_keeps_the_old_one_but_a_first_upload_makes_no_copy():
    c = _admin()
    n0 = len([x for x in store.snapshot_list() if x["reason"] == "replace"])
    cid = _college(c, "วิทยาลัยแทนที่")
    assert len([x for x in store.snapshot_list() if x["reason"] == "replace"]) == n0   # nothing to lose yet
    r = c.post("/api/auto/import", files=[("files", (n, d)) for n, d in _files()], data={"start": "false"}, headers={"X-College": str(cid)})
    assert r.status_code == 200, r.text
    assert len([x for x in store.snapshot_list() if x["reason"] == "replace"]) == n0 + 1


def test_purge_empty_makes_no_copies():
    n0 = len(store.snapshot_list())
    cid = store.create_unnamed()
    assert store.purge_empty() >= 1 and store.get(cid) is None
    assert len(store.snapshot_list()) == n0


def test_retention_is_per_reason_and_a_run_of_replaces_cannot_push_out_a_delete_copy():
    store.snapshot("delete")
    keep_delete = [x["name"] for x in store.snapshot_list() if x["reason"] == "delete"]
    for _ in range(store.SNAP_KEEP["replace"] + 3):
        store.snapshot("replace")
    assert len([x for x in store.snapshot_list() if x["reason"] == "replace"]) == store.SNAP_KEEP["replace"]
    assert set(keep_delete) <= {x["name"] for x in store.snapshot_list()}


def test_a_copy_taken_while_others_write_is_whole():
    import sqlite3, gzip, shutil
    cid = store.create_unnamed()
    stop = threading.Event()
    def writer():
        i = 0
        while not stop.is_set():
            store.save_state(cid, {"problem": None, "n": i}, {"groups": 1})
            i += 1
    t = threading.Thread(target=writer); t.start()
    try:
        names = [store.snapshot("manual") for _ in range(3)]
    finally:
        stop.set(); t.join()
    for n in names:
        tmp = tempfile.mkdtemp()
        plain = os.path.join(tmp, "x.db")
        with gzip.open(store.snapshot_path(n), "rb") as g, open(plain, "wb") as f:
            shutil.copyfileobj(g, f)
        con = sqlite3.connect(plain)
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        con.close()
    store.delete(cid)


def test_a_name_that_is_not_in_the_listing_is_not_found_whatever_it_looks_like():
    c = _admin()
    for bad in ("..%2F..%2Ftimetable.db", "nope.db.gz", "pre-20200101-000000-delete.db.gz"):
        assert c.get(f"/api/admin/snapshots/{bad}/colleges").status_code == 404
        assert c.post(f"/api/admin/snapshots/{bad}/restore-college", json={"college_id": 1}).status_code == 404


def test_only_the_administrator_may_see_or_use_any_of_it():
    c = TestClient(app)
    for method, url in (("GET", "/api/admin/audit"), ("GET", "/api/admin/snapshots"), ("POST", "/api/admin/snapshots"),
                        ("GET", "/api/admin/snapshots/x/colleges"), ("POST", "/api/admin/snapshots/x/restore-college")):
        assert c.request(method, url, json={}).status_code in (401, 403)


def test_login_and_writes_are_in_the_audit_log_and_a_wrong_password_never_stores_the_password():
    c = TestClient(app)
    c.post("/api/login", json={"username": "admin", "password": "wrong-secret-xyz"})
    a = _admin()
    cid = _college(a, "วิทยาลัยบันทึก")
    rows = a.get("/api/admin/audit?limit=1000").json()["rows"]
    assert any(x["action"] == "login_failed" for x in rows) and any(x["action"] == "login" for x in rows)
    assert any(x["action"] == "POST /api/auto/import" and x["college_id"] == cid and x["actor"] == "admin" for x in rows)
    assert "wrong-secret-xyz" not in str(rows)
