"""Adds vocational colleges to the list the sign-up form searches (app/static/colleges_th.json) from CSV files.

    python tools/import_colleges.py FILE.csv [FILE2.csv ...] [--kind รัฐ|เอกชน] [--out app/static/colleges_th.json]

Meant for the open-data files of the Office of the Vocational Education Commission (ckan.vec.go.th): the list of private
vocational schools, and the table of students by institution (public and private). Columns are found by their header words
(a name column such as "ชื่อสถานศึกษา" / "ชื่อโรงเรียน", "จังหวัด", "อำเภอ", and "ประเภท..." when the file says public / private), so the
exact layout does not have to be known in advance. The file may be UTF-8 or Windows-874 (TIS-620); the delimiter is guessed.
A college already in the list (same name) is kept; a missing province or district is filled in. Nothing is ever removed.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import sys

DEFAULT_OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "static", "colleges_th.json")


def _read(path: str) -> str:
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "cp874"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _flat(s: str) -> str:
    return re.sub(r"\s+", "", str(s or ""))


def _pick(header: list[str], want: list[str], avoid: tuple = ()) -> int | None:
    """The first column whose header contains one of the words (in the order of `want`), skipping headers with an `avoid` word."""
    for w in want:
        for i, h in enumerate(header):
            if w in h and not any(a in h for a in avoid):
                return i
    return None


def _kind_of(text: str, default: str) -> str:
    t = _flat(text)
    if "เอกชน" in t:
        return "เอกชน"
    if "รัฐ" in t:
        return "รัฐ"
    return default


def rows_of(path: str, default_kind: str) -> list[dict]:
    text = _read(path)
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    table = [r for r in csv.reader(io.StringIO(text), dialect) if any(c.strip() for c in r)]
    if not table:
        return []
    header = [_flat(h) for h in table[0]]
    name_i = _pick(header, ["ชื่อสถานศึกษา", "ชื่อโรงเรียน", "สถานศึกษา", "ชื่อ"], avoid=("รหัส", "ผู้อำนวยการ", "ผู้บริหาร"))
    if name_i is None:
        raise SystemExit(f"{path}: ไม่พบคอลัมน์ชื่อสถานศึกษา (หัวคอลัมน์ที่พบ: {', '.join(h for h in header if h)[:200]})")
    prov_i = _pick(header, ["จังหวัด"], avoid=("รหัส",))
    dist_i = _pick(header, ["อำเภอ", "เขต"], avoid=("รหัส",))
    kind_i = _pick(header, ["ประเภทสถานศึกษา", "สังกัด", "ประเภท"])
    out = []
    for r in table[1:]:
        cell = lambda i: re.sub(r"\s+", " ", r[i]).strip() if i is not None and i < len(r) else ""
        name = cell(name_i)
        if len(name) < 3 or name == table[0][name_i]:
            continue
        out.append({"name": name, "province": cell(prov_i), "district": cell(dist_i), "kind": _kind_of(cell(kind_i), default_kind)})
    return out


def merge(data: dict, new_rows: list[dict], source: str) -> tuple[int, int]:
    """(colleges added, existing colleges that got a missing province or district)."""
    items = data.setdefault("items", [])
    have = {_flat(i[0]): i for i in items}
    added = filled = 0
    for r in new_rows:
        key = _flat(r["name"])
        cur = have.get(key)
        if cur is None:
            row = [r["name"], r["province"], r["kind"], r["district"]]
            items.append(row)
            have[key] = row
            added += 1
        else:
            before = (cur[1], cur[3])
            cur[1] = cur[1] or r["province"]
            cur[3] = cur[3] or r["district"]
            if (cur[1], cur[3]) != before:
                filled += 1
    items.sort(key=lambda i: i[0])
    srcs = data.setdefault("sources", [])
    if source not in srcs:
        srcs.append(source)
    return added, filled


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+")
    ap.add_argument("--kind", default="รัฐ", choices=["รัฐ", "เอกชน"], help="ประเภทของไฟล์เมื่อไฟล์ไม่ได้ระบุเอง (ค่าตั้งต้น รัฐ)")
    ap.add_argument("--out", default=DEFAULT_OUT)
    a = ap.parse_args(argv)
    data = json.load(open(a.out, encoding="utf-8")) if os.path.exists(a.out) else {"title": "รายชื่อสถานศึกษาอาชีวศึกษา", "columns": ["name", "province", "kind", "district"], "items": []}
    for f in a.files:
        rows = rows_of(f, a.kind)
        added, filled = merge(data, rows, os.path.basename(f))
        print(f"{os.path.basename(f)}: อ่านได้ {len(rows)} แถว เพิ่มใหม่ {added} แห่ง เติมจังหวัด/อำเภอที่ขาด {filled} แห่ง")
    open(a.out, "w", encoding="utf-8").write(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    print(f"รวม {len(data['items'])} แห่ง → {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
