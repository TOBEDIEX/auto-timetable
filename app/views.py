"""Turn placements into per-group / teacher / room grids, and export them."""
from __future__ import annotations

import csv
import io
import os
from collections import defaultdict

from . import thaiwrap
from .model import DAY_NAMES, DAY_SHORT, Placement, Problem

VIEWS = ("group", "teacher", "room")


def entities(prob: Problem, view: str) -> list[dict]:
    if view == "group":
        return [{"id": g.id, "name": g.name} for g in prob.groups.values()]
    if view == "teacher":
        return [{"id": t.id, "name": t.name} for t in prob.teachers.values()]
    if view == "room":
        return [{"id": r.id, "name": r.name} for r in prob.rooms.values()]
    raise ValueError(view)


def _entity_of(prob: Problem, pl: Placement, view: str) -> str:
    c = prob.courses[pl.course_id]
    return {"group": c.group_id, "teacher": c.teacher_id, "room": pl.room_id}[view]


def grid(prob: Problem, placements: list[Placement], view: str, ent_id: str, only: set = None) -> dict:
    """`only`: show exactly these courses (one student's own week, which may include another group's section)."""
    cfg = prob.config
    cells = [[None for _ in range(cfg.periods)] for _ in range(cfg.days)]
    for pl in placements:
        if (pl.course_id not in only) if only is not None else (_entity_of(prob, pl, view) != ent_id):
            continue
        c = prob.courses[pl.course_id]
        info = {
            "course_id": c.id, "code": c.code or c.id, "subject": c.subject,
            "group": prob.groups[c.group_id].name, "teacher": prob.teachers[c.teacher_id].name,
            "room": prob.rooms[pl.room_id].name, "start": pl.start, "length": pl.length, "index": pl.index,
        }
        old = cells[pl.day][pl.start]
        if old and view != "group" and old["index"] == info["index"] and old["length"] == info["length"] and old["group"] != info["group"] and old["subject"] == info["subject"]:
            info = {**old, "group": f"{old['group']} + {info['group']}"}   # one class taught to two groups together: one cell in the teacher's / room's week
        cells[pl.day][pl.start] = info
    unavailable = []
    if view == "teacher" and ent_id in prob.teachers:
        unavailable = sorted([list(x) for x in prob.teachers[ent_id].unavailable])
    elif view == "room" and ent_id in prob.rooms:
        unavailable = sorted([list(x) for x in prob.rooms[ent_id].unavailable])
    elif view == "group" and ent_id in prob.groups:
        unavailable = sorted([list(x) for x in prob.groups[ent_id].unavailable])
    return {
        "view": view, "id": ent_id,
        "days": [DAY_NAMES[d] for d in range(cfg.days)],
        "periods": [cfg.period_label(p) for p in range(cfg.periods)],
        "break_after": cfg.break_after, "breaks": sorted(cfg.break_set()),
        "times": [f"{cfg.time_of(p)}-{cfg.time_of(p + 1)}" for p in range(cfg.periods)],
        "cells": cells, "unavailable": unavailable, "closed": sorted([list(x) for x in cfg.blocked]),
        # the sections workbook numbers teaching periods only (lunch has no number); the screen counts lunch as a period
        "file_no": [None if cfg.is_break(p) else p + 1 - sum(cfg.is_break(q) for q in range(p)) for p in range(cfg.periods)] if prob.source_format == "sections" else None,
    }


def flat_rows(prob: Problem, placements: list[Placement]) -> list[list]:
    cfg = prob.config
    rows = []
    for pl in sorted(placements, key=lambda p: (p.day, p.start, p.course_id)):
        c = prob.courses[pl.course_id]
        t0 = cfg.time_of(pl.start)
        rows.append([DAY_NAMES[pl.day], pl.start + 1, pl.start + pl.length, t0, c.id, c.subject,
                     prob.groups[c.group_id].name, prob.teachers[c.teacher_id].name, prob.rooms[pl.room_id].name])
    return rows


FLAT_HEADERS = ["วัน", "คาบเริ่ม", "คาบสุดท้าย", "เวลาเริ่ม", "รหัสวิชา", "วิชา", "กลุ่มเรียน", "ครู", "ห้อง"]


