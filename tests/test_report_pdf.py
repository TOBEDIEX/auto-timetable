"""The college's printed timetable form (teacher and class), filled from the data and from the header settings."""
import os
import shutil
import subprocess
import sys
import tempfile

os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import official, report_pdf, loader  # noqa: E402
from app.agent import run_agent  # noqa: E402
from app.loader import auto_load  # noqa: E402
from test_joint_paper import paper_files  # noqa: E402

META = {"college": "วิทยาลัยตัวอย่าง", "term": "2", "year": "2569", "date_from": "19/10/2569", "date_to": "20/02/2570", "sign2_name": "นายตัวอย่าง ทดสอบ"}
HAVE_TEXT = shutil.which("pdftotext") is not None


def _text(pdf: bytes) -> str:
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
        f.write(pdf)
    return subprocess.run(["pdftotext", "-layout", f.name, "-"], capture_output=True, text=True).stdout


@pytest.fixture(scope="module")
def run():
    prob = auto_load(paper_files())[0]
    prob.teachers["T02"].qualification = "ครุศาสตรมหาบัณฑิต"
    r = run_agent(prob, "cpsat", 1, 6, quick=True)
    return prob, r


def test_subject_hours_credit_and_special_columns_are_read_from_the_files():
    prob = auto_load(official.sample_files())[0]
    c = next(iter(prob.courses.values()))
    assert (c.theory, c.practice, c.credit) != (None, None, None) and c.periods == (c.theory or 0) + (c.practice or 0)
    files = dict(official.sample_files())
    import csv, io
    rows = list(csv.reader(io.StringIO(files["teacher.csv"].decode("utf-8-sig"))))
    rows[0] += ["วุฒิการศึกษา", "หน้าที่พิเศษ"]
    rows[1] += ["ค.ม.", "หัวหน้างานวิชาการ"]
    b = io.StringIO(); csv.writer(b, lineterminator="\n").writerows(rows)
    files["teacher.csv"] = b.getvalue().encode("utf-8")
    files["config.csv"] = "ชื่อสถานศึกษา,วิทยาลัยทดสอบ\nภาคเรียน,2\nปีการศึกษา,2569\nผู้ลงนาม4,นายผู้อำนวยการ\n".encode("utf-8")
    prob = auto_load(list(files.items()))[0]
    t = next(iter(prob.teachers.values()))
    assert (t.qualification, t.duty) == ("ค.ม.", "หัวหน้างานวิชาการ")
    assert prob.meta == {"college": "วิทยาลัยทดสอบ", "term": "2", "year": "2569", "sign4_name": "นายผู้อำนวยการ"}


def test_the_form_survives_a_save_and_load():
    from app.model import Problem
    prob = auto_load(paper_files())[0]
    prob.meta = dict(META)
    prob.teachers["T02"].duty = "x"
    back = Problem.from_dict(prob.to_dict())
    assert back.meta == META and back.teachers["T02"].duty == "x"
    c = next(iter(back.courses.values()))
    assert c.credit is not None


def test_subject_rows_one_per_code_with_hours_not_summed_over_classes(run):
    prob, r = run
    subs = report_pdf.subjects_of(prob, r.placements, "teacher", "T02")
    codes = [s["code"] for s in subs]
    assert len(codes) == len(set(codes)) and subs
    for s in subs:
        assert s["hrs"] == s["th"] + s["pr"]
    grp = report_pdf.subjects_of(prob, r.placements, "group", "G1")
    assert len(grp) == sum(1 for c in prob.courses.values() if c.group_id == "G1")


@pytest.mark.parametrize("view,ent", [("teacher", "T02"), ("group", "G1"), ("room", "R1")])
def test_each_form_builds(run, view, ent):
    prob, r = run
    pdf = report_pdf.build(prob, r.placements, view, ent, META)
    assert pdf.startswith(b"%PDF") and len(pdf) > 5000


