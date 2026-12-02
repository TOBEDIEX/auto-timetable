"""The uploaded files, kept so the admin can look at every row and fix a cell (step 2).

Files live in data/sources/ with a small manifest, so a restart does not leave an "edit" button pointing at nothing.
Only input files are editable here; the timetable itself is never edited by hand.
Cell text is untrusted upload content: it is only ever returned as data.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import shutil
from pathlib import Path
from typing import Optional

from . import loader

MAX_ROWS = 20000
MAX_COLS = 60
MAX_CELL = 500
EXCEL = (".xlsx", ".xlsm")
TEXT = (".csv", ".tsv", ".txt")


class SourceError(Exception):
    """A request that cannot be honoured; the message is shown to the user (Thai)."""


def version(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()[:12]


# ---------------------------------------------------------------- disk
def save(directory: Path, files: list[tuple[str, bytes]], edited: Optional[set] = None) -> None:
    shutil.rmtree(directory, ignore_errors=True)
    directory.mkdir(parents=True, exist_ok=True)
    manifest = []
    for i, (name, data) in enumerate(files):
        (directory / f"{i:03d}.bin").write_bytes(data)
        manifest.append({"name": name, "edited": bool(edited and name in edited)})
    (directory / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False))


def clear(directory: Path) -> None:
    shutil.rmtree(directory, ignore_errors=True)


def load(directory: Path) -> tuple[list[tuple[str, bytes]], set]:
    try:
        manifest = json.loads((directory / "manifest.json").read_text())
        files = [(m["name"], (directory / f"{i:03d}.bin").read_bytes()) for i, m in enumerate(manifest)]
        return files, {m["name"] for m in manifest if m.get("edited")}
    except Exception:
        return [], set()


# ---------------------------------------------------------------- reading
def _cell(v) -> str:
    return "" if v is None else str(v)[:MAX_CELL]


def sheets_of(name: str, data: bytes) -> list[str]:
    low = name.lower()
    if low.endswith(EXCEL):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        return [ws.title for ws in wb.worksheets]
    return [""]


def editable(name: str) -> bool:
    return name.lower().endswith(EXCEL + TEXT)


def read_grid(name: str, data: bytes, sheet: str = "") -> list[list[str]]:
    low = name.lower()
    if low.endswith(EXCEL):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        ws = wb[sheet] if sheet in wb.sheetnames else wb.worksheets[0]
        return [[_cell(c) for c in r] for r in ws.iter_rows(values_only=True)]
    if low.endswith(TEXT):
        return [[c for c in r] for r in loader.read_csv_grid(data)]
    raise SourceError("ไฟล์ชนิดนี้ดูหรือแก้ในหน้านี้ไม่ได้ (รองรับ CSV และ Excel)")


def header_row(grid: list[list[str]]) -> int:
    """The row the importer treats as the header (the first one when the table kind is unknown)."""
    t = loader.detect_table(grid) if grid else None
    return loader.find_header_row(t, grid) if t else 0


def duplicate_codes(grid: list, limit: int = 60) -> list:
    """[{"code", "rows": [3, 10]}]: codes (first column) that appear in more than one data row, with the row numbers as the full view shows them.
    A table whose first column is not a code (a row per pair: group + subject) repeats it all the time, so a table where most rows repeat is not reported."""
    head = header_row(grid)
    seen: dict = {}
    n = 0
    for i, r in enumerate(grid):
        if i <= head or not r:
            continue
        code = _cell(r[0]).strip()
        if code:
            seen.setdefault(code, []).append(i + 1)
            n += 1
    dup = [(c, rows) for c, rows in seen.items() if len(rows) > 1]
    if not dup or sum(len(r) for _c, r in dup) > 0.3 * max(1, n):
        return []
    cut = lambda row: [_cell(c)[:80] for c in (list(row) + [""] * 12)[:12]]   # the rows themselves, so the page can lay them side by side
    return [{"code": c, "rows": rows[:12], "cells": [cut(grid[n - 1]) for n in rows[:12]],
             "same": all(_vals_of(grid[n - 1]) == _vals_of(grid[rows[0] - 1]) for n in rows[1:])} for c, rows in dup[:limit]]


def _vals_of(row) -> list:
    out = [_cell(c).strip() for c in row]
    while out and not out[-1]:
        out.pop()
    return out


def page(name: str, data: bytes, sheet: str, offset: int, limit: int) -> dict:
    grid = read_grid(name, data, sheet)
    total = len(grid)
    offset = max(0, offset)
    limit = max(1, min(500, limit))
    cols = min(MAX_COLS, max((len(r) for r in grid), default=0))
    rows = [[_cell(c) for c in (r + [""] * cols)[:cols]] for r in grid[offset:offset + limit]]
    return {"name": name, "sheet": sheet, "sheets": sheets_of(name, data), "version": version(data), "total": total,
            "cols": cols, "offset": offset, "header_row": header_row(grid), "headers": [_cell(c) for c in (grid[header_row(grid)] if grid else [])][:12], "rows": rows,
            "editable": total <= MAX_ROWS and cols <= MAX_COLS, "dup_groups": duplicate_codes(grid)}


# ---------------------------------------------------------------- editing
def apply_edits(name: str, data: bytes, sheet: str, edits: dict) -> bytes:
    """edits = {"set": [[row, col, text]], "delete": [row], "append": [[text...]]}; row/col index the raw table."""
    sets = edits.get("set") or []
    deletes = sorted({int(r) for r in (edits.get("delete") or [])}, reverse=True)
    appends = edits.get("append") or []
    try:
        for r, c, v in sets:
            if int(r) < 0 or int(c) < 0 or int(c) >= MAX_COLS or len(str(v)) > MAX_CELL:
                raise ValueError
        for row in appends:
            if len(row) > MAX_COLS or any(len(str(v)) > MAX_CELL for v in row):
                raise ValueError
    except (TypeError, ValueError):
        raise SourceError("ข้อมูลที่แก้ไม่ถูกต้อง (ตำแหน่งผิดหรือข้อความยาวเกิน %d ตัวอักษร)" % MAX_CELL)
    low = name.lower()
    if low.endswith(EXCEL):
        return _edit_xlsx(data, sheet, sets, deletes, appends)
    if low.endswith(TEXT):
        return _edit_csv(data, sets, deletes, appends)
    raise SourceError("ไฟล์ชนิดนี้แก้ในหน้านี้ไม่ได้")


def _edit_csv(data, sets, deletes, appends) -> bytes:
    grid = loader.read_csv_grid(data)
    for r, c, v in sets:
        r, c = int(r), int(c)
        if r >= len(grid):
            raise SourceError("แถวที่แก้ไม่มีอยู่ในไฟล์ (ไฟล์อาจเปลี่ยนไปแล้ว โหลดใหม่)")
        grid[r] += [""] * (c + 1 - len(grid[r]))
        grid[r][c] = str(v)
    for r in deletes:
        if 0 <= r < len(grid):
            del grid[r]
    grid += [[str(v) for v in row] for row in appends]
    if len(grid) > MAX_ROWS:
        raise SourceError("ตารางใหญ่เกิน %d แถว" % MAX_ROWS)
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerows(grid)
    return buf.getvalue().encode("utf-8-sig")


def _typed(v):
    """A cell that looks like a whole number is written as a number (what Excel users expect); codes like 001 stay text."""
    s = str(v).strip()
    if s == "0" or (s.isdigit() and not s.startswith("0") and len(s) < 16):
        return int(s)
    return str(v)


def _edit_xlsx(data, sheet, sets, deletes, appends) -> bytes:
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)   # formulas become their values: openpyxl cannot keep both
    ws = wb[sheet] if sheet in wb.sheetnames else wb.worksheets[0]
    for r, c, v in sets:
        if int(r) >= ws.max_row + len(appends) + 1000:
            raise SourceError("แถวที่แก้ไม่มีอยู่ในไฟล์ (ไฟล์อาจเปลี่ยนไปแล้ว โหลดใหม่)")
        ws.cell(row=int(r) + 1, column=int(c) + 1, value=_typed(v))
    for r in deletes:
        if 0 <= r < ws.max_row:
            ws.delete_rows(r + 1)
    for row in appends:
        ws.append([_typed(v) for v in row])
    if ws.max_row > MAX_ROWS:
        raise SourceError("ตารางใหญ่เกิน %d แถว" % MAX_ROWS)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
