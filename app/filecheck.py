"""Step 2 of the flow: look at every uploaded file and say, in plain Thai, what it is and whether it is usable.

This does not change anything. It only reads each file the same way the importer does and reports
(per file / per sheet): what kind of table it holds, how many rows, and problems worth knowing about.
"""
from __future__ import annotations

import io
import json
from collections import Counter

from . import loader, official

ROLE_TH = {"teachers": "ข้อมูลครู", "rooms": "ข้อมูลห้อง", "groups": "ข้อมูลกลุ่มเรียน",
           "courses": "รายวิชา / แผนการเรียน", "students": "รายชื่อนักเรียน"}
OFFICIAL_TH = {"teacher": "ข้อมูลครู", "room": "ข้อมูลห้อง", "student_group": "ข้อมูลกลุ่มเรียน", "subject": "รายวิชาและชั่วโมง",
               "teach": "ครูกับรายวิชาที่สอนได้", "timeslot": "วันและช่วงเวลา", "register": "รายวิชาที่กลุ่มลงทะเบียน"}


def _hinted(t, grid, fname):
    """A file called students.csv that the header guess calls 'courses' is a student list."""
    low = fname.lower()
    for key in loader.TABLES:
        if key.rstrip("s") in low and key != t and grid:
            i = loader.find_header_row(key, grid)
            if loader._header_score(key, [str(c or "") for c in grid[i]]) >= 3:
                return key
    return t


def _entry(name, kind, rows, status="ok", notes=None, size=0):
    return {"file": name, "kind": kind, "rows": rows, "status": status, "notes": notes or [], "size": size}


def _grid_notes(grid, dup_check: bool = True) -> tuple[int, list[str]]:
    """Rows of data and cheap quality notes for a table read as a grid."""
    rows = [r for r in grid[1:] if any(str(c or "").strip() for c in r)] if grid else []
    notes = []
    if rows and dup_check:
        first = [str(r[0]).strip() for r in rows if r and str(r[0] or "").strip()]
        dup = sum(n - 1 for n in Counter(first).values() if n > 1)
        if dup:
            notes.append(f"มีรหัสซ้ำ {dup} แถว (ระบบจะใช้แถวแรกและแจ้งไว้)")
        blank = sum(1 for r in rows if not any(str(c or "").strip() for c in r[:2]))
        if blank:
            notes.append(f"มีแถวที่ไม่มีรหัสหรือชื่อ {blank} แถว (จะข้าม)")
    return len(rows), notes


def check_files(files: list[tuple[str, bytes]]) -> list[dict]:
    out: list[dict] = []
    for fname, data in files:
        low = fname.lower()
        size = len(data)
        try:
            if low.endswith(".csv") or low.endswith(".txt") or low.endswith(".tsv"):
                headers, rows = official._read_csv(data)
                hs = set(headers)
                best, score = None, 0
                for kind, sig in official.SIGNATURE.items():
                    if sig <= hs and len(sig) > score:
                        best, score = kind, len(sig)
                if best == "teach" and "group_id" in hs:
                    best = "register"
                if best:
                    grid = [headers] + rows
                    n, notes = _grid_notes(grid, dup_check=best not in ("teach", "register", "timeslot"))
                    out.append(_entry(fname, OFFICIAL_TH[best], n, "ok" if n else "error", notes or ([] if n else ["ไฟล์ไม่มีข้อมูล"]), size))
                    continue
                grid = loader.read_csv_grid(data)
                t = _hinted(loader.detect_table(grid), grid, fname)
                n, notes = _grid_notes(grid[loader.find_header_row(t, grid):] if t else grid)
                if not grid or n == 0:
                    out.append(_entry(fname, "ไฟล์ว่าง", 0, "error", ["ไม่พบข้อมูลในไฟล์"], size))
                elif t:
                    out.append(_entry(fname, ROLE_TH[t], n, "ok", notes, size))
                else:
                    out.append(_entry(fname, "ไม่ทราบชนิด", n, "warn", ["ระบบเดาชนิดตารางจากหัวคอลัมน์ไม่ได้ จะลองใช้เป็นรายวิชา"], size))
            elif low.endswith(".xlsx") or low.endswith(".xlsm"):
                import openpyxl
                wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
                for ws in wb.worksheets:
                    grid = [list(r) for r in ws.iter_rows(values_only=True)]
                    name = f"{fname} › {ws.title}"
                    if loader._norm(ws.title) in ("config", "ตั้งค่า"):
                        out.append(_entry(name, "ค่าตั้งต้น (วัน/คาบ)", max(0, len(grid) - 1), "ok", [], size))
                        continue
                    grid = [[("" if c is None else str(c)) for c in r] for r in grid]
                    t = loader.detect_table(grid)
                    n, notes = _grid_notes(grid[loader.find_header_row(t, grid):] if t else grid)
                    if n == 0:
                        out.append(_entry(name, "ชีตว่าง", 0, "warn", ["ไม่มีข้อมูลในชีตนี้ (ข้าม)"], size))
                    elif t:
                        out.append(_entry(name, ROLE_TH[t], n, "ok", notes, size))
                    else:
                        out.append(_entry(name, "ไม่ทราบชนิด", n, "warn", ["ระบบเดาชนิดตารางจากหัวคอลัมน์ไม่ได้"], size))
            elif low.endswith(".json"):
                doc = json.loads(loader._decode(data))
                keys = [k for k in ("teachers", "rooms", "groups", "courses", "students") if isinstance(doc, dict) and doc.get(k)]
                out.append(_entry(fname, "ข้อมูลรวม (JSON)", sum(len(doc[k]) for k in keys), "ok" if keys else "warn",
                                  ["มี: " + ", ".join(ROLE_TH[k] for k in keys)] if keys else ["ไม่พบตารางที่รู้จักใน JSON"], size))
            else:
                out.append(_entry(fname, "ชนิดไฟล์ไม่รองรับ", 0, "error", ["ใช้ CSV, XLSX หรือ JSON"], size))
        except Exception as e:
            out.append(_entry(fname, "อ่านไม่ได้", 0, "error", [f"อ่านไฟล์ไม่ได้ ({type(e).__name__}) ตรวจว่าไฟล์ไม่เสียและไม่ได้ตั้งรหัสผ่าน"], size))
    return out


def merge_summary(prob, files_report: list[dict]) -> dict:
    """Step 3: what the files became once joined into one data set."""
    s = prob.summary()
    kinds = sorted({f["kind"] for f in files_report if f["status"] != "error"})
    return {"counts": {"groups": s["groups"], "courses": s["courses"], "teachers": s["teachers"], "rooms": s["rooms"],
                       "periods_total": s["periods_total"], "days": s["days"], "periods_per_day": s["periods_per_day"]},
            "tables": kinds, "format": "7 ไฟล์ตามรูปแบบกรรมการ" if prob.source_format == "official" else "ไฟล์ทั่วไป / หลายชีต"}