@pytest.mark.skipif(not HAVE_TEXT, reason="pdftotext not installed")
def test_teacher_form_text(run):
    prob, r = run
    t = _text(report_pdf.build(prob, r.placements, "teacher", "T02", META))
    for want in ("วิทยาลัยตัวอย่าง", "ตารางสอนรายบุคคล", "ตารางที่ 1 วันที่ 19/10/2569 - 20/02/2570", "ครูผู้สอน", "ครูเมธา", "วุฒิการศึกษา", "ครุศาสตรมหาบัณฑิต",
                 "แผนกวิชา", "คอมพิวเตอร์", "รหัสวิชา", "ชื่อวิชา", "ระดับ", "จำนวนชั่วโมง", "ลงชื่อ", "นายตัวอย่าง ทดสอบ", "ผู้อำนวยการวิทยาลัย", "ก่อนคาบแรก", "วัน/คาบ/เวลา"):
        assert want in t, want
    # the total of the hours-by-level table is the real number of periods this teacher teaches to ปวช. classes
    mine = sum(c.periods for c in prob.courses.values() if c.teacher_id == "T02")
    assert str(mine) in t


@pytest.mark.skipif(not HAVE_TEXT, reason="pdftotext not installed")
def test_class_form_text_and_totals(run):
    prob, r = run
    t = _text(report_pdf.build(prob, r.placements, "group", "G1", META))
    for want in ("ตารางเรียนนักเรียน นักศึกษา", "รหัสกลุ่มเรียน", "G1", "กลุ่มเรียน", "ปวช.1/1", "ครูที่ปรึกษา", "ครูอภิชาต", "จำนวน นร.-นศ.", "18 คน", "รวม", "วันจันทร์"):
        assert want in t, want


@pytest.mark.skipif(not HAVE_TEXT, reason="pdftotext not installed")
def test_a_value_the_data_does_not_give_is_left_empty_not_invented(run):
    prob, r = run
    t = _text(report_pdf.build(prob, r.placements, "teacher", "T01", {}))
    assert "วิทยาลัย" not in t.split("ตารางสอนรายบุคคล")[0]            # no college name made up
    assert "(                                    )" in t or "(" in t


def test_api_header_settings_and_both_styles():
    from app.main import app
    c = TestClient(app)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    c.get("/api/auto/sample/small?start=true&quality=fast")
    import time
    for _ in range(80):
        if c.get("/api/status").json()["has_schedule"]:
            break
        time.sleep(0.5)
    r = c.put("/api/report/meta", json={"college": "วิทยาลัยทดสอบ", "term": "1", "bogus": "x", "sign1_name": "นายหนึ่ง"})
    assert r.status_code == 200 and r.json()["meta"] == {"college": "วิทยาลัยทดสอบ", "term": "1", "year": "2569", "sign1_name": "นายหนึ่ง"}   # the year is the fixed default (semester 2 of 2569) until someone says otherwise
    assert c.get("/api/report/meta").json()["meta"]["college"] == "วิทยาลัยทดสอบ"
    form = c.get("/api/export/pdf?view=teacher")
    simple = c.get("/api/export/pdf?view=teacher&style=simple")
    assert form.status_code == simple.status_code == 200 and form.content.startswith(b"%PDF") and form.content != simple.content
    assert c.put("/api/report/meta", json={"college": ""}).json()["meta"].get("college") is None       # empty = remove
    # a logo must really be an image
    assert c.post("/api/report/logo", files={"file": ("x.png", b"not an image", "image/png")}).status_code == 422
    png = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360f8cfc0f01f0005000201a5f645400000000049454e44ae426082")
    assert c.post("/api/report/logo", files={"file": ("x.png", png, "image/png")}).status_code == 200
    assert c.get("/api/export/pdf?view=group").content.startswith(b"%PDF")
    assert c.get("/api/report/meta").json()["logo"] == "custom"
    assert c.delete("/api/report/logo").json() == {"logo": "default"}      # removing the uploaded logo brings back the default one
    assert c.get("/api/report/meta").json()["logo"] == "default"
    tc = TestClient(app)
    assert tc.post("/api/login", json={"username": "teacher", "password": "teacher1234"}).status_code == 200
    assert tc.put("/api/report/meta", json={"college": "x"}).status_code == 403 and tc.get("/api/export/pdf?view=teacher").status_code == 200


# ---------------------------------------------------------------- the spreadsheet version (same form, the college's own cell layout)
def _wb(run, view, ent, meta=META):
    import io
    import openpyxl
    from app import report_xlsx
    prob, r = run
    return openpyxl.load_workbook(io.BytesIO(report_xlsx.build(prob, r.placements, view, ent, meta)))


