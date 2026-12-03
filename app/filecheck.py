"""Step 2 of the flow: look at every uploaded file and say, in plain Thai, what it is and whether it is usable.

This does not change anything. It only reads each file the same way the importer does and reports
(per file / per sheet): what kind of table it holds, how many rows, and problems worth knowing about.
"""
from __future__ import annotations

import io
import json
from collections import Counter, defaultdict

from . import loader, official, severity
from .model import piece_lengths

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


def _pv(grid):
    """First rows of a table, for the 'look before processing' preview."""
    cell = lambda v: ("" if v is None else str(v))[:40]
    return {"headers": [cell(c) for c in (grid[0] if grid else [])][:8], "rows": [[cell(c) for c in r][:8] for r in grid[1:6]]}


def _entry(name, kind, rows, status="ok", notes=None, size=0, preview=None, note_rows=None):
    """note_rows[i] = the table row (as numbered in the full-view dialog) that notes[i] is about, or None."""
    notes = notes or []
    return {"file": name, "kind": kind, "rows": rows, "status": status, "notes": notes, "size": size, "preview": preview,
            "note_rows": (note_rows or [])[:len(notes)] + [None] * max(0, len(notes) - len(note_rows or []))}


BENIGN = "ไม่มีผลต่อข้อมูล"   # a note that says it changes nothing (a row repeated exactly): shown, but it does not break a clean pass


def _vals(r, skip=1, k=4) -> str:
    cell = lambda v: str(v or "").strip()[:24]
    return " | ".join(cell(c) for c in r[skip:skip + k] if cell(c)) or "ไม่มีข้อมูลอื่น"


def _grid_notes(grid, dup_check: bool = True, header: int = 0) -> tuple[int, list[str], list]:
    """Rows of data and quality notes for a table read as a raw grid (row numbers are the ones the full-view dialog shows).
    Every note says which rows, what is in them, what the system does about it and how to fix it."""
    data = [(i, r) for i, r in enumerate(grid) if i > header and any(str(c or "").strip() for c in r)]
    notes: list[str] = []
    where: list = []
    if data and dup_check:
        seen: dict = {}
        for i, r in data:
            code = str(r[0]).strip() if r and str(r[0] or "").strip() else ""
            if code:
                seen.setdefault(code, []).append((i, r))
        dups = [(k, v) for k, v in seen.items() if len(v) > 1]
        for code, rs in dups[:3]:
            first = rs[0]
            same = all(_vals(r) == _vals(first[1]) for _i, r in rs[1:])
            lst = " และ ".join(f"แถว {i + 1} [{_vals(r)}]" for i, r in rs[:3])
            more = f" (และอีก {len(rs) - 3} แถว)" if len(rs) > 3 else ""
            notes.append(f"รหัส {code} ซ้ำกัน {len(rs)} แถว: {lst}{more} · "
                         + ("ข้อมูลเหมือนกันทุกช่อง ไม่มีผลต่อข้อมูล · " if same else "ข้อมูลต่างกัน ระบบใช้แถวแรก (แถว %d) และไม่ใช้แถวที่เหลือ ตรวจว่าแถวแรกถูกต้อง · " % (first[0] + 1))
                         + "วิธีแก้: คลิก “แก้ไข” แล้วลบแถวที่ไม่ต้องการ หรือเปลี่ยนรหัสให้ไม่ซ้ำ")
            where.append(first[0] + 1)
        if len(dups) > 3:
            notes.append(f"และมีรหัสซ้ำอีก {len(dups) - 3} รหัส (รวมซ้ำทั้งหมด {len(dups)} รหัส) ดูทั้งหมดในหน้าต่าง “ดูทั้งหมด”")
            where.append(dups[3][1][0][0] + 1)
        blank = [i for i, r in data if not any(str(c or "").strip() for c in r[:2])]
        if blank:
            shown = ", ".join(str(i + 1) for i in blank[:8]) + (f" และอีก {len(blank) - 8} แถว" if len(blank) > 8 else "")
            notes.append(f"แถว {shown} ไม่มีรหัสหรือชื่อ ระบบจะข้ามแถวเหล่านี้ · วิธีแก้: คลิก “แก้ไข” เติมรหัสและชื่อ หรือลบแถว")
            where.append(blank[0] + 1)
    return len(data), notes, where


