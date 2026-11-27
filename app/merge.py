"""Adding a data set to a college that already has one (the competition's CSV files, one table per file).

Rows are matched by the key of their table (a teacher by teacher_id, a registration by group_id + subject_id ...):
  - a row that is not in the college yet is added;
  - a row that is already there, with nothing new in it, is skipped (so the same file twice changes nothing);
  - a row that is already there with an empty cell the new row fills in gets the cell filled;
  - a row with the same key but a different value is a conflict. Nothing is guessed: `on_conflict` says "new" (take the new value) or
    "old" (keep the old one) for the whole set; without it, nothing is merged and the conflicts are returned so the page can ask.

Pure functions over (file name, bytes) lists; the caller reads the merged files again from scratch like any upload.
"""
from __future__ import annotations

import csv
import io
import re
from typing import Optional

from . import official
from .loader import _decode

KEYS = {"teacher": ("teacher_id",), "room": ("room_id",), "student_group": ("group_id",), "subject": ("subject_id",),
        "teach": ("teacher_id", "subject_id"), "register": ("group_id", "subject_id"), "timeslot": ("timeslot_id",)}
LABEL = {"teacher": "ครู", "room": "ห้อง", "student_group": "กลุ่มเรียน", "subject": "วิชา", "teach": "ครูที่สอนวิชาได้",
         "register": "การลงทะเบียน", "timeslot": "ช่วงเวลา", "settings": "ตั้งค่า", "other": "ไฟล์อื่น"}
MAX_CONFLICTS = 200   # the page shows a few; the rest are counted


class MergeError(Exception):
    """Cannot add to this college; the message (Thai) is shown to the user."""


def _norm_head(h: str) -> str:
    return re.sub(r"\s+", "_", str(h).strip().lower())


def _grid(data: bytes) -> list[list[str]]:
    rows = [[c.strip() for c in r] for r in csv.reader(io.StringIO(_decode(data)))]
    return [r for r in rows if any(r)]


def _kind(name: str, data: bytes) -> str:
    stem = re.sub(r"\.[A-Za-z0-9]+$", "", name.replace("\\", "/").rsplit("/", 1)[-1])
    if official.SETTINGS_NAME.match(stem):
        return "settings"
    return official.kind_of(name, data) or "other"