def _at(ws, r, c):
    return ws.cell(row=r + 1, column=c + 1).value


def test_teacher_sheet_has_the_cells_of_the_colleges_sheet_in_the_same_places(run):
    ws = _wb(run, "teacher", "T02").active
    assert ws.title == "เมธา"                                                      # the sheet is named by the teacher's first name
    assert _at(ws, 0, 3) == "วิทยาลัยตัวอย่าง" and _at(ws, 2, 3) == "ตารางสอนรายบุคคล" and _at(ws, 3, 3).startswith("ตารางที่ 1 วันที่ 19/10/2569")
    assert (_at(ws, 5, 0), _at(ws, 5, 4), _at(ws, 5, 5), _at(ws, 5, 9)) == ("ภาคเรียน", "2", "ปีการศึกษา", "2569")
    assert [_at(ws, r, 0) for r in (6, 7, 8, 9)] == ["ครูผู้สอน", "วุฒิการศึกษา", "แผนกวิชา", "หน้าที่พิเศษ"] and _at(ws, 6, 4) == "ครูเมธา"
    assert [_at(ws, 0, c) for c in (18, 22, 32, 33, 34, 35, 36, 40, 50, 51, 52, 53)] == ["รหัสวิชา", "ชื่อวิชา", "ท", "ป", "น", "ช", "รหัสวิชา", "ชื่อวิชา", "ท", "ป", "น", "ช"]
    assert [_at(ws, 5, c) for c in (36, 42, 46, 50)] == ["ระดับ", "ใน", "นอก", "จำนวนชั่วโมง"] and _at(ws, 9, 36) == "รวม"
    assert _at(ws, 11, 0) == "วัน/คาบ/เวลา" and _at(ws, 11, 3) == "ก่อนคาบแรก"
    assert [_at(ws, 11, 6 + 4 * p) for p in range(12)] == list(range(1, 13))                   # period p starts at column 6 + 4(p-1)
    assert _at(ws, 12, 6) == "08:00-09:00" and _at(ws, 12, 50) == "19:00-20:00"
    assert [_at(ws, 13 + 4 * d, 0) for d in range(5)] == ["วันจันทร์", "วันอังคาร", "วันพุธ", "วันพฤหัสบดี", "วันศุกร์"]
    assert all(_at(ws, 13 + 4 * d, 22) == "พัก" for d in range(5))                           # period 5 is the break
    assert _at(ws, 36, 1).startswith("ลงชื่อ") and _at(ws, 38, 40) == "ผู้อำนวยการวิทยาลัย"
    assert "A1:A1" not in {str(m) for m in ws.merged_cells.ranges}
    assert ws.page_setup.orientation == "landscape"


def test_a_block_of_two_periods_is_one_merged_cell_with_code_class_and_room(run):
    prob, r = run
    ws = _wb(run, "teacher", "T02").active
    pl = next(p for p in r.placements if prob.courses[p.course_id].teacher_id == "T02" and p.length > 1)
    row, col = 13 + 4 * pl.day, 6 + 4 * pl.start
    c = prob.courses[pl.course_id]
    assert _at(ws, row, col) == (c.code or c.id) and _at(ws, row + 1, col) == prob.groups[c.group_id].name and _at(ws, row + 3, col) == f"[{prob.rooms[pl.room_id].name}]"
    merged = {str(m) for m in ws.merged_cells.ranges}
    from openpyxl.utils import get_column_letter as L
    assert f"{L(col + 1)}{row + 1}:{L(col + 4 * pl.length)}{row + 1}" in merged           # the code row spans the whole block


def test_class_sheet_total_and_cells_show_the_teacher(run):
    prob, r = run
    ws = _wb(run, "group", "G1").active
    assert _at(ws, 2, 3) == "ตารางเรียนนักเรียน นักศึกษา" and _at(ws, 6, 0) == "กลุ่มเรียน" and _at(ws, 7, 0) == "ครูที่ปรึกษา" and _at(ws, 8, 0) == "จำนวน นร.-นศ."
    assert _at(ws, 9, 35) == "รวม" and _at(ws, 9, 52) == 34                                # the class sheet starts one column earlier and totals in the second table
    pl = next(p for p in r.placements if prob.courses[p.course_id].group_id == "G1")
    c = prob.courses[pl.course_id]
    assert _at(ws, 14 + 4 * pl.day, 5 + 4 * pl.start) == prob.teachers[c.teacher_id].name