def _check_one(fname: str, data: bytes) -> list[dict]:
    out: list[dict] = []
    low = fname.lower()
    size = len(data)
    try:
        if low.endswith(".csv") or low.endswith(".txt") or low.endswith(".tsv"):
            if official.settings_table([(fname, data)])[0]:
                out.append(_entry(fname, "ไฟล์ตั้งค่า (คาบพัก/เพดานคาบต่อวัน/คาบติดกัน)", len(official.settings_table([(fname, data)])[0]), "ok", [], size))
                return out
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
                n, notes, where = _grid_notes(loader.read_csv_grid(data), dup_check=best not in ("teach", "register", "timeslot"))
                out.append(_entry(fname, OFFICIAL_TH[best], n, "ok" if n else "error", notes or ([] if n else ["ไฟล์ไม่มีข้อมูล"]), size, _pv(grid), where))
                return out
            grid = loader.read_csv_grid(data)
            t = _hinted(loader.detect_table(grid), grid, fname)
            n, notes, where = _grid_notes(grid, header=loader.find_header_row(t, grid) if t else 0)
            if not grid or n == 0:
                out.append(_entry(fname, "ไฟล์ว่าง", 0, "error", ["ไม่พบข้อมูลในไฟล์"], size))
            elif t:
                out.append(_entry(fname, ROLE_TH[t], n, "ok", notes, size, _pv(grid), where))
            else:
                out.append(_entry(fname, "ไม่ทราบชนิด", n, "warn", ["ระบบระบุชนิดตารางจากหัวคอลัมน์ไม่ได้ จะลองใช้เป็นรายวิชา"], size, _pv(grid)))
        elif low.endswith(".xlsx") or low.endswith(".xlsm"):
            import openpyxl
            wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            for ws in wb.worksheets:
                grid = [list(r) for r in ws.iter_rows(values_only=True)]
                name = f"{fname} › {ws.title}"
                if loader._norm(ws.title) in ("config", "ตั้งค่า"):
                    out.append(_entry(name, "ค่าตั้งต้น (วัน/คาบ)", max(0, len(grid) - 1), "ok", [], size))
                    return out
                grid = [[("" if c is None else str(c)) for c in r] for r in grid]
                t = loader.detect_table(grid)
                n, notes, where = _grid_notes(grid, header=loader.find_header_row(t, grid) if t else 0)
                if n == 0:
                    out.append(_entry(name, "ชีตว่าง", 0, "warn", ["ไม่มีข้อมูลในชีตนี้ (ข้าม)"], size))
                elif t:
                    out.append(_entry(name, ROLE_TH[t], n, "ok", notes, size, _pv(grid[loader.find_header_row(t, grid):]), where))
                else:
                    out.append(_entry(name, "ไม่ทราบชนิด", n, "warn", ["ระบบระบุชนิดตารางจากหัวคอลัมน์ไม่ได้"], size, _pv(grid)))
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


def check_files(files: list[tuple[str, bytes]]) -> list[dict]:
    """One entry per file (and per Excel sheet). Each carries `idx` (position in the upload) and `sheet`,
    so the page can open the full table of exactly that file."""
    out: list[dict] = []
    for idx, (fname, data) in enumerate(files):
        for e in _check_one(fname, data):
            e["idx"] = idx
            e["sheet"] = e["file"].split(" › ", 1)[1] if " › " in e["file"] else ""
            out.append(e)
    return out


def merge_summary(prob, files_report: list[dict]) -> dict:
    """Step 3: what the files became once joined into one data set."""
    s = prob.summary()
    kinds = sorted({f["kind"] for f in files_report if f["status"] != "error"})
    return {"counts": {"groups": s["groups"], "courses": s["courses"], "subjects": s.get("subjects", s["courses"]), "teachers": s["teachers"], "rooms": s["rooms"],
                       "periods_total": s["periods_total"], "days": s["days"], "periods_per_day": s["periods_per_day"]},
            "tables": kinds, "format": "ชุด 7 ไฟล์ CSV มาตรฐาน" if prob.source_format == "official" else "ไฟล์ทั่วไป / หลายชีต"}


# ---------------------------------------------------------------- cross-file checks (step 2) and feasibility (step 3)
def _finding(level, stage, file, message, fix="", code="", share=0.0, source="file"):
    """A cross-file finding with its weight (see severity.py): the weight decides whether it passes, needs a go-ahead, or stops everything."""
    f = {"level": level, "stage": stage, "file": file, "message": message, "fix": fix}
    return severity.mark(f, code, share, source) if code else f


def _ids(found, key, col):
    if key not in found:
        return None
    h, rows, _fn = found[key]
    i = official._col(h, col)
    return None if i is None else {str(r[i]).strip() for r in rows if i < len(r) and str(r[i]).strip()}


def _sample(items, n=3):
    items = sorted(items)
    return ", ".join(items[:n]) + (f" และอีก {len(items) - n}" if len(items) > n else "")