def to_csv(prob, placements) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(FLAT_HEADERS)
    w.writerows(flat_rows(prob, placements))
    return ("﻿" + buf.getvalue()).encode("utf-8")


def _text_for(view, info):
    """Same four lines the college's printout uses: code, name, teacher/group, room."""
    if not info:
        return ""
    head = f"{info['code']}\n{info['subject']}\n"
    if view == "group":
        return head + f"{info['teacher']}\n{info['room']}"
    if view == "teacher":
        return head + f"{info['group']}\n{info['room']}"
    return head + f"{info['group']}\n{info['teacher']}"


def to_xlsx(prob, placements) -> bytes:
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "รายการทั้งหมด"
    ws.append(FLAT_HEADERS)
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in flat_rows(prob, placements):
        ws.append(r)
    for col, wd in zip("ABCDEFGHI", (10, 9, 11, 10, 10, 30, 14, 18, 12)):
        ws.column_dimensions[col].width = wd
    names = {"group": "ตารางกลุ่มเรียน", "teacher": "ตารางครู", "room": "ตารางห้อง"}
    fill = PatternFill("solid", fgColor="DCEFEF")
    for view in VIEWS:
        sh = wb.create_sheet(names[view])
        row = 1
        for e in entities(prob, view):
            g = grid(prob, placements, view, e["id"])
            sh.cell(row=row, column=1, value=f"{e['name']} ({e['id']})").font = Font(bold=True, size=12)
            row += 1
            sh.cell(row=row, column=1, value="วัน/คาบ").font = Font(bold=True)
            for p, lab in enumerate(g["periods"]):
                sh.cell(row=row, column=2 + p, value=lab).font = Font(bold=True)
            row += 1
            for d, dn in enumerate(g["days"]):
                sh.cell(row=row, column=1, value=dn).font = Font(bold=True)
                p = 0
                while p < prob.config.periods:
                    info = g["cells"][d][p]
                    if p in g["breaks"]:
                        sh.cell(row=row, column=2 + p, value="พัก").alignment = Alignment(horizontal="center", vertical="center")
                        p += 1
                        continue
                    cell = sh.cell(row=row, column=2 + p, value=_text_for(view, info))
                    cell.alignment = Alignment(wrap_text=True, vertical="top")
                    step = 1
                    if info:
                        cell.fill = fill
                        if info["length"] > 1:
                            sh.merge_cells(start_row=row, start_column=2 + p, end_row=row,
                                           end_column=1 + p + info["length"])
                            step = info["length"]
                    p += step
                sh.row_dimensions[row].height = 34
                row += 1
            row += 1
        sh.column_dimensions["A"].width = 12
        for p in range(prob.config.periods):
            sh.column_dimensions[openpyxl.utils.get_column_letter(2 + p)].width = 22
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def to_pdf(prob, placements, view: str = "group", ent_id: str | None = None) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    fdir = os.path.join(os.path.dirname(__file__), "fonts")
    from . import fontsel
    face = fontsel.active()   # TH Sarabun when its files are in app/fonts, else the bundled Sarabun
    k = face.scale
    h = ParagraphStyle("h", fontName=face.bold, fontSize=15 * k, leading=20 * k)
    cs = ParagraphStyle("c", fontName=face.regular, fontSize=6.5 * k, leading=8 * k, alignment=1)
    hs = ParagraphStyle("hh", fontName=face.bold, fontSize=8 * k, leading=10 * k, alignment=1)

    col_w = (landscape(A4)[0] - 48 - 52) / prob.config.periods
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=24, rightMargin=24, topMargin=24, bottomMargin=24)
    ents = [e for e in entities(prob, view) if ent_id in (None, "", e["id"])]
    kind = {"group": "กลุ่มเรียน", "teacher": "ครู", "room": "ห้อง"}[view]
    story = []
    for i, e in enumerate(ents):
        g = grid(prob, placements, view, e["id"])
        story.append(Paragraph(f"ตารางสอน {kind}: {e['name']}", h))
        story.append(Spacer(1, 6))
        data = [[Paragraph("วัน / คาบ", hs)] + [Paragraph(f"- {i + 1} -<br/>{g['times'][i]}", hs) for i in range(len(g["periods"]))]]
        style = [("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#8aa")),
                 ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#dcefef")),
                 ("BACKGROUND", (0, 1), (0, -1), colors.HexColor("#dcefef")),
                 ("VALIGN", (0, 0), (-1, -1), "TOP")]
        for d in range(prob.config.days):
            row = [Paragraph(g["days"][d], hs)]
            p = 0
            while p < prob.config.periods:
                info = g["cells"][d][p]
                if p in g["breaks"]:
                    row.append(Paragraph("พัก", hs))
                    style.append(("BACKGROUND", (1 + p, 1 + d), (1 + p, 1 + d), colors.HexColor("#f0f3f6")))
                    style.append(("VALIGN", (1 + p, 1 + d), (1 + p, 1 + d), "MIDDLE"))
                    p += 1
                elif info:
                    cell_w = col_w * info["length"] - 8   # the cell's width minus its padding: lines are broken here, between words
                    row.append(Paragraph(thaiwrap.paragraph_text(_text_for(view, info), cell_w, face.regular, 6.5 * k), cs))
                    if info["length"] > 1:
                        style.append(("SPAN", (1 + p, 1 + d), (p + info["length"], 1 + d)))
                        row.extend([""] * (info["length"] - 1))
                    style.append(("BACKGROUND", (1 + p, 1 + d), (p + info["length"], 1 + d), colors.HexColor("#e8f3f3")))
                    p += info["length"]
                else:
                    row.append("")
                    p += 1
            data.append(row)
        colw = [52] + [col_w] * prob.config.periods
        tb = Table(data, colWidths=colw, rowHeights=[28] + [56] * prob.config.days)
        tb.setStyle(TableStyle(style))
        story.append(tb)
        if i < len(ents) - 1:
            story.append(PageBreak())
    if not story:
        story.append(Paragraph("ไม่พบข้อมูล", h))
    doc.build(story)
    return buf.getvalue()


