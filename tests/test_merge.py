"""Adding data to a college that already has some: rows match by key, repeats change nothing, differences are asked about."""
import os
import sys
import tempfile

os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import pytest
from fastapi.testclient import TestClient

from app import main as M
from app import merge, official


def _base():
    return dict(official.sample_files())


def _csv(rows):
    return ("\r\n".join(",".join(r) for r in rows) + "\r\n").encode()


def test_same_files_twice_change_nothing():
    old = list(_base().items())
    res = merge.merge_files(old, old)
    assert not res["changed"] and not res["needs_choice"]
    assert all(r["added"] == 0 and r["conflicts"] == 0 for r in res["report"])


def test_new_rows_are_added_and_old_rows_kept():
    files = _base()
    teacher = files["teacher.csv"].decode("utf-8-sig").splitlines()
    new = [("teacher.csv", _csv([teacher[0].split(","), ["T-NEW1", "ครูใหม่"], teacher[1].split(",")]))]
    res = merge.merge_files(list(files.items()), new)
    assert res["changed"] and res["report"][0]["added"] == 1 and res["report"][0]["same"] == 1
    merged = dict(res["files"])["teacher.csv"].decode("utf-8-sig")
    assert "T-NEW1" in merged and teacher[-1] in merged and len(merged.splitlines()) == len(teacher) + 1


def test_conflict_needs_a_choice_and_changes_nothing_until_then():
    files = _base()
    rows = files["teacher.csv"].decode("utf-8-sig").splitlines()
    first = rows[1].split(",")
    changed = [rows[0].split(","), [first[0], "ชื่อที่ต่างออกไป"] + first[2:]]
    new = [("teacher.csv", _csv(changed))]
    res = merge.merge_files(list(files.items()), new)
    assert res["needs_choice"] and res["files"] == list(files.items()) and res["conflicts"][0]["key"] == first[0]
    keep = dict(merge.merge_files(list(files.items()), new, "old")["files"])["teacher.csv"].decode("utf-8-sig")
    take = dict(merge.merge_files(list(files.items()), new, "new")["files"])["teacher.csv"].decode("utf-8-sig")
    lines = lambda t: t.splitlines()
    assert f"{first[0]},{first[1]}" in lines(keep) and "ชื่อที่ต่างออกไป" not in keep
    assert f"{first[0]},ชื่อที่ต่างออกไป" in lines(take) and f"{first[0]},{first[1]}" not in lines(take)


def test_an_empty_cell_is_filled_not_a_conflict():
    files = _base()
    g = files["student_group.csv"].decode("utf-8-sig").splitlines()
    head = g[0].split(",")
    assert "advisor" in head
    row = g[1].split(",")
    old = dict(files)
    old["student_group.csv"] = _csv([head, row[:-1] + [""]] + [r.split(",") for r in g[2:]])
    new = [("student_group.csv", _csv([head, row[:-1] + ["ครูที่ปรึกษา"]]))]
    res = merge.merge_files(list(old.items()), new)
    assert not res["needs_choice"] and res["report"][0]["filled"] == 1
    assert "ครูที่ปรึกษา" in dict(res["files"])["student_group.csv"].decode("utf-8-sig")


def test_a_table_the_college_did_not_have_is_added_whole():
    files = {k: v for k, v in _base().items() if k != "room.csv"}
    res = merge.merge_files(list(files.items()), [("room.csv", _base()["room.csv"])])
    assert res["changed"] and res["report"][0]["new_file"] and "room.csv" in dict(res["files"])


def test_college_with_other_format_or_excel_upload_cannot_be_merged():
    with pytest.raises(merge.MergeError):
        merge.merge_files([("x.csv", b"id,subject,teacher,group,periods\nC1,Math,T1,G1,3\n")], [("y.csv", b"a,b\n1,2\n")])
    with pytest.raises(merge.MergeError):
        merge.merge_files(list(_base().items()), [("data.xlsx", b"PK")])


def _admin():
    c = TestClient(M.app)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    return c


def _upload(c, files, **kw):
    hdr = kw.pop("headers", None)
    return c.post("/api/auto/import", files=[("files", (n, d, "text/csv")) for n, d in files], data={"start": "false", **kw}, headers=hdr)


def test_append_through_the_api():
    c = _admin()
    base = _base()
    r = _upload(c, list(base.items()))
    cid = r.headers["x-college"]
    h = {"X-College": cid}
    groups = r.json()["summary"]["groups"]
    # the same files again: nothing changes, the college keeps its conditions / timetable
    again = _upload(c, list(base.items()), append="true", headers=h)
    assert again.status_code == 200 and again.json().get("unchanged") is True
    # a new group is added
    g = base["student_group.csv"].decode("utf-8-sig").splitlines()
    head = g[0].split(",")
    new_row = g[1].split(",")
    new_row[0], new_row[1] = "G-NEW", "ห้องใหม่"
    reg = base["register.csv"].decode("utf-8-sig").splitlines()
    rr = reg[1].split(",")
    add = [("student_group.csv", _csv([head, new_row])), ("register.csv", _csv([reg[0].split(","), ["G-NEW", rr[1]]]))]
    ok = _upload(c, add, append="true", headers=h)
    assert ok.status_code == 200, ok.text
    assert ok.json()["summary"]["groups"] == groups + 1
    assert M.store.get(int(cid))["summary"]["groups"] == groups + 1
    # a conflict is asked about first, and nothing happens until the page answers
    clash = [("student_group.csv", _csv([head, ["G-NEW", "ชื่ออื่น"] + new_row[2:]]))]
    ask = _upload(c, clash, append="true", headers=h)
    assert ask.json()["needs_choice"] is True and ask.json()["appended"]["conflict_count"] == 1
    assert [x for x in c.get("/api/problem", headers=h).json()["data"]["groups"] if x["id"] == "G-NEW"][0]["name"] == "ห้องใหม่"
    done = _upload(c, clash, append="true", on_conflict="new", headers=h)
    assert done.status_code == 200
    assert [x for x in c.get("/api/problem", headers=h).json()["data"]["groups"] if x["id"] == "G-NEW"][0]["name"] == "ชื่ออื่น"


def test_append_to_a_college_with_no_data_or_a_bad_file_leaves_things_alone():
    c = _admin()
    base = _base()
    cid = _upload(c, list(base.items())).headers["x-college"]
    h = {"X-College": cid}
    before = c.get("/api/problem", headers=h).json()["summary"]
    bad = _upload(c, [("data.xlsx", b"PK\x03\x04junk")], append="true", headers=h)
    assert bad.status_code == 422
    assert c.get("/api/problem", headers=h).json()["summary"] == before