def crosscheck(files: list[tuple[str, bytes]], prob) -> list[dict]:
    """Relations between files (official 7-file format) plus a feasibility check on the merged data.
    Nothing here changes the data; the importer already repairs what it can, this says what it found and what happens next."""
    out: list[dict] = []
    found = official.classify(files)
    if found is not None:
        teachers, rooms = _ids(found, "teacher", "teacher_id"), _ids(found, "room", "room_id")
        groups, subjects = _ids(found, "student_group", "group_id"), _ids(found, "subject", "subject_id")

        def link(key, a_col, a_ids, a_label, b_col, b_ids, b_label):
            h, rows, fn = found[key]
            ia, ib = official._col(h, a_col), official._col(h, b_col)
            if ia is None or ib is None:
                return
            seen, dup, bad_a, bad_b = set(), 0, set(), set()
            n_rows = n_bad_a = n_bad_b = 0
            for r in rows:
                if max(ia, ib) >= len(r):
                    continue
                a, b = str(r[ia]).strip(), str(r[ib]).strip()
                if not a or not b:
                    continue
                n_rows += 1
                if (a, b) in seen:
                    dup += 1
                seen.add((a, b))
                if a_ids is not None and a not in a_ids:
                    bad_a.add(a)
                    n_bad_a += 1
                if b_ids is not None and b not in b_ids:
                    bad_b.add(b)
                    n_bad_b += 1
            if dup:
                out.append(_finding("warn", 2, fn, f"มีแถวซ้ำ {dup} แถว (คู่ {a_col}+{b_col} เดียวกัน)", "นับเป็นรายการเดียว", code="dup_rows"))
            if bad_a:
                if key == "register":   # an unknown class is not invented: the row is dropped and the timetable is incomplete
                    out.append(_finding("error", 2, fn, f"{a_col} ไม่มีใน {a_label}: {_sample(bad_a)}",
                                        "แถวเหล่านี้ถูกข้าม ทำให้ผลไม่ครบ แก้รหัสกลุ่มใน register.csv ให้ตรง หรือเพิ่มกลุ่มนี้ใน student_group.csv (ถ้ารหัสถูกแล้ว)",
                                        code="register_unknown_group", share=n_bad_a / max(1, n_rows)))
                else:
                    out.append(_finding("warn", 2, fn, f"{a_col} ไม่มีใน {a_label}: {_sample(bad_a)}", "แถวเหล่านี้ถูกข้าม", code="link_unknown_ref", share=n_bad_a / max(1, n_rows)))
            if bad_b:
                if key == "register":   # the registration is dropped, so those periods can never appear in the timetable
                    out.append(_finding("error", 2, fn, f"{b_col} ไม่มีใน {b_label}: {_sample(bad_b)}",
                                        "แถวเหล่านี้ถูกข้าม ทำให้ผลไม่ครบ แก้รหัสวิชาใน register.csv ให้ตรง หรือเพิ่มวิชานี้ใน subject.csv (ถ้ารหัสถูกแล้ว) แล้วค่อยตรวจครูที่สอนได้ใน teach.csv",
                                        code="register_unknown_subject", share=n_bad_b / max(1, n_rows)))
                else:
                    out.append(_finding("warn", 2, fn, f"{b_col} ไม่มีใน {b_label}: {_sample(bad_b)}", "แถวเหล่านี้ถูกข้าม", code="link_unknown_ref", share=n_bad_b / max(1, n_rows)))

        link("register", "group_id", groups, "student_group.csv", "subject_id", subjects, "subject.csv")
        link("teach", "teacher_id", teachers, "teacher.csv", "subject_id", subjects, "subject.csv")

        if "room" not in found:
            out.append(_finding("warn", 2, "room.csv", "ไม่มีไฟล์ room.csv (ข้อมูลห้อง) ในชุดนี้",
                                "ระบบสร้างห้องขึ้นแทนโดยอัตโนมัติ (ไม่ตรวจความจุ จึงไม่ทราบว่าห้องเพียงพอหรือไม่) ถ้ามีไฟล์ห้องจริง ให้เพิ่มแล้วอัปโหลดใหม่", code="room_file_missing"))
        # subjects that are registered but nobody may teach. A subject that does not exist in subject.csv is a different
        # problem (its register row is already reported above), so it is not blamed on teach.csv here.
        h, rows, _ = found["register"]
        i_s = official._col(h, "subject_id")
        registered = {str(r[i_s]).strip() for r in rows if i_s is not None and i_s < len(r) and str(r[i_s]).strip()}
        h, rows, _ = found["teach"]
        i_s, i_t = official._col(h, "subject_id"), official._col(h, "teacher_id")
        taught, wrong_teacher = set(), {}
        for r in rows:
            if i_s is None or i_s >= len(r) or not str(r[i_s]).strip():
                continue
            sid = str(r[i_s]).strip()
            tid = str(r[i_t]).strip() if i_t is not None and i_t < len(r) else ""
            if teachers is not None and tid not in teachers:
                wrong_teacher.setdefault(sid, set()).add(tid)   # the row is dropped by the importer: it teaches nobody
            else:
                taught.add(sid)
        orphan = (registered & (subjects if subjects is not None else registered)) - taught
        if orphan:
            names = sorted(orphan)
            bad = {x: wrong_teacher[x] for x in names if x in wrong_teacher}
            why = ("; ".join(f"{x}: รหัสครู {', '.join(sorted(v))} ไม่มีใน teacher.csv" for x, v in list(bad.items())[:3])) if bad else ""
            out.append(_finding("error", 2, "teach.csv", f"{len(orphan)} วิชาที่มีกลุ่มลงทะเบียน แต่ไม่มีครูที่สอนได้: {_sample(orphan)}" + (f" ({why})" if why else ""),
                                ("แก้รหัสครูใน teach.csv ให้ตรงกับ teacher.csv" if bad else "เพิ่มแถวใน teach.csv") + " ไม่งั้นวิชาเหล่านี้จัดไม่ได้",
                                code="subject_no_teacher", share=len(orphan) / max(1, len(registered))))
        idle_t = (teachers or set()) - {str(r[official._col(h, 'teacher_id')]).strip() for r in rows if official._col(h, 'teacher_id') is not None and official._col(h, 'teacher_id') < len(r)}
        if idle_t:
            out.append(_finding("info", 2, "teach.csv", f"{len(idle_t)} คนไม่มีวิชาที่สอนได้ (ไม่ถูกใช้): {_sample(idle_t)}", code="idle_teachers"))
        h, rows, _ = found["student_group"]
        i_g, i_n = official._col(h, "group_id"), official._col(h, "student_count")
        no_reg = (groups or set()) - registered_groups(found)
        if no_reg:
            out.append(_finding("warn", 2, "register.csv", f"{len(no_reg)} กลุ่มไม่มีวิชาลงทะเบียนเลย: {_sample(no_reg)}", "กลุ่มเหล่านี้ไม่มีตาราง", code="group_no_registration", share=len(no_reg) / max(1, len(groups or ()))))
        if i_n is not None:
            bad = [str(r[i_g]).strip() for r in rows if i_g is not None and i_g < len(r) and (i_n >= len(r) or not str(r[i_n]).strip().isdigit() or int(str(r[i_n]).strip()) <= 0)]
            if bad:
                out.append(_finding("warn", 2, "student_group.csv", f"จำนวนผู้เรียนไม่ใช่ตัวเลขบวก {len(bad)} กลุ่ม: {_sample(bad)}", "ใช้ค่ามาตรฐาน 30 คน", code="bad_student_count"))
        h, rows, _ = found["subject"]
        i_id = official._col(h, "subject_id")
        i_t = official._anycol(h, ("theory", "theory_hours", "ชั่วโมงทฤษฎี", "ทฤษฎี"))
        i_p = official._anycol(h, ("practice", "practice_hours", "ชั่วโมงปฏิบัติ", "ปฏิบัติ"))
        zero = set()
        for r in rows:
            if i_id is None or i_id >= len(r) or not str(r[i_id]).strip():
                continue
            try:
                hours = int(float(r[i_t] or 0)) + int(float(r[i_p] or 0)) if i_t is not None and i_p is not None else 0
            except (ValueError, IndexError):
                hours = 0
            if hours <= 0:
                zero.add(str(r[i_id]).strip())
        zero &= registered
        if zero:
            out.append(_finding("warn", 2, "subject.csv", f"{len(zero)} วิชาที่มีกลุ่มลงทะเบียนแต่ theory+practice เป็น 0 หรือไม่ใช่ตัวเลข: {_sample(zero)}", "วิชาเหล่านี้ถูกข้าม", code="subject_zero_hours", share=len(zero) / max(1, len(registered))))
        h, rows, _ = found["timeslot"]
        i_d, i_p = official._col(h, "day"), official._col(h, "period")
        if i_d is not None and i_p is not None:
            keys = [(str(r[i_d]).strip(), str(r[i_p]).strip()) for r in rows if max(i_d, i_p) < len(r)]
            dups = len(keys) - len(set(keys))
            if dups:
                out.append(_finding("warn", 2, "timeslot.csv", f"มีช่องเวลาซ้ำ {dups} แถว (วันและคาบเดียวกัน)", "ใช้แถวแรก", code="timeslot_dup"))
        i_s, i_e = official._anycol(h, ("start", "start_time", "เริ่ม", "เวลาเริ่ม")), official._anycol(h, ("end", "end_time", "สิ้นสุด", "เวลาสิ้นสุด"))
        if i_d is not None and i_p is not None and i_s is not None and i_e is not None:   # two different periods of one day whose times overlap
            by_day = defaultdict(dict)
            for r in rows:
                if max(i_d, i_p, i_s, i_e) < len(r):
                    a, b = official._minutes(str(r[i_s]).strip()), official._minutes(str(r[i_e]).strip())
                    if a is not None and b is not None:
                        by_day[str(r[i_d]).strip()].setdefault(str(r[i_p]).strip(), (a, b))
            clash = []
            for day, per in by_day.items():
                seq = sorted(per.items(), key=lambda kv: kv[1])
                clash += [f"{day} คาบ {p1} ({per[p1][0] // 60:02d}:{per[p1][0] % 60:02d}-{per[p1][1] // 60:02d}:{per[p1][1] % 60:02d}) ซ้อนกับคาบ {p2}"
                          for (p1, _t1), (p2, t2) in zip(seq, seq[1:]) if t2[0] < per[p1][1]]
            if clash:
                out.append(_finding("warn", 2, "timeslot.csv", f"เวลาของคาบซ้อนกัน {len(clash)} จุด: " + "; ".join(clash[:3]),
                                    "แก้เวลาเริ่ม/จบในไฟล์ให้คาบไม่ทับกัน (ระบบใช้เลขคาบในการจัด ไม่ได้ใช้เวลา แต่ตารางที่พิมพ์จะแสดงเวลาที่ซ้อนกัน)", code="timeslot_overlap"))

    out += readiness(prob)
    # feasibility on the merged data (any format): can this ever fit?
    out += feasibility(prob)
    return out