def test_one_sheet_per_entity_with_unique_valid_names(run):
    prob, r = run
    names = _wb(run, "teacher", None).sheetnames
    assert len(names) == len(prob.teachers) == len(set(n.lower() for n in names)) and all(len(n) <= 31 for n in names)
    prob2 = auto_load(paper_files())[0]
    for g in prob2.groups.values():
        g.name = "ปวส.2/1 [ทดสอบ]: ชื่อยาวมากมายเกินสามสิบตัวอักษรแน่นอนครับ"
    from app import report_xlsx
    wb = __import__("openpyxl").load_workbook(__import__("io").BytesIO(report_xlsx.build(prob2, r.placements, "group", None, META)))
    assert len(wb.sheetnames) == 3 and all(len(n) <= 31 and not set("[]:/\\?*") & set(n) for n in wb.sheetnames)


def test_api_serves_the_spreadsheet_form():
    from app.main import app
    c = TestClient(app)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    c.get("/api/auto/sample/small?start=true&quality=fast")
    import time
    for _ in range(80):
        if c.get("/api/status").json()["has_schedule"]:
            break
        time.sleep(0.5)
    form = c.get("/api/export/xlsx?style=form&view=teacher")
    flat = c.get("/api/export/xlsx")
    assert form.status_code == flat.status_code == 200 and form.content[:2] == b"PK" and form.content != flat.content
    assert c.get("/api/export/xlsx?style=form&view=nope").status_code == 400


# ---------------------------------------------------------------- the default logo (the vocational education commission's seal), replaceable
def test_the_default_logo_is_shipped_and_is_a_real_transparent_png():
    from PIL import Image
    from app.main import DEFAULT_LOGO
    im = Image.open(DEFAULT_LOGO)
    assert im.format == "PNG" and im.mode == "RGBA" and im.size[0] == im.size[1] >= 256
    assert im.getpixel((2, 2))[3] == 0                         # the corners are transparent: it sits on the form without a black box


def test_pdf_and_sheet_draw_the_logo_when_given(run):
    import io
    import openpyxl
    from app import report_xlsx
    from app.main import DEFAULT_LOGO
    prob, r = run
    without = report_pdf.build(prob, r.placements, "teacher", "T02", META)
    with_logo = report_pdf.build(prob, r.placements, "teacher", "T02", META, str(DEFAULT_LOGO))
    assert len(with_logo) > len(without) + 20000               # the image is embedded in the file
    ws = openpyxl.load_workbook(io.BytesIO(report_xlsx.build(prob, r.placements, "teacher", "T02", META, str(DEFAULT_LOGO)))).active
    assert len(ws._images) == 1
    ws = openpyxl.load_workbook(io.BytesIO(report_xlsx.build(prob, r.placements, "teacher", "T02", META))).active
    assert len(ws._images) == 0


def test_exports_use_the_default_logo_until_one_is_uploaded():
    import io
    import time
    import openpyxl
    from app.main import app
    c = TestClient(app)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    c.delete("/api/report/logo")
    c.get("/api/auto/sample/small?start=true&quality=fast")
    for _ in range(80):
        if c.get("/api/status").json()["has_schedule"]:
            break
        time.sleep(0.5)
    assert c.get("/api/report/meta").json()["logo"] == "default"
    wb = openpyxl.load_workbook(io.BytesIO(c.get("/api/export/xlsx?style=form&view=teacher&id=T001").content))
    assert len(wb.active._images) == 1                          # no upload needed: the default is already on the sheet
    default_pdf = c.get("/api/export/pdf?view=teacher").content
    png = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360f8cfc0f01f0005000201a5f645400000000049454e44ae426082")
    assert c.post("/api/report/logo", files={"file": ("x.png", png, "image/png")}).status_code == 200
    assert c.get("/api/report/meta").json()["logo"] == "custom"
    assert len(c.get("/api/export/pdf?view=teacher").content) < len(default_pdf) - 20000     # the small uploaded logo replaced the big default
    assert c.delete("/api/report/logo").json() == {"logo": "default"}
