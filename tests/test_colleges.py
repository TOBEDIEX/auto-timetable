"""Several colleges in one server: each keeps its own data, nothing leaks between them, everything survives a restart."""
import os
import sys
import tempfile
import time

os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from fastapi.testclient import TestClient

from app import main as M
from app import store


def _admin():
    c = TestClient(M.app)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    return c


def _load(c, size, **hdr):
    r = c.get(f"/api/auto/sample/{size}?start=false", headers=hdr)
    assert r.status_code == 200, r.text
    return int(r.headers["x-college"])


def _groups(c, cid):
    return c.get("/api/problem", headers={"X-College": str(cid)}).json()["summary"]["groups"]


def test_second_upload_creates_a_new_college_and_keeps_the_first():
    a, b = _admin(), _admin()                      # two browsers: no cookie, no header
    ca = _load(a, "small")
    cb = _load(b, "medium")
    assert ca != cb
    assert _groups(a, ca) == 6 and _groups(b, cb) != 6
    ids = [c["id"] for c in a.get("/api/colleges").json()["colleges"]]
    assert ca in ids and cb in ids


def test_tab_header_wins_over_the_cookie():
    c = _admin()
    ca = _load(c, "small")
    cb = _load(c, "medium", **{"X-College": ""})   # empty header: the cookie (college a) decides, so this REPLACES a ... see below
    assert cb == ca                                  # same session, no header: still the same college (replace)
    d = _admin()
    other = _load(d, "small")
    assert other != ca
    assert _groups(c, other) == 6                    # c reads another college by header without touching its own cookie
    assert _groups(c, ca) != 6


def test_unbound_write_is_refused_for_admin_and_role_checks_come_first():
    fresh = TestClient(M.app)
    assert fresh.post("/api/generate", json={}).status_code == 401
    M._LAST[0] = None
    c = _admin()
    r = c.post("/api/generate", json={})
    assert r.status_code == 409 and "วิทยาลัย" in r.json()["detail"]


def test_reload_from_the_database_is_identical():
    c = _admin()
    cid = _load(c, "small")
    ws = M._load_workspace(cid)
    ws.report_meta = {"college": "วิทยาลัยทดสอบ"}
    M.save_state(ws)
    before = M._doc_of(ws)
    M.WORKSPACES.clear()
    again = M._load_workspace(cid)
    assert again is not ws and M._doc_of(again) == before
    assert [n for n, _ in again.sources] == [n for n, _ in ws.sources]


def test_a_job_lands_in_its_own_college_while_another_is_open():
    c = _admin()
    ca = _load(c, "small")
    r = c.post("/api/generate", json={"method": "cpsat", "seed": 1, "time_limit": 3, "quality": "fast"}, headers={"X-College": str(ca)})
    assert r.status_code == 200, r.text
    job = r.json()["job_id"]
    d = _admin()
    cb = _load(d, "small")                           # another college is opened and becomes "last"
    for _ in range(120):
        s = c.get(f"/api/jobs/{job}").json()
        if s["status"] != "running":
            break
        time.sleep(0.5)
    assert s["status"] == "done", s
    assert M._load_workspace(ca).current_run() is not None
    assert M._load_workspace(cb).current_run() is None


def test_legacy_import_runs_once(tmp_path):
    store.init(tmp_path / "x.db")
    try:
        doc = {"problem": {"groups": []}}
        assert store.import_legacy("ข้อมูลเดิม", doc, {"groups": 1}, [("a.csv", b"x")], set()) is not None
        assert store.import_legacy("ข้อมูลเดิม", doc, {"groups": 1}, [("a.csv", b"x")], set()) is None
        assert len(store.list_colleges(with_data_only=False)) == 1
    finally:
        store.init(os.path.join(os.environ["TT_DATA_DIR"], "timetable.db"))


def test_names_compare_without_spaces_or_punctuation(tmp_path):
    store.init(tmp_path / "y.db")
    try:
        store.create("วิทยาลัย เทคนิค A")
        try:
            store.create("วิทยาลัยเทคนิค-a")
            raise AssertionError("duplicate accepted")
        except store.StoreError:
            pass
        assert store.find_by_name("วิทยาลัยเทคนิค  A")["name"] == "วิทยาลัย เทคนิค A"
    finally:
        store.init(os.path.join(os.environ["TT_DATA_DIR"], "timetable.db"))


def test_a_late_response_with_the_old_session_cookie_cannot_unbind_the_college():
    c = _admin()
    old_session = c.cookies.get("session")           # what a request already in flight would hand back after the upload
    cid = _load(c, "small")
    c.cookies.set("session", old_session)
    assert c.cookies.get("tt_college") == str(cid)
    assert c.post("/api/generate", json={}).status_code != 409   # still bound (the request is judged on its merits, not refused as unbound)