def readiness(prob) -> list[dict]:
    """What the scoring sheet needs that the files may not give, told at import so the organiser knows WHICH file to fix:
    a field for the scout subject, an advisor who is allowed to teach it, and which department is the computer one."""
    from .model import is_computer_dept
    out: list[dict] = []
    scouts = [c for c in prob.courses.values() if "ลูกเสือ" in (c.subject or "")]
    if scouts:
        if not any("สนาม" in (r.type + r.name) for r in prob.rooms.values()):
            names = sorted({c.subject for c in scouts})
            out.append(_finding("warn", 2, "room.csv", f"วิชาลูกเสือ ({', '.join(names[:2])}) ต้องเรียนที่สนาม แต่ room.csv ไม่มีห้องที่ชนิดหรือชื่อเป็น “สนาม”",
                                "เพิ่มห้องสนามใน room.csv (ชนิด สนาม) หรือพิมพ์ในหน้าเงื่อนไขว่า “ห้อง … เป็นสนาม” ไม่งั้นตรวจข้อสนามไม่ได้ และวิชาลูกเสือจะลงห้องเรียนทั่วไป", code="scout_no_field"))
        bad = []
        for c in scouts:
            g = prob.groups.get(c.group_id)
            adv = list(g.advisors) if g else []
            if not adv:
                bad.append(f"{c.subject} ({g.name if g else c.group_id}): ไม่รู้ครูที่ปรึกษา")
            elif not any(a in (c.candidates or []) for a in adv):
                who = ", ".join(prob.teachers[a].name for a in adv if a in prob.teachers)
                have = ", ".join(prob.teachers[t].name for t in (c.candidates or [])[:2] if t in prob.teachers) or "ไม่มี"
                bad.append(f"{c.subject} ({g.name if g else c.group_id}): ครูที่ปรึกษา {who} ไม่อยู่ใน teach.csv ของวิชานี้ (มีแต่ {have})")
        if bad:
            out.append(_finding("warn", 2, "teach.csv", f"วิชาลูกเสือ {len(bad)} รายการที่ครูที่ปรึกษาสอนไม่ได้ตามข้อมูล: " + "; ".join(bad[:3]),
                                "เพิ่มแถวครูที่ปรึกษาของวิชานั้นใน teach.csv ไม่งั้นข้อ “ครูผู้สอนต้องเป็นครูที่ปรึกษา” เป็นไปไม่ได้ ระบบจะไม่ให้ครูอื่นสอนแทนเอง", code="scout_advisor_cannot_teach"))
    depts: dict = {}
    for t in prob.teachers.values():
        if t.dept:
            depts[t.dept] = depts.get(t.dept, 0) + 1
    if depts:
        comp = sorted(d for d in depts if is_computer_dept(d))
        out.append(_finding("info", 2, "teacher.csv", "แผนกครูที่อ่านได้: " + ", ".join(f"{d} {n} คน" for d, n in list(depts.items())[:5]) +
                            (f" · ถือเป็นแผนกคอมพิวเตอร์: {', '.join(comp)}" if comp else " · ไม่มีแผนกที่ชื่อเข้ากับ คอมพิวเตอร์/สารสนเทศ/IT จึงตรวจข้อ “ครูแผนกคอมพิวเตอร์สอนทุกวัน” ไม่ได้")))
    return out


