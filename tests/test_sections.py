"""The "sections" workbook (one .xlsx: timeslots, teachers, ..., sections): read, solve, judged from the file alone."""
import csv
import io

import openpyxl
import pytest

from app import loader, sections
from app.model import Problem
from app.solvers.sections import solve_sections
from app.verify import verify

DAYS = ["จันทร์", "อังคาร", "พุธ", "พฤหัสบดี", "ศุกร์"]


def workbook(**override) -> list:
    """A small invented set: 3 groups, a joint section, a 2+2 section, lunch after period 4, one closed period, one student across groups."""
    sheets = {
        "timeslots": [["day", "day_order", "period", "time", "is_available"]] + [
            [d, i + 1, p, f"{h:02d}:00-{h + 1:02d}:00", 0 if (d, p) == ("พุธ", 8) else 1]
            for i, d in enumerate(DAYS) for p, h in enumerate([8, 9, 10, 11, 13, 14, 15, 16], 1)],
        "teachers": [["teacher_id", "teacher_name", "max_periods_per_day", "max_periods_per_week"], ["T1", "ครูหนึ่ง", 6, 18], ["T2", "ครูสอง", 6, 18]],
        "teacher_unavailability": [["teacher_id", "day", "period"]] + [["T1", "จันทร์", p] for p in range(1, 9)],
        "rooms": [["room_id", "room_name", "room_type", "capacity"], ["H1", "หอ", "hall", 90], ["L1", "ห้อง 1", "lecture", 40], ["C1", "คอม 1", "computer_lab", 40]],
        "subjects": [["subject_id", "subject_name", "theory", "practice", "credits"], ["S-1", "อังกฤษ", 2, 0, 2], ["S-2", "โปรแกรม", 1, 3, 2], ["S-3", "คณิต", 3, 0, 3]],
        "groups": [["group_id", "group_name", "size"], ["A", "ปวส.1/1", 2], ["B", "ปวส.1/2", 2], ["C", "ปวส.2/1", 2]],
        "sections": [["section_id", "subject_id", "teacher_id", "group_ids", "total_students", "periods_per_week", "block_pattern", "required_room_type"],
                     ["X1", "S-1", "T1", "A;B", 4, 2, "2", "hall"], ["X2", "S-2", "T2", "A", 2, 4, "2+2", "computer_lab"],
                     ["X3", "S-3", "T1", "C", 3, 3, "3", "lecture"]],
        "students": [["student_id", "student_name", "group_id"]] + [[f"{g}{n}", f"นักศึกษา{g}{n}", g] for g in "ABC" for n in (1, 2)],
        "extra_enrollments": [["student_id", "section_id"], ["A1", "X3"]],
    }
    sheets.update(override)
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        for r in rows:
            ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return [("sets.xlsx", buf.getvalue())]


def test_read_solve_and_the_result_file_passes_every_rule():
    files = workbook()
    prob, issues = loader.auto_load(files)
    assert prob.source_format == "sections" and not prob.skipped
    assert prob.config.is_break(4) and prob.config.periods == 9   # lunch goes in as a break, so no block can cross it
    res = solve_sections(prob, time_limit=10)
    assert not res.unplaced and verify(prob, res.placements)["ok"]
    out = sections.rows_csv(prob, res.placements)
    items = sections.check(files, out)
    assert [i["n"] for i in items if not i["soft"] and i["status"] != "ok"] == []
    rows = list(csv.DictReader(io.StringIO(out.decode("utf-8-sig"))))
    assert list(rows[0]) == sections.HEADER and len(rows) == 4   # the joint section is one row, the 2+2 one is two
    assert all(1 <= int(r["start_period"]) <= 8 for r in rows)


def test_the_checker_catches_a_planted_fault():
    files = workbook()
    prob, _ = loader.auto_load(files)
    out = sections.rows_csv(prob, solve_sections(prob, time_limit=10).placements).decode("utf-8-sig").splitlines()
    out[1] = "X1,1,จันทร์,4,2,L1"   # teacher away, across lunch, wrong room type
    bad = {i["n"] for i in sections.check(files, "\n".join(out).encode()) if i["status"] == "violate"}
    assert {5, 7, 9} <= bad


