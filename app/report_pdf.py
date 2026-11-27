"""The college's printed timetable form (one page per teacher / class / room), A4 landscape.

Teacher form ("ตารางสอนรายบุคคล"): header box, the table of subjects taught (รหัสวิชา, ชื่อวิชา, ท ป น ช) with the hours by level, then the
week grid (code / class / [room]). Class form ("ตารางเรียนนักเรียน นักศึกษา"): the same frame with the class's subjects and their totals;
the grid cells show code / teacher / [room]. Signatures at the bottom.

Only what the data holds is printed. A value the files do not give (qualification, special duties, dates, the signatories' names) is left
empty for the admin to fill in once (Problem.meta), never invented. ท = theory hours, ป = practice hours, น = credits, ช = hours a week.
"""
from __future__ import annotations

import io
import os
import re

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from . import fontsel, thaiwrap
from .model import DAY_NAMES

W, H = landscape(A4)
M = 18
CW = W - 2 * M
RH = 16.5           # one row of the subject tables
INK = colors.black
GREY = colors.HexColor("#555555")
LEVELS = (("ปวช.", r"^ปวช"), ("ปวส.", r"^ปวส"), ("ทล.บ.", r"^ทล\.?\s*บ"))

# the posts that sign the form in the sample; the names are the admin's to fill in
DEFAULT_TITLES = ("หัวหน้าแผนกวิชา{dept}", "หัวหน้างานพัฒนาหลักสูตรและการจัดการเรียนรู้", "รองผู้อำนวยการฝ่ายวิชาการ", "ผู้อำนวยการวิทยาลัย")


FACE = fontsel.active()   # replaced at the start of every build: the font files may have been added since


def _fonts():
    global FACE
    FACE = fontsel.active()


def _font(logical: str) -> str:
    return FACE.bold if logical.endswith("Bold") else FACE.regular


def _w(text: str, size: float, bold: bool = False) -> float:
    return stringWidth(text, FACE.bold if bold else FACE.regular, size * FACE.scale)


def _fit(text: str, font: str, size: float, width: float, floor: float = 5.5) -> tuple[str, float]:
    """The text on one line: smaller until it fits (down to `floor`), then cut with an ellipsis."""
    text = str(text or "")
    while size > floor and stringWidth(text, font, size) > width:
        size -= 0.25
    while len(text) > 1 and stringWidth(text, font, size) > width:
        text = text[:-2] + "…"
    return text, size


def _t(c, x, y_mid, text, font="Sarabun", size=8, align="l", width=None, color=INK):
    """Text vertically centred on y_mid (y up). align l / c / r relative to x; `width` = room to fit into."""
    font, size = _font(font), size * FACE.scale
    if width:
        text, size = _fit(text, font, size, width)
    c.setFont(font, size)
    c.setFillColor(color)
    y = y_mid - size * 0.33
    if align == "c":
        c.drawCentredString(x, y, text)
    elif align == "r":
        c.drawRightString(x, y, text)
    else:
        c.drawString(x, y, text)
    c.setFillColor(INK)


def _box(c, x, y_top, w, h, lw=0.5, fill=None):
    c.setLineWidth(lw)
    if fill is not None:
        c.setFillColor(fill)
    c.rect(x, y_top - h, w, h, stroke=1, fill=1 if fill is not None else 0)
    c.setFillColor(INK)


def _date_range(meta: dict) -> str:
    a, b = meta.get("date_from", ""), meta.get("date_to", "")
    return f"วันที่ {a} - {b}" if a and b else (f"วันที่ {a}" if a else "")


def _level_of(name: str) -> str | None:
    for label, pat in LEVELS:
        if re.match(pat, str(name or "").strip()):
            return label
    return None


def subjects_of(prob, placements, view: str, ent_id: str) -> list[dict]:
    """The subjects of one teacher / class / room, one row per subject code: code, name, ท ป น ช."""
    from .views import _entity_of
    placed = {pl.course_id for pl in placements if _entity_of(prob, pl, view) == ent_id}
    if view == "group":
        cs = [c for c in prob.courses.values() if c.group_id == ent_id]      # a class sees all its subjects, even one not placed
    elif view == "teacher":
        cs = [c for c in prob.courses.values() if c.teacher_id == ent_id]
    else:
        cs = [c for c in prob.courses.values() if c.id in placed]
    by: dict = {}
    for c in cs:   # one row per subject code (the hours of the subject, not summed over the classes that take it)
        if (c.code or c.id) in by:
            continue
        known = c.theory is not None or c.practice is not None
        by[c.code or c.id] = {"code": c.code or c.id, "name": c.subject, "th": c.theory or 0, "pr": c.practice or 0, "cr": c.credit or 0,
                              "hrs": ((c.theory or 0) + (c.practice or 0)) if known else c.periods, "known": known}
    return sorted(by.values(), key=lambda r: r["code"])


