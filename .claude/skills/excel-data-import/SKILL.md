---
name: excel-data-import
description: How the system reads timetable data from the competition's 7 CSV files, multi-sheet Excel, list-style tables, JSON and archives - header detection, messy-file tolerance, autofix, severity gate, merge/append - and how to add a column, file type or tolerance safely. Use when an upload fails or reads wrong, when the judges change the data format, when adding an optional column, or when asked about import, Excel, CSV, encoding, or "why was this row skipped".
---

# Excel / CSV data import

> **Keep current - always.** What is written here comes from the rules, data and code of the rounds seen so far (state: Dec 2026, regional prep). When the judges hand out a new rule, column, lottery list or validator behaviour, **that comes first**: follow it, probe the judges' real validator, then update this skill (and `retc-rules-catalog`) in the same change. If this file and the validator disagree, the validator wins.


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

## Standalone essentials (rebuild from this alone)
The competition's input (see `retc-rules-catalog` §2 for the authoritative columns): `teacher(teacher_id, teacher_name)`, `room(room_id, room_name)`, `student_group(group_id, group_name, student_count, advisor)`, `subject(subject_id, subject_name, theory, practice, credit)`, `teach(teacher_id, subject_id)`, `timeslot(timeslot_id, day, period, start, end, teaching_allowed)`, `register(group_id, subject_id)`.
Sample rows: `T001,ครูสมชาย` · `R101,ห้อง 101` · `G01,ชทส.1,30,T001` · `20000-1004,กฎหมายแรงงาน,2,0,2` · `T001,20000-1004` · `Mon,1,08:00,09:00,true` · `G01,20000-1004`.
Tolerances that mattered: UTF-8 with/without BOM, then cp874/TIS-620 Thai legacy encodings; `,` `;` tab `|` delimiters (sniffed); header names in Thai or English with spaces/case differences (`theory` vs `theory_hours`); file kind found by file name first, **header shape second**; ZIP and multi-sheet Excel (one sheet = one file); trimmed ids; duplicate ids reported not fatal; period labels like "คาบ 3" -> 3; `teaching_allowed` as true/false/1/0/yes/ใช่; the header not on the first line (detect it). Every automatic repair is **reported** to the user; a repair that changes meaning is not allowed - it becomes a finding instead.
Severity: weight 0-100; >= 80 stops generation. Missing optional data -> feature says "ตรวจไม่ได้" rather than guessing.
Adding a column: read it with several header aliases, keep it optional, show it in the manage page with a Thai label, include it in the template download, test with and without it.
