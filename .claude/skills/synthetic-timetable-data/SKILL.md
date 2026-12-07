---
name: synthetic-timetable-data
description: How to create realistic synthetic timetable datasets for the RETC system - built-in sizes (small/medium/large/huge), planted-answer generation (valid by construction), messy and impossible variants, demo and fixture data, and the rule that every fixture must be checked by the real validator. Use when you need test data, a stress or fuzz case, a demo dataset, a fixture, or to reproduce a bug with a minimal file set.
---

# Synthetic timetable data

> **Keep current - always.** What is written here comes from the rules, data and code of the rounds seen so far (state: Dec 2026, regional prep). When the judges hand out a new rule, column, lottery list or validator behaviour, **that comes first**: follow it, probe the judges' real validator, then update this skill (and `retc-rules-catalog`) in the same change. If this file and the validator disagree, the validator wins.


## Existing generators
- `app/sample.py` `sample_files(size, seed, with_errors)` - sizes `small` (6 groups, 9 teachers, 4 rooms, 2 labs), `medium` (20/32/14/6), `large` (60/95/34/22), `huge` (150/240/80/58); Thai subject names, lab vs general subjects; returns the 7 files as bytes. `with_errors=True` plants common mistakes.
- `tools/make_demo_data.py` → `docs/demo-data/paper_set` (competition-paper case: 3 classes, positions, hour ranges, typed rooms, scouts' joint class) and `paper_broken` (registrations point at missing subjects: system must stop).
- `tools/fuzz.py` - **planted-answer** cases: build a valid timetable first, then write the 7 CSVs from it (optionally with BOM, cp874, blank rows, duplicates, unknown ids), some impossible on purpose. A failing case is saved so it can become a fixture.
- `tests/fixtures/judges_ds/` (the judges' sample: 54 registrations, 37 subjects, 14 teachers, 9 rooms, 5 groups, 60 timeslots), `problem68.xlsx`, `official_dataset.rar`, `h1_tight`.

## Principles
1. **Valid by construction.** To test "can the solver find it", plant a solution; then a complete answer exists and any failure is the system's.
2. **Realism matters.** Real data has pair groups `X/1`+`X/2`, identical registrations, labs near 60-90% utilisation, teachers with hour ranges, joint classes, lunch break, 12-period days. Test data lacking these will not find real bugs.
3. **Add a controlled defect** per case (one clash, one unknown id, one impossible rule) so the expected finding is known.
4. **Seeds**: every generator takes a seed; print it in failures.
5. **Impossible cases** are required (teacher over capacity, lab > 100%) to check the system reports "incomplete" with reasons, never "complete".
6. **Fixtures must be validated**: any `output.csv` fixture is produced with the normal time limit and run through the real validator before commit. A fixture from a 5-second run failed Hard 6.
7. Keep fixtures small. Use `small` for unit tests, `medium` for rehearsals, `large`/`huge` only for explicit stress runs.

## Recipe: reproduce a user's bug
1. Strip the user's files to the smallest set that still shows the problem (drop rows until the symptom disappears, then add one back).
2. Anonymise names (personal data) before committing.
3. Save under `tests/fixtures/<name>/` with a note on what it shows.
4. Write the failing test first.

## Capacity sanity for generated data
Total periods needed ≤ usable slots × groups; each teacher's load ≤ usable slots − unavailable; each room type ≤ rooms × slots × ~0.9. Otherwise the case is impossible by accident.

## Standalone essentials (rebuild from this alone)
**Planted-answer method** (valid by construction): build the answer first, derive the data from it.
1. Choose D days, P periods (with a break), G groups, T teachers, R rooms (some typed: computer lab, field).
2. Fill each group's week with subjects so no clash exists (assign teacher/room per cell without reuse).
3. Output `register`, `subject` (hours = counted cells), `teach` (the planted teacher plus 1-2 extra eligible), `teacher`, `room`, `student_group`, `timeslot`; the planted rows are a valid `output.csv` - run them through the real validator once to prove the generator.
Variants: **messy** (BOM, odd headers, duplicate ids, trailing spaces, Excel with a title row), **impossible** (a teacher with 40 required periods, a lab shortage), **tight** (utilisation > 90%), **paired** groups `X/1`,`X/2` with shared subjects, **large** (hundreds of groups) for batch tests.
Rules: never export a timetable from a 5-second run as a fixture; every fixture is validated by the real validator; keep a small (~6 groups), medium (~35 groups) and large set; seed the random generator and record the seed.
