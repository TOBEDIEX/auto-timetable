"""The same printed form as an Excel workbook, laid out like the college's own spreadsheets: one sheet per teacher / class / room,
a fine grid of narrow columns (4 per period), merged cells for titles, blocks that span periods, and the signature lines.

Layout (columns): the period number p (1..N) starts at column `pre_end + 4*(p-1)`; the first subject table starts at the column of period 4
and the second 18 columns later; the teacher form has a 3-column "ก่อนคาบแรก", the class form 2. Rows: 0-9 header and subject tables
(row 10 is a thin spacer), 11-12 the grid's header, then 4 rows per day (code / class or teacher (2 rows) / [room]), then the signatures.
"""
from __future__ import annotations

import io
import os
import re

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, Side
from openpyxl.utils import get_column_letter

from . import report_pdf as rp
from .model import DAY_NAMES

FONT = "TH SarabunPSK"   # the font of the college's own spreadsheets (Windows/Office with Thai fonts); Excel substitutes another if it is missing
THIN, MED = Side(style="thin"), Side(style="medium")


def _sheet_name(prob, view: str, ent_id: str, used: set) -> str:
    if view == "teacher":
        name = re.sub(r"^(?:นางสาว|น\.ส\.|นาง|นาย|ครู|อาจารย์|อ\.|ดร\.)\s*", "", prob.teachers[ent_id].name).split()[0] if prob.teachers[ent_id].name.strip() else ent_id
    elif view == "group":
        name = prob.groups[ent_id].name
    else:
        name = prob.rooms[ent_id].name
    name = re.sub(r"[\\/?*\[\]:]", "_", name).strip() or ent_id
    name, n = name[:31], 2
    while name.lower() in used:
        suffix = f" ({n})"
        name, n = name[:31 - len(suffix)] + suffix, n + 1
    used.add(name.lower())
    return name


class _Sheet:
    def __init__(self, ws):
        self.ws = ws

    def put(self, r, c, value="", r2=None, c2=None, size=12, bold=False, h="center", wrap=False, border=None):
        """Write `value` into the cell (row r, column c; 0-based) merged to (r2, c2) inclusive; border = 'tblr' letters of the sides to draw."""
        ws = self.ws
        r2, c2 = r if r2 is None else r2, c if c2 is None else c2
        if (r2, c2) != (r, c):
            ws.merge_cells(start_row=r + 1, start_column=c + 1, end_row=r2 + 1, end_column=c2 + 1)
        cell = ws.cell(row=r + 1, column=c + 1, value=value if value != "" else None)
        cell.font = Font(name=FONT, size=size, bold=bold)
        cell.alignment = Alignment(horizontal=h, vertical="center", wrap_text=wrap, shrink_to_fit=not wrap, indent=1 if h == "left" else 0)   # a long text shrinks instead of being cut
        if border:
            for rr in range(r, r2 + 1):
                for cc in range(c, c2 + 1):
                    ws.cell(row=rr + 1, column=cc + 1).border = Border(
                        left=THIN if "l" in border and cc == c else None, right=THIN if "r" in border and cc == c2 else None,
                        top=THIN if "t" in border and rr == r else None, bottom=THIN if "b" in border and rr == r2 else None)
        return cell

    def box(self, r, c, r2, c2, side=MED):
        """A heavy outline around a block of cells (the cells keep their own thin lines)."""
        for rr in range(r, r2 + 1):
            for cc in range(c, c2 + 1):
                cell = self.ws.cell(row=rr + 1, column=cc + 1)
                b = cell.border
                cell.border = Border(left=side if cc == c else b.left, right=side if cc == c2 else b.right,
                                     top=side if rr == r else b.top, bottom=side if rr == r2 else b.bottom)