TITLES = {"teacher": "ตารางสอนรายบุคคล", "group": "ตารางเรียนนักเรียน นักศึกษา", "room": "ตารางการใช้ห้อง"}


def facts(prob, view: str, ent_id: str) -> dict:
    """What the left box says about this teacher / class / room: [(label, value)] and the department (for the first signature's title)."""
    t = prob.teachers.get(ent_id) if view == "teacher" else None
    grp = prob.groups.get(ent_id) if view == "group" else None
    room = prob.rooms.get(ent_id) if view == "room" else None
    adv = ""
    if grp:
        adv = ", ".join(prob.teachers[i].name for i in grp.advisors if i in prob.teachers) or grp.advisor_text
    rows = {
        "teacher": [("ครูผู้สอน", t.name if t else ""), ("วุฒิการศึกษา", t.qualification if t else ""), ("แผนกวิชา", t.dept if t else ""), ("หน้าที่พิเศษ", (t.duty or t.role) if t else "")],
        "group": [("รหัสกลุ่มเรียน", grp.id if grp else ""), ("กลุ่มเรียน", grp.name if grp else ""), ("ครูที่ปรึกษา", adv), ("จำนวน นร.-นศ.", f"{grp.size} คน" if grp else "")],
        "room": [("ห้อง", room.name if room else ""), ("ชนิดห้อง", room.type if room else ""), ("ความจุ", (str(room.capacity) + " คน") if room and room.capacity < 10 ** 5 else ""), ("", "")],
    }[view]
    dept = t.dept if t else ""
    if grp and not dept:
        dept = next((prob.teachers[i].dept for i in grp.advisors if i in prob.teachers and prob.teachers[i].dept), "")
    return {"title": TITLES[view], "rows": rows, "dept": dept}


def level_hours(prob, teacher_id: str) -> dict:
    """Hours a teacher teaches per level (the class's name says the level). In / out of the teacher's own department is not in the data."""
    hours = {lv: 0 for lv, _ in LEVELS}
    for cs in prob.courses.values():
        if cs.teacher_id == teacher_id and cs.group_id in prob.groups:
            lv = _level_of(prob.groups[cs.group_id].name)
            if lv:
                hours[lv] += cs.periods
    return hours


def signatories(meta: dict, dept: str) -> list[tuple[str, str]]:
    return [(meta.get(f"sign{i + 1}_name", ""), meta.get(f"sign{i + 1}_title") or DEFAULT_TITLES[i].format(dept=dept)) for i in range(4)]


def _cell_lines(view: str, info: dict) -> list[str]:
    if view == "teacher":
        return [info["code"], info["group"], f"[{info['room']}]"]
    if view == "group":
        return [info["code"], info["teacher"], f"[{info['room']}]"]
    return [info["code"], info["group"], info["teacher"]]


