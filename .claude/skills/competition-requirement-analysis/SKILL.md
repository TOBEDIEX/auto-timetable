---
name: competition-requirement-analysis
description: Turn the RETC / auto-timetable competition brief (rules document, score sheet, 7 CSV data spec, sample data, judges' validator) into a numbered requirement matrix with source, how it is checked, where it is implemented and which test proves it. Use this at the start of any competition round, whenever the judges release new rules or data, or when the user asks "what does the competition require", "did we miss a rule", "is this requirement covered", or reports a score-sheet / validator disagreement - even if they do not say "requirements".
---

# Competition requirement analysis

> **Keep current - always.** What is written here comes from the rules, data and code of the rounds seen so far (state: Dec 2026, regional prep). When the judges hand out a new rule, column, lottery list or validator behaviour, **that comes first**: follow it, probe the judges' real validator, then update this skill (and `retc-rules-catalog`) in the same change. If this file and the validator disagree, the validator wins.


A timetable that is clever but breaks one hard rule scores worse than a plain one that obeys all of them. The job here is to turn every sentence the judges give us into something checkable, so nothing depends on memory.

## Sources, in order of authority
1. **The judges' validator** (https://aitimetablevalidatorbytarn.vercel.app/) scores `output.csv`. When a document and the validator disagree, the validator wins. Probe it with the Playwright script in the `retc-competition-day` skill.
2. **The score sheet** (`app/rubric.py` `SHEET`, 18 rows "เงื่อนไขที่กำหนด") - used for non-official data formats.
3. **The data spec**: 7 CSVs `teacher, room, student_group, subject, teach, timeslot, register` (+ `output.csv` 6 columns) - `app/official.py`.
4. **Lottery special constraints** handed out on the day: they change every round.
5. Our own notes (`docs/`, `tests/fixtures/judges_ds`, `judges_out_validator_pass.csv`).

## Procedure
1. **Collect** every rule sentence verbatim (Thai). Do not paraphrase yet.
2. **Classify** each: Hard (must) / Soft (wish, "ถ้าเป็นไปได้") / Special (lottery) / Format (columns, encoding) / Data fact.
3. **Write the matrix** (a markdown table in `docs/` or the reply) with columns: `ID | rule (Thai) | type | source | how it is checked | where implemented | test`. Known Hard rules: 1 teacher clash, 2 room clash, 3 group clash, 4 only registered subjects, 5 teacher from `teach.csv`, 6 hours complete and not exceeded, 7 day/period inside `timeslot`, 8 teacher time limits, 9 group unavailable times, 10 room capacity.
4. **Mark what the data cannot decide.** Hard 9/10 need columns the sample data lacks; the honest verdict is "ตรวจไม่ได้", never "ผ่าน". Say so in the matrix.
5. **Resolve ambiguity by experiment, not by guessing.** Build a tiny output that isolates the doubtful reading and run it through the real validator. Examples already settled: pairs `X/1` + `X/2` are one group; identically registered subjects count once; "วิชาปฏิบัติ 1-4" means theory 1 + practice 4, merged across the pair.
6. **Record each reading** next to the rule ("อ่านเงื่อนไขว่า …") so the user can disagree.
7. **Find gaps**: any row with an empty `where implemented` or `test` is work. Report gaps plainly, ordered by score impact.

## Output
A matrix plus a short list: covered / covered-but-unverified / gap / cannot-check. If a requirement is only "probably" covered, say that instead of ticking it.

## Pitfalls we hit
- Our in-site checker over-flagged practice subjects because we counted all subjects with practice hours; the validator counted only theory=1/practice=4 merged by pair. Always compare against the real validator before trusting a reading.
- Reading a rule from the score sheet when the validator uses a different one. Check both sources.

## Standalone essentials (no repo needed)
- The baseline matrix already exists: **`retc-rules-catalog`** (input 7 CSVs, 6-column output, validator rows Hard 1-10, 17-row score sheet, lottery kinds, readings). Start from it, do not rebuild it from memory; update it when new rules arrive.
- Matrix template (copy into the reply or a doc):

| ID | Rule (Thai, verbatim) | Type (Hard/Soft/Special/Format/Data) | Source + date | How checked (validator row / own checker) | Our reading | Where built | Test | Status |
|---|---|---|---|---|---|---|---|---|

- Status vocabulary: **covered** (built + tested + validator agrees) / **covered-unverified** / **gap** / **cannot-check** (data lacks the columns). Never write "pass" for cannot-check.
- Order gaps by score impact: Hard rule broken > unplaced periods > Special rule > wish > cosmetics.
- When new rules arrive on the day: paste them verbatim, classify, find the nearest existing kind, decide "expressible now / needs a new kind", and only then touch code.
