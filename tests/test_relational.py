"""Relational (multi-sheet, code-linked) workbooks: the shape of a real college database export."""
import io, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import openpyxl
from app.agent import run_agent
from app.loader import auto_load


def workbook(groups=4, lab_rooms=4, theory_rooms=2):
    wb = openpyxl.Workbook(); wb.remove(wb.active)
    def sheet(name, rows):
        ws = wb.create_sheet(name)
        for r in rows: ws.append(r)
    sheet("อ่านก่อน", [["ชุดข้อมูลทดสอบ", "x"], ["ภาคเรียน", "1/2569"]])
    sheet("ภาคเรียน", [["รหัสภาคเรียน", "วันเรียนต่อสัปดาห์", "นาทีต่อคาบ"], ["2569-1", 5, 60]])
    grid = [["รหัสภาคเรียน", "วัน", "ลำดับวัน", "คาบ", "เริ่ม", "สิ้นสุด", "อนุญาตจัดเรียน"]]
    for di, d in enumerate(["จันทร์", "อังคาร", "พุธ", "พฤหัสบดี", "ศุกร์"], 1):
        for p in range(1, 10):
            grid.append(["2569-1", d, di, p, f"{7 + p:02d}:00", f"{8 + p:02d}:00", "ไม่ใช่" if p == 5 else "ใช่"])
    sheet("วันและคาบเรียน", grid)
    sheet("ห้องเรียน", [["รหัสห้อง", "ชื่อห้อง", "ประเภทห้อง", "ความจุ"]] +
          [[f"L{i}", f"LAB{i}", "ปฏิบัติการ", 40] for i in range(lab_rooms)] + [[f"T{i}", f"TH{i}", "ทฤษฎี", 45] for i in range(theory_rooms)])
    teachers = [[f"P{i}", f"ครูปฏิบัติ{i}", "ปฏิบัติการ", 8, 24] for i in range(6)] + [[f"Q{i}", f"ครูทฤษฎี{i}", "ทฤษฎี", 8, 24] for i in range(3)]
    sheet("ครูผู้สอน", [["รหัสครู", "ชื่อครู", "ประเภทความถนัด", "คาบสูงสุดต่อวัน", "คาบสูงสุดต่อสัปดาห์"]] + teachers)
    sheet("กลุ่มเรียน", [["รหัสกลุ่ม", "ชื่อกลุ่ม", "จำนวนผู้เรียน"]] + [[f"G{i}", f"กลุ่ม {i}", 30] for i in range(groups)])
    sheet("รายวิชา", [["รหัสวิชา", "ชื่อวิชา"], ["C1", "ปฏิบัติ 1"], ["C2", "ปฏิบัติ 2"], ["GEN", "ภาษาไทย"]])
    plan, n = [["รหัสแผนการเรียน", "รหัสกลุ่ม", "รหัสวิชา", "จำนวนคาบต่อสัปดาห์", "ประเภทห้อง", "จำนวนคาบติดกันขั้นต่ำ", "รหัสครูที่กำหนด"]], 0
    for g in range(groups):
        for code, per, rt in (("C1", 4, "ปฏิบัติการ"), ("C2", 4, "ปฏิบัติการ"), ("GEN", 2, "ทฤษฎี")):
            n += 1
            plan.append([f"A{n}", f"G{g}", code, per, rt, per, None])           # teacher left for the engine
    sheet("แผนการเรียน", plan)
    sheet("ครูที่สอนได้", [["รหัสวิชา", "รหัสครู"]] + [["C1", f"P{i}"] for i in (0, 1, 2)] + [["C2", f"P{i}"] for i in (3, 4, 5)] +
          [["GEN", f"Q{i}"] for i in range(3)])
    sheet("เวลาครูไม่สะดวก", [["รหัสภาคเรียน", "รหัสครู", "วัน", "คาบเริ่ม", "คาบสิ้นสุด", "เหตุผล"], ["2569-1", "P0", "อังคาร", 6, 9, "x"]])
    sheet("เวลาห้องไม่ว่าง", [["รหัสภาคเรียน", "รหัสห้อง", "วัน", "คาบเริ่ม", "คาบสิ้นสุด", "เหตุผล"], ["2569-1", "L0", "จันทร์", 1, 4, "x"]])
    sheet("เงื่อนไข", [["รหัสเงื่อนไข", "ประเภท", "ชื่อเงื่อนไข", "ค่า"], ["H01", "บังคับ", "ครูไม่สอนซ้อน", 1],
                      ["S01", "ยืดหยุ่น", "ลดคาบว่างกลุ่มเรียน", 5], ["S02", "ยืดหยุ่น", "ลดคาบว่างครู", 3]])
    b = io.BytesIO(); wb.save(b); return b.getvalue()


def test_relational_workbook_is_understood():
    prob, issues = auto_load([("college.xlsx", workbook())])
    assert len(prob.courses) == 12 and sum(c.periods for c in prob.courses.values()) == 40      # not the catalogue / not 3 rows
    assert prob.config.periods == 9 and prob.config.break_after == [5] and prob.config.days == 5
    assert prob.weights_hint == {"group_gaps": 5, "teacher_gaps": 3}
    assert all(c.teacher_id and c.auto_teacher for c in prob.courses.values())                # engine chose every teacher
    assert all(c.teacher_id in c.candidates for c in prob.courses.values())                   # only from the eligible list
    assert next(c for c in prob.courses.values() if c.code == "C1").subject == "ปฏิบัติ 1"      # name from catalogue sheet
    assert prob.teachers["P0"].unavailable == {(1, p) for p in (5, 6, 7, 8)}                  # Tue periods 6-9 (0-based 5..8)
    assert prob.teachers["P0"].max_per_week == 24
    assert (0, 0) in prob.rooms["L0"].unavailable                                             # room closed Mon period 1


def test_relational_workbook_schedules_with_zero_conflicts():
    prob, _ = auto_load([("college.xlsx", workbook())])
    run = run_agent(prob, "cpsat", 1, 20)
    assert run.verification["ok"], run.verification["checks"]
    assert run.metrics["placed_periods"] == 40
    # the room closed Monday morning is never used then; nobody teaches in period 5 (lunch)
    assert not any(p.room_id == "L0" and p.day == 0 and p.start < 4 for p in run.placements)
    assert all(not prob.config.is_break(p.start + i) for p in run.placements for i in range(p.length))