def test_named_new_college_and_the_duplicate_check():
    from urllib.parse import quote
    c = _admin()
    name = "วิทยาลัยเทคนิคทดสอบ ก"
    assert c.get("/api/colleges/check", params={"name": name}).json()["exists"] is None
    r = c.get("/api/auto/sample/small?start=false", headers={"X-College-New": quote(name)})
    assert r.status_code == 200, r.text
    cid = int(r.headers["x-college"])
    assert store.get(cid)["name"] == name and M._report_meta().get("college") != ""
    chk = c.get("/api/colleges/check", params={"name": "วิทยาลัยเทคนิค ทดสอบก"}).json()
    assert chk["exists"]["id"] == cid                      # spaces do not make a different college
    again = _admin().get("/api/auto/sample/small?start=false", headers={"X-College-New": quote(name)})
    assert again.status_code == 409 and again.json()["code"] == "college_exists"
    assert _groups(c, cid) == 6                            # nothing was touched
    teacher = TestClient(M.app)
    assert teacher.post("/api/login", json={"username": "teacher", "password": "teacher1234"}).status_code == 200
    assert teacher.get("/api/colleges/check", params={"name": name}).status_code == 403


def test_similar_names_are_found_without_flagging_unrelated_ones(tmp_path):
    store.init(tmp_path / "z.db")
    try:
        store.create("วิทยาลัยเทคนิคเชียงใหม่")
        store.create("วิทยาลัยการอาชีพบ้านไผ่")
        assert [c["name"] for c in store.similar("วิทยาลัยเทคนิคเชียงใหม")] == ["วิทยาลัยเทคนิคเชียงใหม่"]
        assert [c["name"] for c in store.similar("เทคนิคเชียงใหม่")] == ["วิทยาลัยเทคนิคเชียงใหม่"]
        assert store.similar("วิทยาลัยเทคนิคขอนแก่น") == []
        assert store.similar("smoke-ui_smoke_clean-a3f9c1") == []
    finally:
        store.init(os.path.join(os.environ["TT_DATA_DIR"], "timetable.db"))


def test_download_originals_and_delete_needs_the_exact_name():
    import io
    import zipfile
    c = _admin()
    cid = _load(c, "small")
    z = c.get(f"/api/colleges/{cid}/files")
    assert z.status_code == 200 and z.headers["content-type"] == "application/zip"
    assert zipfile.ZipFile(io.BytesIO(z.content)).namelist()
    name = store.get(cid)["name"]
    assert c.request("DELETE", f"/api/colleges/{cid}", json={"confirm_name": "ผิดชื่อ"}).status_code == 422
    assert store.get(cid) is not None
    other = _admin()
    cb = _load(other, "small")
    assert c.request("DELETE", f"/api/colleges/{cid}", json={"confirm_name": name}).json()["deleted"] == cid
    assert store.get(cid) is None and cid not in M.WORKSPACES
    assert store.get(cb) is not None and _groups(other, cb) == 6          # the other college is untouched
    assert c.get(f"/api/colleges/{cid}/files").status_code == 404
    gone = c.get("/api/problem", headers={"X-College": str(cid)})
    assert gone.status_code == 409 and gone.json()["code"] == "college_gone"   # a stale tab is told, not shown someone else's data
    teacher = TestClient(M.app)
    teacher.post("/api/login", json={"username": "teacher", "password": "teacher1234"})
    assert teacher.request("DELETE", f"/api/colleges/{cb}", json={"confirm_name": store.get(cb)["name"]}).status_code == 403
    assert store.get(cb) is not None


def test_rename_refuses_a_name_another_college_has():
    c = _admin()
    a, b = _load(c, "small"), _load(_admin(), "small")
    assert c.put(f"/api/colleges/{a}", json={"name": "วิทยาลัยชื่อใหม่ ก"}).json()["name"] == "วิทยาลัยชื่อใหม่ ก"
    assert M._load_workspace(a).college_name == "วิทยาลัยชื่อใหม่ ก"
    assert _admin().put(f"/api/colleges/{b}", json={"name": "วิทยาลัยชื่อใหม่ก"}).status_code == 422   # same name once spaces are ignored
    assert c.put(f"/api/colleges/{a}", json={"name": "  "}).status_code == 422


def test_old_single_project_files_migrate_into_a_college(tmp_path, monkeypatch):
    """The layout the previous version left in data/: state.json + sources/. (Also checked once by hand against a data folder written by that version.)"""
    import json
    from app import sources
    c = _admin()
    src = M._load_workspace(_load(c, "small"))
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    (legacy / "state.json").write_text(json.dumps(M._doc_of(src)))
    sources.save(legacy / "sources", src.sources, src.edited)
    store.init(tmp_path / "m.db")
    monkeypatch.setattr(M, "STATE_FILE", legacy / "state.json")
    monkeypatch.setattr(M, "SOURCE_DIR", legacy / "sources")
    try:
        M._migrate_legacy()
        M._migrate_legacy()                                   # a second start changes nothing
        cs = store.list_colleges()
        assert [x["name"] for x in cs] == ["ข้อมูลเดิม"] and cs[0]["summary"]["groups"] == 6
        assert not (legacy / "state.json").exists() and (legacy / "state.json.migrated").exists()
        assert len(store.load_sources(cs[0]["id"])[0]) == len(src.sources)
    finally:
        store.init(os.path.join(os.environ["TT_DATA_DIR"], "timetable.db"))
