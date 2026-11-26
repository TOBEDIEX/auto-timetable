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


def grid(prob: Problem, placements: list[Placement], view: str, ent_id: str) -> dict:
    cfg = prob.config
    cells = [[None for _ in range(cfg.periods)] for _ in range(cfg.days)]
    for pl in placements:
        if _entity_of(prob, pl, view) != ent_id:
            continue
        c = prob.courses[pl.course_id]
        info = {
            "course_id": c.id, "code": c.code or c.id, "subject": c.subject,
            "group": prob.groups[c.group_id].name, "teacher": prob.teachers[c.teacher_id].name,
            "room": prob.rooms[pl.room_id].name, "start": pl.start, "length": pl.length, "index": pl.index,
        }
        cells[pl.day][pl.start] = info
    unavailable = []
    if view == "teacher" and ent_id in prob.teachers:
        unavailable = sorted([list(x) for x in prob.teachers[ent_id].unavailable])
    return {
        "view": view, "id": ent_id,
        "days": [DAY_NAMES[d] for d in range(cfg.days)],
        "periods": [cfg.period_label(p) for p in range(cfg.periods)],
        "break_after": cfg.break_after, "breaks": sorted(cfg.break_set()),
        "times": [f"{cfg.time_of(p)}-{cfg.time_of(p + 1)}" for p in range(cfg.periods)],
        "cells": cells, "unavailable": unavailable,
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
    for name, fn in (("Sarabun", "Sarabun-Regular.ttf"), ("Sarabun-Bold", "Sarabun-Bold.ttf")):
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, os.path.join(fdir, fn)))
    h = ParagraphStyle("h", fontName="Sarabun-Bold", fontSize=15, leading=20)
    cs = ParagraphStyle("c", fontName="Sarabun", fontSize=6.5, leading=8, alignment=1)
    hs = ParagraphStyle("hh", fontName="Sarabun-Bold", fontSize=8, leading=10, alignment=1)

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
                    row.append(Paragraph(thaiwrap.paragraph_text(_text_for(view, info), cell_w, "Sarabun", 6.5), cs))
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