def dashboard(prob: Problem, placements: list, view: str, ent_id: str, today: int = -1) -> dict:
    """The numbers behind one teacher's or one group's week: periods per day, the idle gaps, who / where / how many periods per subject, today's classes.
    Only what the timetable and the data say; nothing is estimated."""
    cfg = prob.config
    mine = [pl for pl in placements if _entity_of(prob, pl, view) == ent_id]
    per_day = [0] * cfg.days
    occupied = [set() for _ in range(cfg.days)]
    for pl in mine:
        for d, p in pl.slots():
            if d < cfg.days:
                per_day[d] += 1
                occupied[d].add(p)
    idle = 0
    first = last = None
    for d in range(cfg.days):
        if not occupied[d]:
            continue
        lo, hi = min(occupied[d]), max(occupied[d])
        idle += sum(1 for p in range(lo, hi + 1) if p not in occupied[d] and not cfg.is_break(p))
        first = lo if first is None else min(first, lo)
        last = hi if last is None else max(last, hi)
    by_course: dict = {}
    for pl in mine:
        by_course.setdefault(pl.course_id, []).append(pl)
    subjects = []
    for c in prob.courses.values():
        if (view == "teacher" and c.teacher_id != ent_id) or (view == "group" and c.group_id != ent_id):
            continue
        pls = by_course.get(c.id, [])
        rooms = sorted({prob.rooms[x.room_id].name for x in pls if x.room_id in prob.rooms})
        subjects.append({"code": c.code or c.id, "subject": c.subject, "periods": c.periods, "placed": sum(x.length for x in pls),
                         "other": prob.teachers[c.teacher_id].name if view == "group" and c.teacher_id in prob.teachers
                         else (prob.groups[c.group_id].name if c.group_id in prob.groups else ""), "rooms": rooms})
    classes_today = []
    if 0 <= today < cfg.days:
        for pl in sorted((x for x in mine if x.day == today), key=lambda x: x.start):
            c = prob.courses[pl.course_id]
            classes_today.append({"code": c.code or c.id, "subject": c.subject, "time": f"{cfg.time_of(pl.start)}-{cfg.time_of(pl.start + pl.length)}", "periods": pl.length,
                                  "room": prob.rooms[pl.room_id].name if pl.room_id in prob.rooms else "",
                                  "other": prob.teachers[c.teacher_id].name if view == "group" else prob.groups[c.group_id].name})
    out = {"view": view, "id": ent_id, "days": [DAY_NAMES[d] for d in range(cfg.days)], "per_day": per_day, "periods_week": sum(per_day),
           "demand": sum(s["periods"] for s in subjects), "days_used": sum(1 for n in per_day if n), "idle": idle,
           "first": cfg.time_of(first) if first is not None else "", "last": cfg.time_of(last + 1) if last is not None else "",
           "subjects": subjects, "today": classes_today, "today_name": DAY_NAMES[today] if 0 <= today < cfg.days else "",
           "busiest": DAY_NAMES[per_day.index(max(per_day))] if any(per_day) else ""}
    if view == "teacher":
        t = prob.teachers.get(ent_id)
        out["groups"] = len({c.group_id for c in prob.courses.values() if c.teacher_id == ent_id})
        out["rooms_used"] = len({pl.room_id for pl in mine})
        if t:
            out["limits"] = {"max_per_week": t.max_per_week, "min_per_week": t.min_per_week, "max_per_day": t.max_per_day}
    else:
        g = prob.groups.get(ent_id)
        out["teachers"] = len({c.teacher_id for c in prob.courses.values() if c.group_id == ent_id})
        out["rooms_used"] = len({pl.room_id for pl in mine})
        if g:
            out["size"] = g.size
            out["advisors"] = [prob.teachers[a].name for a in g.advisors if a in prob.teachers] or ([g.advisor_text] if g.advisor_text else [])
    return out


