"""How serious is each problem found in the files? One weight (0-100) per problem, and one rule on top of the weights.

  weight < SERIOUS_AT         minor    : passes. Shown as a note; nothing is asked.
  SERIOUS_AT <= weight < FATAL_AT  serious : the timetable will be incomplete. The first timetable needs a deliberate "go on anyway".
  weight >= FATAL_AT          fatal    : STOP. No timetable, and nobody adds / removes conditions or moves blocks, until the
                                          files are fixed (uploading again and the file editor stay open: they are the way out).
  Many serious problems together also stop (their weights add up to TOTAL_STOP).

A weight is `base + scale * share`: the share is the part of the data the problem touches (rows dropped / all rows, subjects
without a teacher / all subjects ...), so one wrong row in three hundred is a note, and half the registrations wrong is a stop.
The weights live in one table (CODES) so they are easy to read and to change. Nothing here changes any data.
"""
from __future__ import annotations

from typing import Optional

SERIOUS_AT = 40
FATAL_AT = 80
TOTAL_STOP = 200   # sum of the weights of all serious problems that stops by itself

# code -> (base weight, extra weight at share 1.0, short Thai name)
CODES: dict[str, tuple[int, int, str]] = {
    "core_missing": (100, 0, "ข้อมูลหลักขาด (ไม่มีกลุ่มเรียนหรือไม่มีครู)"),
    "register_unknown_group": (42, 58, "ลงทะเบียนด้วยรหัสกลุ่มที่ไม่มี"),
    "register_unknown_subject": (42, 58, "ลงทะเบียนด้วยรหัสวิชาที่ไม่มี"),
    "link_unknown_ref": (15, 40, "รหัสอ้างอิงที่ไม่มีในไฟล์อื่น"),
    "subject_no_teacher": (45, 55, "วิชาที่ไม่มีครูสอนได้"),
    "group_no_registration": (20, 70, "กลุ่มที่ไม่มีวิชาลงทะเบียน"),
    "subject_zero_hours": (40, 55, "วิชาที่ลงทะเบียนแต่จำนวนคาบเป็น 0 หรืออ่านไม่ได้ (ถูกข้าม ตารางจะไม่ครบ)"),   # base 40: even one subject makes the first timetable ask for a go-ahead
    "rows_skipped": (20, 70, "แถวที่ระบบข้ามเพราะอ่านไม่ได้"),
    "capacity_group": (45, 55, "กลุ่มที่คาบเรียนเกินเวลาที่เปิดให้"),
    "capacity_teacher": (45, 55, "ครูที่ถูกกำหนดสอนเกินเวลาที่สอนได้"),
    "condition_infeasible": (60, 0, "เงื่อนไขที่ตั้งไว้ทำไม่ได้แน่นอน"),
    "room_type_missing": (65, 0, "ไม่มีห้องชนิดที่วิชาต้องใช้"),
    "joint_teachers": (65, 0, "วิชาเรียนรวมแต่ครูไม่พอ/ซ้ำคน"),
    "file_unreadable": (50, 0, "ไฟล์อ่านไม่ได้"),
    "file_empty": (40, 0, "ไฟล์ว่าง"),
    "file_unsupported": (20, 0, "ชนิดไฟล์ไม่รองรับ"),
    "dup_rows": (8, 0, "แถวซ้ำ"),
    "room_file_missing": (15, 0, "ไม่มีไฟล์ห้อง"),
    "bad_student_count": (8, 0, "จำนวนผู้เรียนไม่ใช่ตัวเลข"),
    "timeslot_dup": (8, 0, "ช่องเวลาซ้ำ"),
    "timeslot_overlap": (8, 0, "เวลาของคาบซ้อนกัน"),
    "idle_teachers": (3, 0, "ครูที่ไม่มีวิชาสอน"),
    "scout_no_field": (12, 0, "มีวิชาลูกเสือแต่ไม่มีห้องที่เป็นสนาม"),
    "sections_value": (15, 0, "ค่าในไฟล์ที่ควรตรวจ"),
    "section_skipped": (45, 0, "ตอนเรียนที่จัดไม่ได้เพราะข้อมูลผิด"),
    "room_no_capacity": (45, 0, "ห้องที่ไม่มีความจุ"),
    "scout_advisor_cannot_teach": (12, 0, "ครูที่ปรึกษาไม่มีสิทธิ์สอนวิชาลูกเสือของกลุ่มตัวเอง"),
}
LEVEL_DEFAULT = {"error": 60, "warn": 15, "info": 3, "ok": 0}   # a finding without a code (old saved data, hand-made) still gets a weight


def weight_of(code: str, share: float = 0.0, level: str = "warn") -> int:
    if code in CODES:
        base, scale, _ = CODES[code]
        return int(min(100, round(base + scale * max(0.0, min(1.0, share)))))
    return LEVEL_DEFAULT.get(level, 15)


def tier_of(weight: int) -> str:
    return "fatal" if weight >= FATAL_AT else "serious" if weight >= SERIOUS_AT else "minor"