def _page(c, prob, placements, view, ent, meta, logo):
    from .views import grid
    cfg = prob.config
    g = grid(prob, placements, view, ent["id"])
    subs = subjects_of(prob, placements, view, ent["id"])
    team = view == "teacher"
    n_left = 9
    n_right = 4 if team else 8
    n_rows = max(n_left, len(subs) - n_right) if len(subs) > n_left + n_right else n_left
    rows_h = 1 + n_rows                       # header row + subject rows
    Hh = rows_h * RH
    top = H - M

    # ---- left box: titles and the facts about this teacher / class / room
    LW = 200
    _box(c, M, top, LW, Hh, 1.0)
    if logo:
        try:
            c.drawImage(logo, M + 6, top - 52, 46, 46, preserveAspectRatio=True, mask="auto")
        except Exception:
            pass
    fa = facts(prob, view, ent["id"])
    title = fa["title"]
    cx = M + 118
    slot = Hh / 8
    _t(c, cx, top - slot * 0.5, meta.get("college", ""), "Sarabun-Bold", 10, "c", LW - 70)
    _t(c, cx, top - slot * 1.5, title, "Sarabun-Bold", 9, "c", LW - 60)
    _t(c, cx, top - slot * 2.5, f"ตารางที่ {meta.get('table_no') or 1} {_date_range(meta)}".strip(), "Sarabun-Bold", 8, "c", LW - 50)
    y = top - slot * 3.5
    _t(c, M + 4, y, "ภาคเรียน", "Sarabun", 8.5)
    _t(c, M + 66, y, meta.get("term", ""), "Sarabun", 8.5, "l", 30)
    _t(c, M + 100, y, "ปีการศึกษา", "Sarabun", 8.5)
    _t(c, M + 150, y, meta.get("year", ""), "Sarabun", 8.5, "l", 46)
    for i, (label, val) in enumerate(fa["rows"]):
        y = top - slot * (4.5 + i)
        _t(c, M + 4, y, label, "Sarabun", 8.5)
        vx = max(M + 66, M + 4 + _w(label, 8.5) + 6)   # a longer label (a bigger font) pushes the value along instead of running into it
        _t(c, vx, y, val, "Sarabun", 8.5, "l", M + LW - vx - 4)

    # ---- the two subject tables
    BW = (CW - LW) / 2
    cols = (52, BW - 52 - 4 * 19, 19, 19, 19, 19)

    def head(x):
        xs = x
        for label, w in zip(("รหัสวิชา", "ชื่อวิชา", "ท", "ป", "น", "ช"), cols):
            _box(c, xs, top, w, RH, 0.5)
            _t(c, xs + w / 2, top - RH / 2, label, "Sarabun-Bold", 8, "c")
            xs += w

    def row(x, r, vals, bold=False, align_name="l"):
        xs = x
        for k, (v, w) in enumerate(zip(vals, cols)):
            _box(c, xs, top - RH * r, w, RH, 0.5)
            if v != "":
                if k == 0:
                    _t(c, xs + w / 2, top - RH * r - RH / 2, v, "Sarabun-Bold" if bold else "Sarabun", 8, "c", w - 3)
                elif k == 1:
                    _t(c, xs + (w / 2 if align_name == "c" else 3), top - RH * r - RH / 2, v, "Sarabun-Bold" if bold else "Sarabun", 8, align_name, w - 6)
                else:
                    _t(c, xs + w / 2, top - RH * r - RH / 2, str(v), "Sarabun-Bold" if bold else "Sarabun", 8, "c")
            xs += w

    ax, bx = M + LW, M + LW + BW
    head(ax)
    head(bx)
    first, rest = subs[:n_rows], subs[n_rows:n_rows + (n_right if team else n_right)]
    for r in range(1, rows_h):
        row(ax, r, [""] * 6)
        if not (team and r > n_right):      # the right block's lower part holds the hours-by-level table instead
            row(bx, r, [""] * 6)
    fmt = lambda s: (s["code"], s["name"], s["th"] if s["known"] else "", s["pr"] if s["known"] else "", s["cr"] if s["cr"] else "", s["hrs"])
    for i, s in enumerate(first):
        row(ax, 1 + i, fmt(s))
    for i, s in enumerate(rest):
        row(bx, 1 + i, fmt(s))
    if team:
        # hours by level (the class's name tells the level); in / out of the teacher's own department is not in the data: left as "-"
        hours = level_hours(prob, ent["id"])
        total = sum(hours.values())
        sw = (BW - 80, 80)
        r0 = 1 + n_right + 1
        sc = (BW * 0.27, BW * 0.2, BW * 0.2, BW * 0.33)
        for k, label in enumerate(("ระดับ", "ใน", "นอก", "จำนวนชั่วโมง")):
            xs = bx + sum(sc[:k])
            _box(c, xs, top - RH * (r0 - 1), sc[k], RH, 0.5)
            _t(c, xs + sc[k] / 2, top - RH * (r0 - 1) - RH / 2, label, "Sarabun-Bold", 8, "c")
        for i, (lv, _p) in enumerate(LEVELS + (("รวม", ""),)):
            r = r0 + i
            vals = [lv, "-", "-", total if lv == "รวม" else hours[lv]]
            for k, v in enumerate(vals):
                xs = bx + sum(sc[:k])
                _box(c, xs, top - RH * r, sc[k], RH, 0.5)
                _t(c, xs + sc[k] / 2, top - RH * r - RH / 2, str(v), "Sarabun-Bold" if lv == "รวม" and k in (0, 3) else "Sarabun", 8, "c")
    else:
        tot = [sum(s[k] for s in subs) if any(s["known"] for s in subs) else "" for k in ("th", "pr", "cr")]
        tot.append(sum(s["hrs"] for s in subs))
        row(bx, rows_h - 1, ["", "รวม", *[(v if v != "" else "") for v in tot]], bold=True, align_name="c")

    # ---- the week grid
    gtop = top - Hh - 3
    sig_h = 76
    dayw, prew = 85, 85
    pw = (CW - dayw - prew) / cfg.periods
    h_time, h_no = 22, 18
    avail = gtop - h_time - h_no - (M + sig_h + 6)
    rh = max(30, min(60, avail / cfg.days))
    # header
    _box(c, M, gtop, dayw, h_time + h_no, 1.0)
    _t(c, M + dayw / 2, gtop - (h_time + h_no) / 2, "วัน/คาบ/เวลา", "Sarabun-Bold", 8.5, "c")
    _box(c, M + dayw, gtop, prew, h_time + h_no, 1.0)
    _t(c, M + dayw + prew / 2, gtop - (h_time + h_no) / 2, "ก่อนคาบแรก", "Sarabun-Bold", 8.5, "c")
    for p in range(cfg.periods):
        x = M + dayw + prew + p * pw
        _box(c, x, gtop, pw, h_time, 0.5)
        _t(c, x + pw / 2, gtop - h_time / 2, g["times"][p], "Sarabun", 7.5, "c", pw - 2)
        _box(c, x, gtop - h_time, pw, h_no, 0.5)
        _t(c, x + pw / 2, gtop - h_time - h_no / 2, str(p + 1), "Sarabun", 8, "c")
    ybase = gtop - h_time - h_no
    for d in range(cfg.days):
        yt = ybase - d * rh
        _box(c, M, yt, dayw, rh, 1.0)
        dn = DAY_NAMES[d] if d < len(DAY_NAMES) else str(d + 1)
        _t(c, M + dayw / 2, yt - rh / 2, ("วัน" + dn) if view == "group" else dn, "Sarabun-Bold", 9, "c")
        _box(c, M + dayw, yt, prew, rh, 1.0)
        p = 0
        while p < cfg.periods:
            x = M + dayw + prew + p * pw
            info = g["cells"][d][p]
            if p in g["breaks"]:
                _box(c, x, yt, pw, rh, 0.5)
                _t(c, x + pw / 2, yt - rh / 2, "พัก", "Sarabun", 8, "c", color=GREY)
                p += 1
            elif info:
                span = max(1, info["length"])
                w = pw * span
                _box(c, x, yt, w, rh, 0.8)
                lines = []
                for k, ln in enumerate(_cell_lines(view, info)):
                    lines += thaiwrap.wrap(ln, w - 6, lambda s: _w(s, 7)) if k else [ln]
                pitch = 9 * FACE.scale
                ty = yt - pitch
                for ln in lines[:int((rh - 6) // pitch)]:
                    _t(c, x + w / 2, ty, ln, "Sarabun", 7, "c", w - 3, GREY)
                    ty -= pitch
                p += span
            else:
                _box(c, x, yt, pw, rh, 0.5)
                p += 1
    c.setLineWidth(1.2)
    c.rect(M, ybase - cfg.days * rh, CW, cfg.days * rh + h_time + h_no, stroke=1, fill=0)

    # ---- signatures
    sy = M + sig_h
    colw = CW / 4
    for i, (name, ttl) in enumerate(signatories(meta, fa["dept"])):
        x = M + i * colw
        _t(c, x + 4, sy - 12, "ลงชื่อ", "Sarabun", 8.5)
        c.setDash(2, 2)
        c.setLineWidth(0.6)
        c.line(x + 40, sy - 17, x + colw - 14, sy - 17)
        c.setDash()
        _t(c, x + (colw + 26) / 2, sy - 31, f"({name})" if name else "(                                    )", "Sarabun", 8.5, "c", colw - 40)
        _t(c, x + (colw + 26) / 2, sy - 46, ttl, "Sarabun", 8.5, "c", colw - 30)


def build(prob, placements, view: str = "group", ent_id: str | None = None, meta: dict | None = None, logo: str | None = None) -> bytes:
    """The form for one entity, or for every teacher / class / room when ent_id is empty (one page each)."""
    from .views import entities
    _fonts()
    meta = {**{"college": os.environ.get("TT_COLLEGE_NAME", "")}, **{k: v for k, v in (meta or {}).items() if v not in (None, "")}}
    ents = [e for e in entities(prob, view) if ent_id in (None, "", e["id"])]
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=landscape(A4))
    c.setTitle(TITLES[view])
    logo = logo if logo and os.path.exists(logo) else None
    for e in ents:
        _page(c, prob, placements, view, e, meta, logo)
        c.showPage()
    if not ents:
        _fonts()
        c.setFont(FACE.regular, 12)
        c.drawString(M, H - M - 12, "ไม่พบข้อมูล")
    c.save()
    return buf.getvalue()