def _fill(ws, prob, placements, view, ent, meta):
    team = view == "teacher"
    cfg = prob.config
    n = cfg.periods
    pre_w = 3 if team else 2
    p0 = 3 + pre_w                          # first column of period 1
    pc = lambda p: p0 + 4 * p               # first column of period p (0-based)
    a0 = pc(3)                              # the first subject table starts at period 4
    b0 = a0 + 18
    last_col = max(pc(n) - 1, b0 + 17)
    for c in range(last_col + 1):
        ws.column_dimensions[get_column_letter(c + 1)].width = 3.0   # the college's sheet uses 2.4 with its Thai font; a little wider keeps other fonts readable
    S = _Sheet(ws)
    fa = rp.facts(prob, view, ent["id"])
    subs = rp.subjects_of(prob, placements, view, ent["id"])

    # ---- left box
    S.put(0, 3, meta.get("college", ""), 1, a0 - 1, 14)
    S.put(2, 3, fa["title"], None, a0 - 1, 14)
    S.put(3, 3, f"ตารางที่ {meta.get('table_no') or 1} {rp._date_range(meta)}".strip(), None, a0 - 1, 14)
    S.put(5, 0, "ภาคเรียน", None, 3, h="left", border="l")
    S.put(5, 4, meta.get("term", ""), h="left")
    S.put(5, 5, "ปีการศึกษา", None, 7, h="left")
    S.put(5, 9, meta.get("year", ""), None, 11, h="left")
    shown = [(l, v) for l, v in fa["rows"] if l and not (view == "group" and l == "รหัสกลุ่มเรียน")]   # the class sheet of the college has no code row
    for i, (label, val) in enumerate(shown):
        S.put(6 + i, 0, label, None, 3, h="left", border="l")
        S.put(6 + i, 4, val, None, a0 - 2, h="left")
    for r in range(5, 10):
        ws.cell(row=r + 1, column=1).border = Border(left=MED)

    # ---- the two subject tables
    def head(c0):
        for label, w0, w1 in (("รหัสวิชา", 0, 3), ("ชื่อวิชา", 4, 13), ("ท", 14, 14), ("ป", 15, 15), ("น", 16, 16), ("ช", 17, 17)):
            S.put(0, c0 + w0, label, None, c0 + w1, bold=False, border="ltrb")

    def row(c0, r, vals, bold=False, name_h="left"):
        for (v, w0, w1), h in zip(((vals[0], 0, 3), (vals[1], 4, 13), (vals[2], 14, 14), (vals[3], 15, 15), (vals[4], 16, 16), (vals[5], 17, 17)),
                                  ("center", name_h, "center", "center", "center", "center")):
            S.put(r, c0 + w0, v, None, c0 + w1, bold=bold, h=h, border="ltrb")

    head(a0)
    head(b0)
    n_right = 4 if team else 8
    fmt = lambda s: (s["code"], s["name"], s["th"] if s["known"] else "", s["pr"] if s["known"] else "", s["cr"] or "", s["hrs"])
    for i in range(1, 10):
        row(a0, i, fmt(subs[i - 1]) if i - 1 < len(subs) else ("", "", "", "", "", ""))
    rest = subs[9:9 + n_right]
    if team:
        for i in range(1, 5):
            row(b0, i, fmt(rest[i - 1]) if i - 1 < len(rest) else ("", "", "", "", "", ""))
        hours = rp.level_hours(prob, ent["id"])
        for k, (label, w0, w1) in enumerate((("ระดับ", 0, 5), ("ใน", 6, 9), ("นอก", 10, 13), ("จำนวนชั่วโมง", 14, 17))):
            S.put(5, b0 + w0, label, None, b0 + w1, border="ltrb")
        for i, lv in enumerate([x for x, _ in rp.LEVELS] + ["รวม"]):
            vals = (lv, "-", "-", sum(hours.values()) if lv == "รวม" else hours[lv])
            for (v, (w0, w1)) in zip(vals, ((0, 5), (6, 9), (10, 13), (14, 17))):
                S.put(6 + i, b0 + w0, v, None, b0 + w1, border="ltrb")
    else:
        for i in range(1, 10):
            row(b0, i, fmt(rest[i - 1]) if i - 1 < len(rest) else ("", "", "", "", "", ""))
        tot = [sum(s[k] for s in subs) if any(s["known"] for s in subs) else "" for k in ("th", "pr", "cr")] + [sum(s["hrs"] for s in subs)]
        S.put(9, b0, "รวม", None, b0 + 13, bold=True, border="ltrb")     # "รวม" across the code and name columns, the sums under ท ป น ช
        for k, v in enumerate(tot):
            S.put(9, b0 + 14 + k, v, bold=True, border="ltrb")
    S.box(0, 0, 9, a0 - 1)
    ws.row_dimensions[11].height = 2.5

    # ---- the week grid
    from .views import grid
    g = grid(prob, placements, view, ent["id"])
    S.put(11, 0, "วัน/คาบ/เวลา", 12, 2, border="ltb")
    S.put(11, 3, "ก่อนคาบแรก", 12, p0 - 1, border="ltb")
    for p in range(n):
        S.put(11, pc(p), p + 1, None, pc(p) + 3, border="ltrb")
        S.put(12, pc(p), g["times"][p], None, pc(p) + 3, border="ltrb")
    for d in range(cfg.days):
        r = 13 + 4 * d
        dn = DAY_NAMES[d] if d < len(DAY_NAMES) else str(d + 1)
        S.put(r, 0, "วัน" + dn, r + 3, 2, border="ltb")
        S.put(r, 3, "", r + 3, p0 - 1, border="ltb")
        p = 0
        while p < n:
            info = g["cells"][d][p]
            if p in g["breaks"]:
                S.put(r, pc(p), "พัก", r + 3, pc(p) + 3, border="ltrb")
                p += 1
            elif info:
                span = max(1, info["length"])
                c1, c2 = pc(p), pc(p + span) - 1
                lines = rp._cell_lines(view, info)
                S.put(r, c1, lines[0], r, c2, border="lt")
                S.put(r + 1, c1, lines[1], r + 2, c2, wrap=True, border="l")
                S.put(r + 3, c1, lines[2], r + 3, c2, border="lb")
                for rr in range(r, r + 4):
                    ws.cell(row=rr + 1, column=c2 + 1).border = Border(right=THIN, left=ws.cell(row=rr + 1, column=c2 + 1).border.left,
                                                                       top=ws.cell(row=rr + 1, column=c2 + 1).border.top, bottom=ws.cell(row=rr + 1, column=c2 + 1).border.bottom)
                p += span
            else:
                p += 1
        for rr in range(r, r + 4):
            ws.row_dimensions[rr + 1].height = 15
    end = 13 + 4 * cfg.days - 1
    for c in range(0, pc(n)):   # close the grid: right edge and bottom edge
        cell = ws.cell(row=end + 1, column=c + 1)
        cell.border = Border(left=cell.border.left, right=cell.border.right, top=cell.border.top, bottom=THIN)
    for rr in range(11, end + 1):
        cell = ws.cell(row=rr + 1, column=pc(n))
        cell.border = Border(left=cell.border.left, right=THIN, top=cell.border.top, bottom=cell.border.bottom)

    # ---- signatures: four blocks across the sheet
    sr = end + 4
    w = (pc(n) - 2) // 4
    for i, (name, title) in enumerate(rp.signatories(meta, fa["dept"])):
        c1 = 1 + i * w
        c2 = c1 + w - 2
        S.put(sr, c1, "ลงชื่อ" + "." * 60, None, c2, 14, h="left")
        S.put(sr + 1, c1, f"({name})" if name else "(                                          )", None, c2, 14)
        S.put(sr + 2, c1, title, None, c2, 14)

    ws.sheet_view.showGridLines = False
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 1
    ws.page_margins.left = ws.page_margins.right = 0.3
    ws.page_margins.top = ws.page_margins.bottom = 0.4


def build(prob, placements, view: str = "group", ent_id: str | None = None, meta: dict | None = None, logo: str | None = None) -> bytes:
    """One workbook: a sheet for the chosen teacher / class / room, or for every one of them when ent_id is empty."""
    from openpyxl.worksheet.properties import PageSetupProperties
    from .views import entities
    meta = {**{"college": os.environ.get("TT_COLLEGE_NAME", "")}, **{k: v for k, v in (meta or {}).items() if v not in (None, "")}}
    wb = Workbook()
    wb.remove(wb.active)
    used: set = set()
    ents = [e for e in entities(prob, view) if ent_id in (None, "", e["id"])]
    for e in ents:
        ws = wb.create_sheet(_sheet_name(prob, view, e["id"], used))
        ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
        _fill(ws, prob, placements, view, e, meta)
        if logo and os.path.exists(logo):
            from openpyxl.drawing.image import Image as XlImage
            img = XlImage(logo)
            img.width = img.height = 62   # the top-left corner of the left box, as on the college's sheet
            ws.add_image(img, "A1")
    if not ents:
        wb.create_sheet("ไม่พบข้อมูล")
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
