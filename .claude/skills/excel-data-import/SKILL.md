---
name: excel-data-import
description: How the system reads timetable data from the competition's 7 CSV files, multi-sheet Excel, list-style tables, JSON and archives - header detection, messy-file tolerance, autofix, severity gate, merge/append - and how to add a column, file type or tolerance safely. Use when an upload fails or reads wrong, when the judges change the data format, when adding an optional column, or when asked about import, Excel, CSV, encoding, or "why was this row skipped".
---

# Excel / CSV data import

## Formats (README "รูปแบบข้อมูลนำเข้า")
- **Format 0 - the judges' 7 CSVs** (`app/official.py`): `teacher, room, student_group, subject, teach, timeslot, register`. Hours of a subject = theory + practice; teachers come only from `teach.csv`. Optional columns (position, department, hour range, unavailable, preferred-avoid, room capacity/type, advisor, joint, fixed time, consecutive periods, credit) and `config.csv` (name,value pairs).
- **Format 1 - relational Excel** (`app/relational.py`): sheets recognised by their headers, not names (study plan, teachable-by, teachers, rooms, groups, students, courses, unavailability, days/periods, conditions, registrations). Missing teachers are chosen by `assign.py` (cap per week, balanced).
- **Format 2 - flat list tables** (CSV/Excel/JSON): teachers, rooms, groups, courses (+ students). Slots written like `จ.1;อ.2;พ.1-3;ศ`.
- **Archives**: zip, rar, 7z, tar via libarchive, extracted in memory with size caps and zip-bomb checks.

## Pipeline
`read_files` → `_decode` (BOM, UTF-8, cp874) → `read_csv_grid` (delimiters `,` `;` tab) → `find_header_row` / `detect_table` (header scoring, title rows above the header) → `_map_headers` (Thai or English synonyms, `_fz` folding) → `build_problem` (+ `_read_extras`) → `_resolve_references` (names instead of ids) → `autofix` (each repair recorded as an issue with a hint) → `filecheck.check_files` / `crosscheck` / `readiness` → `severity` weights.

## Principles
- **Tolerate, then tell.** Accept messy files (Excel floats for ids, blank rows, duplicates, shifted headers) and report every adjustment. Never silently change meaning.
- **Distinguish** *data adjustments* (file gave a wrong value; we replaced it) from *notes* (defaults, what the file did not say). A clean file produces zero adjustments.
- **Severity gate**: weight < 40 note; 40-79 needs "go on anyway"; ≥ 80 or total ≥ 200 stops generation, but re-upload and the file editor stay open.
- **Never invent rows or ids** to make a file load. Unknown references are findings, not guesses.
- Staged uploads: an incomplete upload is remembered; tests reset it (`conftest._fresh_staged_upload`).
- **Merge/append** (`merge.py`): match rows by each table's key; skip existing rows; fill empty cells; ask once when the same id has different values; conditions and timetables are cleared when data changes.

## Adding a column or tolerance
1. Add header synonyms in `loader._map_headers` tables; read the value in `_read_extras` or `official.py`.
2. Decide the behaviour when missing ("no limit" + a note) and when wrong (finding with a Thai hint and weight in `severity.CODES`).
3. If it affects scheduling: Problem/Course/Teacher field → solver + verifier (see `cp-sat-modeling`).
4. Tests with a messy variant (`tests/test_messy_import.py`, `test_official.py`, `test_relational.py`) including a broken one that must stop or warn.
5. Keep the original uploaded bytes (`sources.py`) so the user can download them back.

## Debugging "why was this row skipped"
Open the Issues list from `auto_load`; each carries file, row, message and fix. Check encoding first, then header row detection, then id folding (spaces, `.0` suffixes).
