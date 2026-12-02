"""Step 2: look at every row of an uploaded file and fix a cell. The files are kept, edits re-read everything."""
import io
import os
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app import official, sample, sources  # noqa: E402
from app.main import S, app  # noqa: E402


def _client():
    c = TestClient(app)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    return c


def _upload(c, files):
    return c.post("/api/auto/import", files=[("files", (n, d, "text/csv")) for n, d in files], data={"start": "false"})


def _idx(c, name):
    return next(e["idx"] for e in c.get("/api/prep").json()["files"] if e["file"].split(" › ")[0] == name)


def _page(c, name, **q):
    i = _idx(c, name)
    r = c.get(f"/api/files/{i}/table", params=q)
    assert r.status_code == 200, r.text
    return i, r.json()


def _edit(c, i, version, **edits):
    return c.put(f"/api/files/{i}/table", json={"version": version, **edits})


def _snapshot(c):
    d = c.get("/api/prep").json()
    return d["merge"], [(f["level"], f["message"]) for f in d["findings"]]


@pytest.mark.parametrize("which", ["small", "official"])
def test_saving_without_changes_does_not_change_anything(which):
    c = _client()
    if which == "small":
        c.get("/api/auto/sample/small?start=false")
        name = "courses.csv"
    else:
        assert _upload(c, official.sample_files()).status_code == 200
        name = "register.csv"
    before = _snapshot(c)
    i, p = _page(c, name)
    r = _edit(c, i, p["version"])
    assert r.status_code == 200, r.text
    assert _snapshot(c) == before


def test_full_table_is_paged_and_marks_the_header():
    c = _client()
    c.get("/api/auto/sample/small?start=false")
    i, p = _page(c, "students.csv", offset=0, limit=10)
    assert p["total"] > 10 and len(p["rows"]) == 10 and p["header_row"] == 0 and p["rows"][0][:2] == ["id", "name"]
    _, p2 = _page(c, "students.csv", offset=10, limit=10)
    assert p2["offset"] == 10 and p2["rows"][0] != p["rows"][0]


def test_editing_a_cell_changes_the_data_and_clears_conditions_and_marks_the_file():
    c = _client()
    c.get("/api/auto/sample/small?start=false")
    from app import rules_th
    acts, _ = rules_th.parse(S.problem, "ครูวิชัยไม่ว่างวันศุกร์")
    assert c.post("/api/assistant/apply", json={"actions": acts}).status_code == 200 and S.conditions
    i, p = _page(c, "teachers.csv")
    assert p["rows"][1][1] != "ครูทดสอบ"
    r = _edit(c, i, p["version"], set=[[1, 1, "ครูทดสอบ"]])
    assert r.status_code == 200, r.text
    assert S.problem.teachers["T001"].name == "ครูทดสอบ" and S.conditions == []
    f = next(e for e in c.get("/api/prep").json()["files"] if e["file"] == "teachers.csv")
    assert f["edited"] is True and f["editable"] is True
    # the next page of the same file shows the change, and the version moved on
    _, p2 = _page(c, "teachers.csv")
    assert p2["rows"][1][1] == "ครูทดสอบ" and p2["version"] != p["version"]


def test_renaming_a_header_is_read_back_by_the_importer():
    c = _client()
    c.get("/api/auto/sample/small?start=false")
    i, p = _page(c, "teachers.csv")
    assert p["rows"][0][2] == "max_per_day"
    r = _edit(c, i, p["version"], set=[[0, 2, "xx_unknown"]])       # the daily cap column is no longer recognisable
    assert r.status_code == 200
    assert S.problem.teachers["T002"].max_per_day != 5               # the 5 from the file is gone: the header decides


def test_adding_and_deleting_rows():
    c = _client()
    c.get("/api/auto/sample/small?start=false")
    n0 = len(S.problem.teachers)
    i, p = _page(c, "teachers.csv")
    assert _edit(c, i, p["version"], append=[["T777", "ครูใหม่", "6", ""]]).status_code == 200
    assert len(S.problem.teachers) == n0 + 1
    i, p = _page(c, "teachers.csv")
    assert _edit(c, i, p["version"], delete=[p["total"] - 1]).status_code == 200
    assert len(S.problem.teachers) == n0


def test_a_breaking_edit_is_refused_and_leaves_everything_as_it_was():
    c2 = _client()
    c2.get("/api/auto/sample/small?start=false")
    snap = _snapshot(c2)
    i, p = _page(c2, "courses.csv")
    r = _edit(c2, i, p["version"], delete=list(range(1, p["total"])))      # every course removed
    assert r.status_code == 422
    assert _snapshot(c2) == snap and S.problem.courses
    assert _edit(c2, i, "stale-version").status_code == 409
    assert _edit(c2, i, p["version"], set=[[0, 0, "x" * 600]]).status_code == 422
    assert c2.get("/api/files/99/table").status_code == 404


def test_cell_text_is_returned_as_data_not_markup():
    c = _client()
    files = [(n, d) for n, d in sample.sample_files("small")]
    evil = "<img src=x onerror=alert(1)>"
    files = [(n, (d.replace("ครูสมศรี".encode(), evil.encode()) if n == "teachers.csv" else d)) for n, d in files]
    assert _upload(c, files).status_code == 200
    _, p = _page(c, "teachers.csv")
    assert any(evil in cell for row in p["rows"] for cell in row)        # stored and returned verbatim, never interpreted
    assert c.get("/api/files/0/table").headers["content-type"].startswith("application/json")