def _out(header: list[str], rows: list[list[str]]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    if header:
        w.writerow(header)
    w.writerows(rows)
    return buf.getvalue().encode("utf-8-sig")


def _merge_table(kind: str, old: bytes, new: bytes, on_conflict: Optional[str]) -> dict:
    """-> {"data", "added", "same", "filled", "replaced", "kept", "conflicts": [..]} for one pair of files of the same kind."""
    og, ng = _grid(old), _grid(new)
    res = {"added": 0, "same": 0, "filled": 0, "replaced": 0, "kept": 0, "conflicts": []}
    if kind == "settings":      # key,value rows with no header
        header, orows, nrows = [], og, ng
        key_cols = (0,)
        cols = [0, 1]
        names = ["key", "value"]
    else:
        if not og or not ng:
            res["data"] = old if og else new
            res["added"] = max(0, len(ng) - 1) if not og else 0
            return res
        header = og[0][:]
        oh = [_norm_head(h) for h in header]
        nh = [_norm_head(h) for h in ng[0]]
        for h, raw in zip(nh, ng[0]):      # columns only the new file has are appended
            if h not in oh:
                header.append(raw)
                oh.append(h)
        names = oh
        cols = list(range(len(names)))
        key_names = KEYS.get(kind)
        if key_names and all(k in names for k in key_names):
            key_cols = tuple(names.index(k) for k in key_names)
        else:
            key_cols = None            # a table of no known key: a row is the same only when every cell is
        orows = [r + [""] * (len(header) - len(r)) for r in og[1:]]
        mapped = [nh.index(n) if n in nh else None for n in names]
        nrows = [[(r[i] if i is not None and i < len(r) else "") for i in mapped] for r in ng[1:]]

    def key_of(row):
        if key_cols is None:
            return tuple(c.lower() for c in row)
        k = tuple(row[i].strip().lower() for i in key_cols)
        return k if all(k) else tuple(c.lower() for c in row)

    if kind == "settings":
        orows = [(r + ["", ""])[:2] for r in orows]
        nrows = [(r + ["", ""])[:2] for r in nrows]
    merged = [r[:] for r in orows]
    index = {key_of(r): i for i, r in enumerate(merged)}
    for r in nrows:
        k = key_of(r)
        if k not in index:
            index[k] = len(merged)
            merged.append(r[:])
            res["added"] += 1
            continue
        cur = merged[index[k]]
        diff = [c for c in cols if r[c] and cur[c] and r[c] != cur[c]]
        fill = [c for c in cols if r[c] and not cur[c]]
        if diff:
            conflict = {"key": "/".join(cur[i] for i in key_cols) if key_cols else " ".join(cur), "columns": [names[c] for c in diff],
                        "old": [cur[c] for c in diff], "new": [r[c] for c in diff]}
            res["conflicts"].append(conflict)
            if on_conflict == "new":
                for c in diff + fill:
                    cur[c] = r[c]
                res["replaced"] += 1
            elif on_conflict == "old":
                for c in fill:
                    cur[c] = r[c]
                res["kept"] += 1
            continue
        if fill:
            for c in fill:
                cur[c] = r[c]
            res["filled"] += 1
        else:
            res["same"] += 1
    res["data"] = _out(header, merged)
    return res


def merge_files(old: list, new: list, on_conflict: Optional[str] = None) -> dict:
    """Add the files `new` to the college's files `old`.

    -> {"files": merged list (the old list when a choice is still needed), "needs_choice": bool, "report": [per file], "conflicts": [..]}
    Raises MergeError when the college's own data is not the competition's CSV set or when a new file cannot be read as CSV."""
    if on_conflict not in (None, "", "new", "old"):
        raise MergeError("ตัวเลือกเมื่อข้อมูลไม่ตรงกันไม่ถูกต้อง")
    old_kinds = {k: n for n, d in old if (k := _kind(n, d)) not in ("other",)}
    if official.classify([(n, d) for n, d in old if n.lower().endswith(".csv")]) is None:
        raise MergeError("ข้อมูลเดิมของวิทยาลัยนี้ไม่ได้ใช้ไฟล์ CSV รูปแบบ 7 ไฟล์ของโจทย์ จึงเพิ่มข้อมูลต่อไม่ได้ ให้เลือก “แทนที่”")
    by_name = {n.lower(): i for i, (n, _d) in enumerate(old)}
    out = list(old)
    report, conflicts, changed = [], [], False
    for name, data in new:
        if not name.lower().endswith((".csv", ".txt", ".tsv")):
            raise MergeError(f"เพิ่มข้อมูลรองรับเฉพาะไฟล์ CSV รูปแบบ 7 ไฟล์ของโจทย์ (ไฟล์ {name} ใช้ไม่ได้ ถ้าต้องการใช้ไฟล์ชนิดนี้ให้เลือก “แทนที่”)")
        kind = _kind(name, data)
        target = old_kinds.get(kind) if kind != "other" else None
        i = by_name.get(target.lower()) if target else by_name.get(name.lower())
        if i is None:                       # a table the college did not have: it is simply added
            out.append((name, data))
            by_name[name.lower()] = len(out) - 1
            rows = max(0, len(_grid(data)) - (0 if kind == "settings" else 1))
            report.append({"file": name, "kind": LABEL.get(kind, kind), "added": rows, "same": 0, "filled": 0, "replaced": 0, "kept": 0, "conflicts": 0, "new_file": True})
            changed = changed or rows > 0
            continue
        res = _merge_table(kind, out[i][1], data, on_conflict or None)
        report.append({"file": out[i][0], "kind": LABEL.get(kind, kind), **{k: res[k] for k in ("added", "same", "filled", "replaced", "kept")}, "conflicts": len(res["conflicts"]), "new_file": False})
        for c in res["conflicts"][:MAX_CONFLICTS]:
            conflicts.append({"file": out[i][0], "kind": LABEL.get(kind, kind), **c})
        if res["added"] or res["filled"] or res["replaced"]:
            out[i] = (out[i][0], res["data"])
            changed = True
    needs = bool(conflicts) and not on_conflict
    return {"files": old if needs else out, "needs_choice": needs, "report": report, "conflicts": conflicts, "changed": changed and not needs}
