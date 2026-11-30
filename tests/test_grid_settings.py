"""The optional settings card: the break periods, the cap of a class per day and the longest block can be changed from the page.
They are written into the data set's own settings table and everything is read again, like a file edit."""
import os
import sys
import tempfile

os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import official  # noqa: E402
from app.main import S, app  # noqa: E402
from test_severity import _mostly_wrong_registrations  # noqa: E402


def _client(files=None):
    c = TestClient(app)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    r = c.post("/api/auto/import", files=[("files", (n, d, "text/csv")) for n, d in (files or official.sample_files())], data={"start": "false"})
    assert r.status_code == 200, r.text
    return c


def test_prep_shows_the_values_and_where_each_came_from():
    c = _client()
    s = c.get("/api/prep").json()["settings"]
    assert s["editable"] and s["break"] == [5] and s["cap"] == 10 and s["block"] == 4 and s["longest_run"] == 7
    assert s["sources"] == {"break": "ค่าตามเอกสาร", "cap": "ค่าตามเอกสาร", "block": "นโยบายของระบบ", "split": "นโยบายของระบบ", "lunch": "นโยบายของระบบ"} and s["split"] is False and s["lunch"] is True


def test_changing_them_writes_a_settings_file_and_reads_everything_again():
    c = _client()
    c.post("/api/assistant/apply", json={"actions": [{"action": "block_time", "days": ["ศุกร์"], "from": 12, "to": 12}]})
    assert S.conditions                                           # something that the change must clear
    r = c.put("/api/settings", json={"break": [6], "cap": 8, "block": 3})
    assert r.status_code == 200, r.text
    s = r.json()["settings"]
    assert (s["break"], s["cap"], s["block"]) == ([6], 8, 3)
    assert s["sources"]["break"].startswith("ไฟล์ตั้งค่า") and "config.csv" in s["sources"]["cap"]
    assert S.conditions == [] and r.json()["clean"] is True       # old conditions belong to the old data; an explicit setting is no "notice"
    assert any(n == "config.csv" for n, _ in S.sources)
    assert S.problem.config.break_after == [6] and S.problem.config.group_max_per_day == 8
    # the file is a real, readable settings file: a second change keeps what the first one said
    r = c.put("/api/settings", json={"cap": "none"})
    assert r.status_code == 200 and (r.json()["settings"]["break"], r.json()["settings"]["cap"], r.json()["settings"]["block"]) == ([6], None, 3)
    # null = back to the document's default
    r = c.put("/api/settings", json={"break": "default", "cap": "default", "block": "default"})
    s = r.json()["settings"]
    assert (s["break"], s["cap"], s["block"]) == ([5], 10, 4) and s["sources"]["break"] == "ค่าตามเอกสาร"


def test_a_break_can_be_said_to_be_absent():
    c = _client()
    s = c.put("/api/settings", json={"break": "none"}).json()["settings"]
    assert s["break"] == []


@pytest.mark.parametrize("body", [{"break": [99]}, {"break": "abc"}, {"cap": 0}, {"cap": "abc"}, {"block": 0}, {"block": 99}, {}])
def test_impossible_values_are_refused_and_nothing_changes(body):
    c = _client()
    before = c.get("/api/prep").json()["settings"]
    r = c.put("/api/settings", json=body)
    assert r.status_code in (400, 422)
    assert c.get("/api/prep").json()["settings"] == before


def test_it_stays_open_while_the_gate_is_stopped_because_it_is_a_way_out():
    c = _client(_mostly_wrong_registrations())
    assert c.get("/api/status").json()["gate"]["stop"]
    assert c.put("/api/settings", json={"cap": 9}).status_code == 200


def test_a_non_competition_data_set_is_read_only():
    c = TestClient(app)
    c.post("/api/login", json={"username": "admin", "password": "admin1234"})
    c.get("/api/auto/sample/small?start=false")
    s = c.get("/api/prep").json()["settings"]
    assert s["editable"] is False
    assert c.put("/api/settings", json={"cap": 9}).status_code == 422


def test_a_break_given_by_a_column_of_the_file_is_reported_as_such():
    import csv, io
    files = dict(official.sample_files())
    rows = list(csv.reader(io.StringIO(files["timeslot.csv"].decode("utf-8-sig"))))
    rows[0].append("ประเภท")
    for r in rows[1:]:
        r.append("พัก" if r[2] == "6" else "")
    b = io.StringIO(); csv.writer(b, lineterminator="\n").writerows(rows)
    files["timeslot.csv"] = b.getvalue().encode("utf-8")
    c = _client(list(files.items()))
    s = c.get("/api/prep").json()["settings"]
    assert s["break"] == [6] and s["break_from_column"] is True