def mark(finding: dict, code: str, share: float = 0.0, source: str = "file") -> dict:
    """Give a finding its code, weight, tier and where it comes from ('file' = fix the files; 'condition' = removing a condition fixes it)."""
    w = weight_of(code, share, finding.get("level", "warn"))
    finding.update(code=code, weight=w, tier=tier_of(w), source=source)
    return finding


def _weighed(f: dict) -> dict:
    if "weight" in f and "tier" in f:
        return f
    w = weight_of(f.get("code", ""), 0.0, f.get("level", "warn"))
    return {**f, "weight": w, "tier": tier_of(w), "source": f.get("source", "file")}


def from_files(file_report: list[dict]) -> list[dict]:
    """A file the reader could not use, as findings (the per-file report has its own status, not a weight)."""
    out = []
    for e in file_report or []:
        if e.get("status") != "error":
            continue
        kind = e.get("kind", "")
        code = "file_unsupported" if "ไม่รองรับ" in kind else "file_empty" if ("ว่าง" in kind or not e.get("rows")) and "อ่านไม่ได้" not in kind else "file_unreadable"
        out.append(mark({"level": "error", "stage": 1, "file": e.get("file", ""), "message": (e.get("notes") or [kind])[0], "fix": "แก้ไฟล์หรืออัปโหลดใหม่"}, code))
    return out


def from_problem(prob) -> list[dict]:
    """What the loaded data itself shows: nothing to schedule, or rows the importer had to drop."""
    out = []
    if prob is None:
        return out
    if not prob.groups or not prob.teachers or not prob.courses:
        what = [n for n, v in (("กลุ่มเรียน", prob.groups), ("ครู", prob.teachers), ("รายวิชา", prob.courses)) if not v]
        out.append(mark({"level": "error", "stage": 1, "file": "รวมไฟล์", "message": "ไม่มี" + ", ".join(what) + "ในข้อมูลที่อ่านได้ จัดตารางไม่ได้", "fix": "ตรวจไฟล์ที่เกี่ยวข้อง"}, "core_missing"))
    skipped = list(getattr(prob, "skipped", []) or [])
    if skipped:
        share = len(skipped) / max(1, len(skipped) + len(prob.courses))
        out.append(mark({"level": "error", "stage": 1, "file": "รวมไฟล์", "message": f"ระบบข้าม {len(skipped)} รายการที่อ่านไม่ได้ เช่น: {skipped[0]}", "fix": "แก้ข้อมูลตามข้อความนั้น แล้วอัปโหลดใหม่"},
                        "rows_skipped", share))
    return out


def assess(findings: list[dict], file_report: Optional[list[dict]] = None, prob=None) -> dict:
    """The one decision every gate uses. `stop` = nothing may continue; `needs_ack` = continue only after an explicit go-ahead."""
    items = [_weighed(f) for f in list(findings or []) + from_files(file_report or []) + from_problem(prob) if f.get("level") in ("error", "warn", "info")]
    serious = [f for f in items if f["tier"] == "serious" and f.get("level") != "info"]
    fatal = [f for f in items if f["tier"] == "fatal"]
    total = sum(f["weight"] for f in serious)
    piled_up = not fatal and total >= TOTAL_STOP
    stop = bool(fatal) or piled_up
    top = sorted((f for f in items if f["weight"] >= SERIOUS_AT or f.get("level") == "error"), key=lambda f: -f["weight"])
    tier = "fatal" if stop else "serious" if serious else "minor" if any(f["weight"] > 0 and f.get("level") in ("warn", "error") for f in items) else "ok"
    if fatal:
        why = f"พบปัญหาร้ายแรง: {fatal[0]['file']} {fatal[0]['message']}"
    elif piled_up:
        why = f"มีปัญหาสะสม {len(serious)} ข้อ (คะแนนรวม {total} เกิน {TOTAL_STOP})"
    else:
        why = ""
    removable = stop and all(f.get("source") == "condition" for f in fatal) and not piled_up   # a fatal problem made by a condition: removing it is the way out
    return {"tier": tier, "stop": stop, "needs_ack": bool(serious) and not stop, "score": max((f["weight"] for f in items), default=0), "total": total,
            "fatal": len(fatal), "serious": len(serious), "minor": sum(1 for f in items if f["tier"] == "minor" and f.get("level") in ("warn", "error")),
            "why": why, "can_remove_conditions": (not stop) or removable,
            "items": [{k: f.get(k) for k in ("code", "weight", "tier", "file", "message", "fix", "source", "stage", "level")} for f in top[:8]]}


def stop_message(gate: dict, what: str) -> str:
    return (f"{what}ไม่ได้ในตอนนี้: {gate['why']} · ระบบหยุดไว้เพื่อป้องกันการได้ตารางที่ผิดพลาดโดยไม่ทราบ "
            "ให้แก้ไขที่ไฟล์ (ขั้นที่ 2: คลิก “แก้ไข” หรืออัปโหลดใหม่) ระบบจะปลดล็อกโดยอัตโนมัติ")