def registered_groups(found) -> set:
    h, rows, _ = found["register"]
    i = official._col(h, "group_id")
    return {str(r[i]).strip() for r in rows if i is not None and i < len(r) and str(r[i]).strip()}


def _capacity(cfg, per_day_cap, unavailable, weekly_cap=None) -> int:
    """Most periods one teacher or group can hold in a week: for each day, the smaller of the daily cap and the free
    schedulable periods that day (breaks, closed times and own unavailability removed), summed over the days.
    Summing day by day matters: a day that is closed entirely removes at most one day's capacity, not more."""
    total = 0
    for d in range(cfg.days):
        free = sum(1 for p in range(cfg.periods)
                   if not cfg.is_break(p) and (d, p) not in unavailable and (d, p) not in cfg.blocked)
        total += min(per_day_cap, free)
    return total if weekly_cap is None else min(total, weekly_cap)


def _teacher_packing_max(prob, tid, courses, limit=1.0):
    """Most periods this teacher could teach if nobody else existed: whole blocks placed on free, non-break slots,
    within the daily and weekly caps. A relaxation (rooms and groups ignored except the group's own closed times), so
    when the proven maximum is below the teacher's load the data truly cannot be completed. Returns None unless the
    solver proved optimality."""
    from ortools.sat.python import cp_model
    cfg = prob.config
    t = prob.teachers[tid]
    m = cp_model.CpModel()
    day_len = {d: [] for d in range(cfg.days)}
    cover = {}
    objective = []
    for c in courses:
        g = prob.groups.get(c.group_id)
        block = max(1, c.block)
        lengths = piece_lengths(c.periods, c.block)
        for i, ln in enumerate(lengths):
            xs = []
            for d in range(cfg.days):
                for s in range(cfg.periods):
                    if i == 0 and c.pin and (d, s) != tuple(c.pin):
                        continue
                    if not cfg.can_start_block(s, ln):
                        continue
                    slots = [(d, s + k) for k in range(ln)]
                    bad = t.unavailable | cfg.blocked | c.forbid | (g.unavailable if g else set())
                    if any(x in bad for x in slots):
                        continue
                    v = m.NewBoolVar("")
                    xs.append(v)
                    day_len[d].append((v, ln))
                    for x in slots:
                        cover.setdefault(x, []).append(v)
            y = m.NewBoolVar("")
            m.Add(sum(xs) == y) if xs else m.Add(y == 0)
            objective.append(ln * y)
    for vs in cover.values():
        m.Add(sum(vs) <= 1)
    for d, items in day_len.items():
        if items:
            m.Add(sum(v * ln for v, ln in items) <= t.max_per_day)
    if t.max_per_week is not None:
        m.Add(sum(v * ln for items in day_len.values() for v, ln in items) <= t.max_per_week)
    m.Maximize(sum(objective))
    sv = cp_model.CpSolver()
    sv.parameters.max_time_in_seconds = limit
    sv.parameters.num_workers = 1
    if sv.Solve(m) != cp_model.OPTIMAL:
        return None
    return int(round(sv.ObjectiveValue()))