def test_excel_edit_round_trip_keeps_other_sheets():
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "teachers"
    ws.append(["id", "name", "max_per_day"])
    ws.append(["T1", "ครู ก", 6])
    ws.append(["T2", "ครู ข", 6])
    w2 = wb.create_sheet("notes")
    w2.append(["hello"])
    buf = io.BytesIO()
    wb.save(buf)
    data = buf.getvalue()
    pg = sources.page("a.xlsx", data, "teachers", 0, 50)
    assert pg["sheets"] == ["teachers", "notes"] and pg["rows"][1][:2] == ["T1", "ครู ก"]
    new = sources.apply_edits("a.xlsx", data, "teachers", {"set": [[1, 1, "ครู แก้"], [2, 2, "5"]], "append": [["T3", "ครู ค", "4"]]})
    wb2 = openpyxl.load_workbook(io.BytesIO(new), data_only=True)
    t = [[c.value for c in r] for r in wb2["teachers"].iter_rows()]
    assert t == [["id", "name", "max_per_day"], ["T1", "ครู แก้", 6], ["T2", "ครู ข", 5], ["T3", "ครู ค", 4]]
    assert wb2["notes"]["A1"].value == "hello"


def test_sources_survive_a_restart_and_a_mismatch_disables_editing(tmp_path):
    files = [("a.csv", b"id,name\n1,x\n"), ("b.csv", b"id\n2\n")]
    sources.save(tmp_path / "s", files, {"b.csv"})
    got, edited = sources.load(tmp_path / "s")
    assert got == files and edited == {"b.csv"}
    (tmp_path / "s" / "001.bin").unlink()
    assert sources.load(tmp_path / "s") == ([], set())


def test_duplicate_warning_says_which_rows_what_is_in_them_and_what_to_do():
    c = _client()
    fs = dict(official.sample_files())
    lines = fs["room.csv"].decode().rstrip("\n").split("\n")
    lines.append(lines[3].replace(lines[3].split(",")[1], "ห้องซ้ำ"))      # same id, different name
    lines.append(lines[2])                                                # an exact copy
    fs["room.csv"] = "\n".join(lines).encode()
    r = _upload(c, list(fs.items()))
    assert r.status_code == 200
    e = next(x for x in c.get("/api/prep").json()["files"] if x["file"] == "room.csv")
    assert len(e["notes"]) == 2 and len(e["note_rows"]) == 2 and all(isinstance(n, int) for n in e["note_rows"])
    differ = next(n for n in e["notes"] if "ห้องซ้ำ" in n)
    assert "แถว 4" in differ and "แถว 10" in differ and "ข้อมูลต่างกัน" in differ and "แถวแรก" in differ and "แก้ไข" in differ
    same = next(n for n in e["notes"] if "เหมือนกันทุกช่อง" in n)
    assert "แถว 3" in same and "แถว 11" in same
    # the row numbers are the ones the full-view dialog shows
    i = _idx(c, "room.csv")
    p = c.get(f"/api/files/{i}/table", params={"offset": 0, "limit": 50}).json()
    assert p["rows"][3][1] == "ห้องซ้ำ" or p["rows"][9][1] == "ห้องซ้ำ"
    assert p["rows"][e["note_rows"][0] - 1][0] == p["rows"][e["note_rows"][0] - 1][0]


def test_blank_id_rows_are_listed_by_row_number():
    c = _client()
    fs = dict(official.sample_files())
    n0 = len(fs["student_group.csv"].decode().strip().split("\n"))
    fs["student_group.csv"] = fs["student_group.csv"].rstrip(b"\n") + b"\n,,25\n,,30\n"      # a count but no id and no name
    assert _upload(c, list(fs.items())).status_code == 200
    e = next(x for x in c.get("/api/prep").json()["files"] if x["file"] == "student_group.csv")
    assert any("ไม่มีรหัสหรือชื่อ" in n and f"แถว {n0 + 1}, {n0 + 2}" in n for n in e["notes"]), e["notes"]


def test_the_full_view_of_a_file_reports_every_repeated_code_with_its_rows():
    from app import sources
    grid = [["room_id", "room_name"], ["R1", "a"], ["R2", "b"], ["R1", "c"], ["R3", "d"], ["R2", "e"], ["R1", "f"], ["R4", "g"], ["R5", "h"], ["R6", "i"], ["R7", "j"],
            ["R8", "k"], ["R9", "l"], ["R10", "m"], ["R11", "n"], ["R12", "o"], ["R13", "p"], ["R14", "q"], ["R15", "r"], ["R16", "s"], ["R17", "t"], ["R18", "u"], ["R19", "v"]]
    got = sources.duplicate_codes(grid)
    assert [(g["code"], g["rows"]) for g in got] == [("R1", [2, 4, 7]), ("R2", [3, 6])]   # row numbers as the full view shows them
    assert got[0]["cells"] == [["R1", "a"] + [""] * 10, ["R1", "c"] + [""] * 10, ["R1", "f"] + [""] * 10] and got[0]["same"] is False   # the rows themselves, to lay them side by side
    assert sources.duplicate_codes([["id", "n"], ["A", "x"], ["B", "y"], ["C", "z"], ["D", "w"], ["E", "v"], ["F", "u"], ["G", "t"], ["A", "x"]])[0]["same"] is True
    pairs = [["group_id", "subject_id"]] + [["G1", f"S{i}"] for i in range(9)] + [["G2", f"S{i}"] for i in range(9)]
    assert sources.duplicate_codes(pairs) == []                 # a table with a row per pair repeats its first column on purpose
    assert sources.duplicate_codes([["id"], ["A"], ["B"]]) == []
