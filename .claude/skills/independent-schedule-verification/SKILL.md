---
name: independent-schedule-verification
description: How to prove a produced timetable is correct without trusting the solver - the three verification layers (app/verify.py independent checker, app/rubric.py score sheet, app/judge_validator.py mirror of the judges' validator) plus running the real validator on the exact output.csv. Use when changing any checker, when a verdict disagrees with the judges' validator, before declaring a timetable ready to send, or when asked "is this timetable valid / can we trust it".
---

# Independent schedule verification

The solver says what it *placed*; verification says whether that is *right*. They must not share code, otherwise one bug fools both.

## Layers
1. **`app/verify.py`** - clashes (teacher/room/group), room type and capacity, unavailability, block integrity, day/week caps, practice caps, references, hours placed. Written separately from the solvers. Used on every run and shown as "ไม่พบคาบชน".
2. **`app/rubric.py`** - the 18-row competition score sheet; each row ok / violate / na with the evidence and the reading used ("อ่านเงื่อนไขว่า …"). `unavoidable` only when it is proved no timetable could satisfy it.
3. **`app/judge_validator.py`** - re-implementation of the judges' AI Timetable Validator on the real `output.csv`: format, schema, ids, Hard 1-10, special rows from the lottery, duplicate rows, pair-group reading. Entry: `check(files, out_bytes, specials)`; `specials_from_conditions` derives specials from conditions.
4. **The real validator** run by Playwright (`retc-competition-day/scripts/validate_output.js`) on the exact file to submit. **This is the final authority.**

## Rules
- **na is not ok.** A row the data cannot decide says "ตรวจไม่ได้" and is never counted as passed.
- **Verify the artifact you submit.** CP-SAT varies between runs; a verdict on an earlier run says nothing about this one.
- **Disagreement protocol**: real validator vs in-site checker → the validator wins. Find the reading difference with a minimal output, fix the in-site checker, add a test whose expected verdict came from the real validator (`tests/test_judge_validator.py`, fixtures `judges_out_validator_pass.csv`, `judges_out_submitted_6col.csv`).
- **Fixtures must be valid before they are committed**: run them through the real validator. A fixture from a 5-second run had unplaced subjects and the validator rightly failed it (Hard 6).
- **Negative tests are mandatory**: for each rule produce an output that breaks only that rule and confirm the checker flags exactly it.
- **Pair groups**: X/1 + X/2 are one group; identically registered subjects count once; "practice 1-4" = theory 1 + practice 4 merged across the pair.
- The in-app readiness strip ("พร้อมส่งกรรมการ") is built from layers 1-3. It is a convenience; never present it as the validator's verdict.

## Procedure before "ready"
1. No conflicts, all periods placed (verify.py).
2. Validator rows: all ok except explained "ตรวจไม่ได้".
3. Download the file from the app, run the real validator, read the report line by line.
4. State plainly what passed, what could not be checked and why.

## Independent checker in fuzz
`tools/fuzz.py` re-checks every case with its own small checker (not verify.py): no clash, no rule broken, wall time in limit, report matches placement, impossible case never "complete".