def _max_possible_load(prob, t) -> int:
    """Most periods a teacher could ever be given: the courses already theirs plus every course they are allowed to take over."""
    n = 0
    for c in prob.courses.values():
        if c.teacher_id == t.id and not (c.candidates and c.auto_teacher):
            n += c.periods
        elif t.id in (c.candidates or []):
            n += c.periods
    return n


def _max_sessions(prob, t) -> int:
    """Most separate class blocks a teacher could have in a week (a block cannot be split, so teaching on N days needs N blocks)."""
    n = 0
    for c in prob.courses.values():
        if (c.teacher_id == t.id and not (c.candidates and c.auto_teacher)) or t.id in (c.candidates or []):
            n += len(piece_lengths(c.periods, c.block))
    return n


def _rule_feasibility(prob, tload) -> list[dict]:
    """Proofs for the rules the admin added (minimum hours, every day, room types). Necessary conditions only."""
    out = []
    cfg = prob.config
    demand = sum(c.periods for c in prob.courses.values())
    mins = [t for t in prob.teachers.values() if t.min_per_week]
    if mins:
        need = sum(t.min_per_week for t in mins)
        if need > demand:
            out.append(_finding("error", 3, "เงื่อนไขที่เพิ่ม", f"ชั่วโมงสอนขั้นต่ำรวมของครู {len(mins)} คน ({need} คาบ) มากกว่าคาบเรียนทั้งหมดในข้อมูล ({demand} คาบ) ทำให้ครบทุกคนไม่ได้ ตารางแบบไหนก็ทำไม่ได้",
                                "ลดขั้นต่ำ หรือลดจำนวนครูที่ถูกกำหนด หรือเพิ่มวิชา/กลุ่มเรียน", code="condition_infeasible", source="condition"))
        short = []
        for t in mins:
            cap = _capacity(cfg, min(t.max_per_day, cfg.usable_periods), t.unavailable, t.max_per_week)
            most = min(cap, _max_possible_load(prob, t))
            if most < t.min_per_week:
                short.append(f"{t.name} ต้อง ≥ {t.min_per_week} แต่ได้สูงสุด {most} (" + ("เวลาว่างของครู" if cap < _max_possible_load(prob, t) else "วิชาที่สอนได้ตามข้อมูล") + "จำกัด)")
        if short:
            out.append(_finding("error", 3, "เงื่อนไขที่เพิ่ม", f"{len(short)} ครูได้ชั่วโมงสอนไม่ถึงขั้นต่ำแน่นอน: " + "; ".join(short[:3]),
                                "ลดขั้นต่ำ เปิดสิทธิ์ให้ครูสอนวิชาเพิ่มใน teach.csv หรือขยายเวลาของครู", code="condition_infeasible", source="condition"))
    for t in prob.teachers.values():
        if not t.every_day:
            continue
        free_days = sum(1 for d in range(cfg.days) if any(not cfg.is_break(p) and (d, p) not in t.unavailable and (d, p) not in cfg.blocked for p in range(cfg.periods)))
        sessions = _max_sessions(prob, t)
        if free_days < cfg.days or sessions < cfg.days:
            out.append(_finding("error", 3, "เงื่อนไขที่เพิ่ม", f"ครู {t.name} ต้องสอนทุกวัน ({cfg.days} วัน) แต่" + (f"มีเวลาว่างแค่ {free_days} วัน" if free_days < cfg.days
                                else f"สอนได้สูงสุด {sessions} ช่วงเรียนต่อสัปดาห์ (หนึ่งช่วงแบ่งข้ามวันไม่ได้) น้อยกว่า {cfg.days} วัน"),
                                "ขยายเวลาว่างของครู เพิ่มวิชาที่ครูสอนได้ หรือแบ่งวิชาเป็นช่วงสั้นลง", code="condition_infeasible", source="condition"))
    by_joint = defaultdict(list)
    for c in prob.courses.values():
        if c.joint:
            by_joint[c.joint].append(c)
    for tag, cs in by_joint.items():   # a joint class meets all groups at once, so every group needs a different teacher
        if prob.joint_one_teacher(tag):
            fixed = {c.teacher_id for c in cs if c.teacher_id and not (c.candidates and c.auto_teacher)}
            common = set.intersection(*[set(c.candidates) if c.candidates else ({c.teacher_id} if c.teacher_id else set()) for c in cs]) if cs else set()
            if len(fixed) > 1 or (not fixed and not common):
                out.append(_finding("error", 3, "เงื่อนไขที่เพิ่ม", f"วิชาเรียนรวม {cs[0].subject}: ทุกกลุ่มเรียนพร้อมกันกับครูคนเดียว แต่ " + ("ถูกกำหนดครูต่างกัน" if len(fixed) > 1 else "ไม่มีครูที่สอนได้ทุกกลุ่ม"),
                                    "ให้ทุกกลุ่มใช้ครูคนเดียวกัน หรือเพิ่มครูที่สอนวิชานี้ได้ใน teach.csv", code="joint_teachers", source="condition"))
            continue
        fixed = [c.teacher_id for c in cs if c.teacher_id and not (c.candidates and c.auto_teacher)]
        pool = {t for c in cs for t in (c.candidates if c.candidates else [c.teacher_id]) if t}
        if len(set(fixed)) < len(fixed):
            out.append(_finding("error", 3, "เงื่อนไขที่เพิ่ม", f"วิชาเรียนรวม {cs[0].subject}: ครูคนเดียวกันถูกกำหนดสอนมากกว่าหนึ่งกลุ่ม แต่ทุกกลุ่มเรียนพร้อมกัน ต้องเป็นครูคนละคน", "แก้ครูผู้สอนในข้อมูลให้ต่างกันทุกกลุ่ม", code="joint_teachers", source="condition"))
        elif len(pool) < len(cs):
            out.append(_finding("error", 3, "เงื่อนไขที่เพิ่ม", f"วิชาเรียนรวม {cs[0].subject} มี {len(cs)} กลุ่ม แต่มีครูที่สอนได้แค่ {len(pool)} คน (ต้องคนละคนเพราะทุกกลุ่มเรียนพร้อมกัน)", "เพิ่มครูที่สอนวิชานี้ได้ใน teach.csv", code="joint_teachers", source="condition"))
    missing = sorted({c.room_type for c in prob.courses.values() if not prob.compatible_rooms(c)})
    if missing:
        out.append(_finding("error", 3, "เงื่อนไขที่เพิ่ม", f"วิชาที่ต้องใช้ห้องชนิด {', '.join(missing[:3])} แต่ไม่มีห้องชนิดนี้ที่จุกลุ่มเรียนได้ในข้อมูล",
                            "บอกว่าห้องไหนเป็นห้องชนิดนี้ (เช่น ห้อง 6204 เป็นห้องคอมพิวเตอร์) หรือเปลี่ยนชนิดห้องของวิชา", code="room_type_missing", source="condition"))
    return out