def test_bad_values_are_reported_and_the_section_is_left_out_not_guessed():
    head = ["section_id", "subject_id", "teacher_id", "group_ids", "total_students", "periods_per_week", "block_pattern", "required_room_type"]
    files = workbook(sections=[head, ["X1", "S-1", "T9", "A", 2, 2, "2", "hall"], ["X2", "S-2", "T2", "A", 2, 4, "3+3", "computer_lab"],
                               ["X3", "S-3", "T1", "C", 3, 3, "3", "lecture"]], extra_enrollments=[["student_id", "section_id"]])
    prob, _ = loader.auto_load(files)
    assert len(prob.skipped) == 2 and {c.section for c in prob.courses.values()} == {"X3"}
    assert any("T9" in m for m in prob.skipped) and any("3+3" in m for m in prob.skipped)


def test_the_problem_survives_saving_and_loading():
    prob, _ = loader.auto_load(workbook())
    again = Problem.from_dict(prob.to_dict())
    assert again.clashes == prob.clashes and [(u.course_id, u.length) for u in again.units()] == [(u.course_id, u.length) for u in prob.units()]
    assert {c.head for c in again.courses.values()} == {c.head for c in prob.courses.values()}


def test_upload_generate_and_download(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as c:
        c.post("/api/login", json={"username": "admin", "password": "admin1234"})
        r = c.post("/api/auto/import", files=[("files", workbook()[0])])
        assert r.status_code == 200, r.text
        job = r.json()["job_id"]
        for _ in range(200):
            j = c.get(f"/api/jobs/{job}").json()
            if j["status"] != "running":
                break
            import time
            time.sleep(0.2)
        assert j["status"] == "done", j
        assert c.get("/api/status").json()["sections"] is True
        out = c.get("/api/export/sections")
        assert out.status_code == 200 and out.text.lstrip("\ufeff").startswith("section_id,meeting_no,day")
        assert c.get("/api/report").json()["rubric"]["items"][0]["src"] == "sections"


def test_every_offered_manual_move_keeps_every_hard_rule():
    """Closed periods, the two blocks of a section on different days, and the student who attends another group's section."""
    from app import editing
    files = workbook()
    prob, _ = loader.auto_load(files)
    placements = solve_sections(prob, time_limit=10).placements
    offered = 0
    for pl in placements:
        for day, start, room in editing.options_for(prob, placements, pl):
            new, errs = editing.move(prob, placements, pl.course_id, pl.index, day, start, room)
            assert not errs
            items = sections.check(files, sections.rows_csv(prob, new))
            assert [(i["n"], i["detail"]) for i in items if not i["soft"] and i["status"] != "ok"] == []
            offered += 1
    assert offered > 20


def test_the_live_board_gets_the_timetable_and_ends_with_the_result():
    prob, _ = loader.auto_load(workbook())
    seen = []
    res = solve_sections(prob, time_limit=10, show=lambda stage, blocks: seen.append((stage, blocks)))
    assert seen[0][0] == "place" and seen[-1][0] == "final"
    assert {(c, i): (d, s) for c, i, d, s, _n in seen[-1][1]} == {(p.course_id, p.index): (p.day, p.start) for p in res.placements}


@pytest.mark.parametrize("size", ["small", "medium"])
def test_the_built_in_samples_are_clean_and_solvable_in_full(size):
    from app import sections_sample
    files = [(f"{size}.xlsx", sections_sample.workbook(size))]
    prob, _ = loader.auto_load(files)
    assert not prob.skipped and not prob.extra_findings and prob.clashes
    res = solve_sections(prob, time_limit=20)
    assert not res.unplaced
    items = sections.check(files, sections.rows_csv(prob, res.placements))
    assert [i["n"] for i in items if not i["soft"] and i["status"] != "ok"] == []


def test_the_basic_method_is_legal_and_is_shown_next_to_the_result():
    from app.agent import run_agent
    from app.solvers.sections import first_fit
    prob, _ = loader.auto_load(workbook())
    base = first_fit(prob)
    assert verify(prob, base.placements)["conflicts"] == 0
    run = run_agent(prob, "cpsat", 1, 10)
    assert [c["method"] for c in run.comparison] == ["greedy", "cpsat"]
    assert run.comparison[1]["soft"] <= run.comparison[0]["soft"]


def test_a_student_sees_the_extra_section_they_attend():
    from app import views
    prob, _ = loader.auto_load(workbook())     # A1 (group A) also attends X3, group C's section
    placements = solve_sections(prob, time_limit=10).placements
    mine, extra = prob.student_courses("A1")
    assert extra == ["X3"] and "X3" in mine
    shown = lambda g: {c["course_id"] for row in g["cells"] for c in row if c}
    assert "X3" in shown(views.grid(prob, placements, "group", "A", only=mine))
    assert "X3" not in shown(views.grid(prob, placements, "group", "A"))
    assert prob.student_courses("A2")[1] == []
