"""Real files are messier than our templates: titles above headers, Excel float ids,
names instead of ids, missing master sheets, Thai-Windows encoding, odd headers."""
import io, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import openpyxl
from app.loader import load_files, load_files_ex, build_problem, read_files
from app.validator import validate, has_errors


def xlsx(sheets):
    wb = openpyxl.Workbook(); wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        for r in rows: ws.append(r)
    b = io.BytesIO(); wb.save(b); return b.getvalue()


def test_title_rows_float_ids_and_names():
    data = xlsx({
        "ข้อมูลครู": [["ตารางข้อมูลครู ปีการศึกษา 2568"], [], ["รหัสครู", "ชื่อ-สกุล", "ชั่วโมงสอนสูงสุด/วัน"], [1001.0, "ครูสมชาย", 6], [1002.0, "ครูสมหญิง", 5]],
        "ห้องเรียน": [["รหัสห้อง", "ชื่อห้อง", "ความจุ (คน)", "ประเภทห้อง"], ["R1", "201", 40, "ทั่วไป"], ["L1", "LAB1", 40, "แล็บ"]],
        "กลุ่มเรียน": [["รหัสกลุ่ม", "ชื่อกลุ่ม", "จำนวนนักเรียน"], ["G1", "ปวส.1/1", 30]],
        "รายวิชา": [["รหัสวิชา", "ชื่อวิชา", "กลุ่มเรียน", "ครูผู้สอน", "คาบต่อสัปดาห์", "ประเภทห้อง", "คาบติดกัน"],
                    ["C1", "โปรแกรม", "ปวส.1/1", "ครูสมชาย", 4, "แล็บ", 2],      # names, not ids
                    ["C2", "คณิต", "G1", 1002.0, 3, "ทั่วไป", 1]],               # float teacher id
    })
    prob, iss = load_files([("data.xlsx", data)])
    assert set(prob.teachers) == {"1001", "1002"}
    assert prob.courses["C1"].teacher_id == "1001" and prob.courses["C1"].group_id == "G1"
    assert prob.courses["C2"].teacher_id == "1002"
    assert not has_errors(iss + validate(prob)), [i.message for i in iss + validate(prob)]
    assert any("แปลงชื่อ" in i.message for i in iss)
    # row numbers refer to the real sheet rows (title rows above header)
    assert prob.teachers["1001"].row == 4


def test_missing_teacher_and_group_sheets_are_derived():
    csvs = [("rooms.csv", b"id,capacity,type\nR1,40,x\n"),
            ("courses.csv", "id,group_id,teacher_id,periods,room_type\nC1,A,T,3,x\n".encode())]
    prob, iss = load_files(csvs)
    assert "T" in prob.teachers and "A" in prob.groups
    assert sum(1 for i in iss if i.level == "warn") >= 2 and not has_errors(iss + validate(prob))


def test_cp874_csv_and_semicolon():
    th = "id;name;capacity;type\nR1;ห้อง 1;40;ทั่วไป\n".encode("cp874")
    raw, cfg, iss = read_files([("rooms.csv", th)])
    assert raw["rooms"][2][0][1] == "ห้อง 1"
    prob, _, _ = build_problem(raw, cfg)
    assert prob.rooms["R1"].capacity == 40


def test_sheet_detected_by_header_when_name_is_useless():
    data = xlsx({"Sheet1": [["รหัสห้อง", "ความจุ", "ประเภทห้อง"], ["R1", 40, "ทั่วไป"]],
                 "Sheet2": [["id", "name", "size"], ["G1", "g", 20]]})
    prob, iss = load_files([("x.xlsx", data)])
    assert "R1" in prob.rooms and "G1" in prob.groups


def test_manual_mapping_for_unknown_headers():
    csvs = [("teachers.csv", b"id,name\nT1,a\n"), ("rooms.csv", b"id,capacity\nR1,40\n"), ("groups.csv", b"id,size\nG1,30\n"),
            ("courses.csv", "code,subj,cls,lecturer,hrs\nC1,x,G1,T1,3\n".encode())]
    prob, iss, raw, cfg, unmapped = load_files_ex(csvs)
    assert unmapped and unmapped[0]["table"] == "courses"
    mapping = {"courses": {"id": "code", "subject": "subj", "group_id": "cls", "teacher_id": "lecturer", "periods": "hrs"}}
    prob, iss, un = build_problem(raw, cfg, mapping)
    assert not un and prob.courses["C1"].periods == 3 and not has_errors(iss + validate(prob))


def test_slot_ranges():
    from app.loader import parse_slots
    from app.model import Config
    s, bad = parse_slots("พ.1-3;จ.8", Config())
    assert {(2, 0), (2, 1), (2, 2), (0, 7)} <= s and not bad