def feasibility(prob) -> list[dict]:
    """Necessary conditions only: if one of these fails the data truly cannot be placed completely.
    (Passing them does not prove it fits; the solver decides that.)"""
    out: list[dict] = []
    cfg = prob.config
    load, tload = Counter(), Counter()
    shared_t = prob.joint_followers()
    for c in prob.courses.values():
        load[c.group_id] += c.periods
        if c.teacher_id and not (c.candidates and c.auto_teacher) and c.id not in shared_t:   # an engine-chosen teacher can still change: no proof from it
            tload[c.teacher_id] += c.periods
    gcap = {}
    for gid, n in load.items():
        g = prob.groups.get(gid)
        cap = _capacity(cfg, cfg.group_max_per_day or cfg.usable_periods, g.unavailable if g else set())
        if n > cap:
            gcap[g.name if g else gid] = (n, cap)
    if gcap:
        name, (n, cap) = max(gcap.items(), key=lambda kv: kv[1][0] - kv[1][1])
        out.append(_finding("error", 3, "รวมไฟล์", f"{len(gcap)} กลุ่มมีคาบเรียนมากกว่าที่ช่วงเวลาเปิดให้เรียนได้: {name} มี {n} คาบ แต่เรียนได้สูงสุด {cap} คาบ",
                            "จัดครบไม่ได้แน่นอน ต้องลดคาบของวิชาในกลุ่มนั้น หรือเปิดเวลาเพิ่ม",
                            code="capacity_group", share=sum(n - cap for n, cap in gcap.values()) / max(1, sum(c.periods for c in prob.courses.values()))))
    tcap = {}
    for tid, n in tload.items():
        t = prob.teachers.get(tid)
        if t is None:
            continue
        cap = _capacity(cfg, min(t.max_per_day, cfg.usable_periods), t.unavailable, t.max_per_week)
        if n > cap:
            tcap[t.name] = (n, cap)
    # Stronger, still necessary: a teacher's whole blocks must fit the free slots (sums alone miss "three 4-period
    # blocks, two free days"). Bounded total time; a teacher whose proof does not finish is simply not claimed.
    import time
    deadline = time.monotonic() + 8.0
    by_teacher: dict = {}
    for c in prob.courses.values():
        if c.teacher_id in prob.teachers and c.periods and not (c.candidates and c.auto_teacher) and c.id not in shared_t:
            by_teacher.setdefault(c.teacher_id, []).append(c)
    for tid, cs in by_teacher.items():
        t = prob.teachers[tid]
        if t.name in tcap or time.monotonic() > deadline:
            continue
        best = _teacher_packing_max(prob, tid, cs, limit=min(1.0, max(0.1, deadline - time.monotonic())))
        if best is not None and best < tload[tid]:
            tcap[t.name] = (tload[tid], best)
    if tcap:
        name, (n, cap) = max(tcap.items(), key=lambda kv: kv[1][0] - kv[1][1])
        out.append(_finding("error", 3, "รวมไฟล์", f"{len(tcap)} ครูถูกกำหนดสอนมากกว่าเวลาที่สอนได้จริง: {name} สอน {n} คาบ แต่สอนได้สูงสุด {cap} คาบ (หลังหักเวลาไม่ว่างและเพดานต่อวัน)",
                            "จัดครบไม่ได้แน่นอน ต้องย้ายวิชาไปครูคนอื่น หรือขยายเวลาของครู",
                            code="capacity_teacher", share=sum(n - cap for n, cap in tcap.values()) / max(1, sum(c.periods for c in prob.courses.values()))))
    out += _rule_feasibility(prob, tload)
    if not out:
        out.append(_finding("ok", 3, "รวมไฟล์", "ตรวจเบื้องต้นแล้ว ไม่พบกลุ่มหรือครูที่คาบเกินเวลาที่สอนได้ (ผ่านเงื่อนไขขั้นต่ำ ตัวจัดตารางจะตัดสินว่าลงครบหรือไม่)"))
    return out