def college_dash(prob: Problem, placements: list, rubric_counts: dict | None = None) -> dict:
    """The numbers behind the dashboard at the top of the summary page: how complete the timetable is, each teacher's load against what their time
    allows, and how busy every day and period is for groups, teachers and rooms. All counted from the placements; nothing is estimated."""
    from .shortfall import teacher_capacity
    cfg = prob.config
    D, P = cfg.days, cfg.periods
    zero = lambda: [[0] * P for _ in range(D)]
    g_busy, t_busy, r_busy = zero(), zero(), zero()
    seen_t, seen_r = set(), set()
    t_load: dict = {}
    shared_t = prob.joint_followers()
    for pl in placements:
        c = prob.courses.get(pl.course_id)
        if not c:
            continue
        if c.id not in shared_t:
            t_load[c.teacher_id] = t_load.get(c.teacher_id, 0) + pl.length
        for d, p in pl.slots():
            if d >= D or p >= P:
                continue
            g_busy[d][p] += 1
            if (c.teacher_id, d, p) not in seen_t:
                seen_t.add((c.teacher_id, d, p))
                t_busy[d][p] += 1
            if (pl.room_id, d, p) not in seen_r:
                seen_r.add((pl.room_id, d, p))
                r_busy[d][p] += 1
    teachers = []
    for t in prob.teachers.values():
        n = t_load.get(t.id, 0)
        if not n and not any(c.teacher_id == t.id for c in prob.courses.values()):
            continue
        cap = teacher_capacity(prob, t.id)
        teachers.append({"id": t.id, "name": t.name, "periods": n, "capacity": cap,
                         "wanted": prob.teacher_periods(t.id)})
    teachers.sort(key=lambda x: (-x["periods"], x["name"]))
    breaks = [p for p in range(P) if cfg.is_break(p)]
    return {
        "days": [DAY_NAMES[d] for d in range(D)], "times": [cfg.time_of(p) for p in range(P)], "breaks": breaks,
        "groups": len(prob.groups), "rooms": len(prob.rooms), "teachers_n": len(prob.teachers),
        "heat": {"groups": g_busy, "teachers": t_busy, "rooms": r_busy},
        "teachers": teachers,
        "placed": sum(pl.length for pl in placements), "demand": sum(c.periods for c in prob.courses.values()),
        "rubric": rubric_counts,
    }
