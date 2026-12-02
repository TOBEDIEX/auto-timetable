"""The importer that adds colleges from the Office of the Vocational Education Commission's CSV files to the sign-up list."""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "tools"))
import import_colleges as ic


def _write(d, name, text, enc="utf-8"):
    p = os.path.join(d, name)
    open(p, "wb").write(text.encode(enc))
    return p


def _list(d, items):
    p = os.path.join(d, "list.json")
    open(p, "w", encoding="utf-8").write(json.dumps({"title": "t", "columns": ["name", "province", "kind", "district"], "items": items}, ensure_ascii=False))
    return p


def test_private_schools_file_in_windows_874_is_read_and_merged_without_losing_anything():
    with tempfile.TemporaryDirectory() as d:
        out = _list(d, [["วิทยาลัยเทคนิคร้อยเอ็ด", "ร้อยเอ็ด", "รัฐ", "เมืองร้อยเอ็ด"], ["วิทยาลัยเทคโนโลยีพงษ์สวัสดิ์", "", "เอกชน", ""]])
        f = _write(d, "privateschool.csv", "รหัสโรงเรียน,ชื่อโรงเรียน,อำเภอ,จังหวัด,โทรศัพท์\n1001,วิทยาลัยเทคโนโลยีพงษ์สวัสดิ์,เมืองเชียงใหม่,เชียงใหม่,053\n1002,วิทยาลัยอาชีวศึกษาตัวอย่างเอกชน,เมืองขอนแก่น,ขอนแก่น,043\n", "cp874")
        assert ic.main([f, "--kind", "เอกชน", "--out", out]) == 0
        items = json.load(open(out, encoding="utf-8"))["items"]
        by = {i[0]: i for i in items}
        assert by["วิทยาลัยเทคนิคร้อยเอ็ด"][2] == "รัฐ"                                # nothing is removed or changed
        assert by["วิทยาลัยเทคโนโลยีพงษ์สวัสดิ์"][1] == "เชียงใหม่"                    # a missing province is filled in
        assert by["วิทยาลัยอาชีวศึกษาตัวอย่างเอกชน"][1:] == ["ขอนแก่น", "เอกชน", "เมืองขอนแก่น"]
        assert len(items) == 3


def test_students_by_institution_file_has_many_rows_per_college_and_says_public_or_private():
    with tempfile.TemporaryDirectory() as d:
        out = _list(d, [])
        f = _write(d, "current_student.csv", "ปีการศึกษา;จังหวัด;ประเภทสถานศึกษา;ชื่อสถานศึกษา;สาขาวิชา;จำนวน\n2568;ร้อยเอ็ด;รัฐบาล;วิทยาลัยการอาชีพร้อยเอ็ด;ช่างยนต์;40\n2568;ร้อยเอ็ด;รัฐบาล;วิทยาลัยการอาชีพร้อยเอ็ด;ช่างไฟฟ้า;30\n2568;กรุงเทพมหานคร;เอกชน;วิทยาลัยตัวอย่างบริหารธุรกิจ;การบัญชี;20\n")
        assert ic.main([f, "--out", out]) == 0
        items = json.load(open(out, encoding="utf-8"))["items"]
        assert [i[:3] for i in items] == [["วิทยาลัยการอาชีพร้อยเอ็ด", "ร้อยเอ็ด", "รัฐ"], ["วิทยาลัยตัวอย่างบริหารธุรกิจ", "กรุงเทพมหานคร", "เอกชน"]]


def test_a_file_without_a_name_column_is_refused_with_the_headers_it_found():
    with tempfile.TemporaryDirectory() as d:
        out = _list(d, [])
        f = _write(d, "bad.csv", "a,b,c\n1,2,3\n")
        try:
            ic.main([f, "--out", out])
            raise AssertionError("should have stopped")
        except SystemExit as e:
            assert "ไม่พบคอลัมน์ชื่อสถานศึกษา" in str(e) and "a, b, c" in str(e)