def relax_minimums(prob, seed: int = 0) -> list[tuple]:
    """What the teachers' minimum weekly hours can honestly be lowered to, so that every one of them can be met together.
    Returns [(teacher, old_min, new_min)] for the teachers whose minimum has to come down (the problem itself is not changed).
    Step 1: nobody's minimum is above what their own time and the subjects they may teach allow. Step 2: the teachers are assigned
    on a copy with those minimums; a minimum is then lowered to the hours its teacher really got, so a timetable that meets all of
    them exists as far as the teachers' hours go."""
    import copy
    from .assign import assign_teachers
    cfg = prob.config
    new = {}
    for t in prob.teachers.values():
        if not t.min_per_week:
            continue
        cap = _capacity(cfg, min(t.max_per_day, cfg.usable_periods), t.unavailable, t.max_per_week)
        new[t.id] = min(t.min_per_week, cap, _max_possible_load(prob, t))
    work = copy.deepcopy(prob)
    for tid, v in new.items():
        work.teachers[tid].min_per_week = v or None
    assign_teachers(work, seed=seed, time_limit=8.0)
    load: dict = defaultdict(int)
    for c in work.courses.values():
        load[c.teacher_id] += c.periods
    for tid in list(new):
        new[tid] = min(new[tid], load.get(tid, 0))
    return [(prob.teachers[tid], prob.teachers[tid].min_per_week, v) for tid, v in new.items() if v != prob.teachers[tid].min_per_week]
