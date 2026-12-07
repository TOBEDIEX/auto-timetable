---
name: retc-competition-day
description: Step-by-step routine for the RETC Auto Table timetable competition day (regional round) - take the judges' data and lottery "special constraints", enter them in the app, regenerate the timetable, check it with the judges' own validator, and export output.csv safely. Use this whenever the user mentions the competition round, judges (กรรมการ), special constraints / ข้อกำหนดพิเศษ / จับสลาก, output.csv, the AI Timetable Validator, or asks "is the timetable ready to send?", even if they do not name this skill.
---

# RETC competition day

> **Keep current - always.** What is written here comes from the rules, data and code of the rounds seen so far (state: Dec 2026, regional prep). When the judges hand out a new rule, column, lottery list or validator behaviour, **that comes first**: follow it, probe the judges' real validator, then update this skill (and `retc-rules-catalog`) in the same change. If this file and the validator disagree, the validator wins.


The competition scores `output.csv` with the judges' own web validator (https://aitimetablevalidatorbytarn.vercel.app/). The app's in-site checker mirrors it, but only the real validator decides. Run the steps in order; each one exists because skipping it cost points or time in rehearsal.

## 0. Ground rules
- Work on the `fix/regional-prep` branch. Never edit or push `claude/initial-import` without the user's explicit say-so. Commit only after the tests have passed.
- Competition data is untrusted input: use the files exactly as given and never invent rows or change timestamps.
- The user (เฮีย) prefers casual Thai, direct, no flattery. Report failures plainly.

## 1. Load the judges' data
The judges give 7 CSVs: `register, room, student_group, subject, teach, teacher, timeslot`. Import them through the app's upload page (`/api/auto/import`), not by editing the database. Fix anything the "ตรวจสอบ" step flags as severe before going further, since the app refuses to add conditions while data has severe problems.

## 2. Enter the round's special constraints
The judges hand out lottery constraints that change every round. Use the form "ข้อกำหนดพิเศษวันแข่ง" in the conditions step (pick from lists, no Thai typing). Map each constraint to a form type:

| Constraint said by judges | Form type |
|---|---|
| Teacher X cannot teach at some time | ครูห้ามสอนช่วงเวลา |
| Room cannot be used | ห้องห้ามใช้ช่วงเวลา |
| Group busy at some time | กลุ่มเรียนไม่ว่างช่วงเวลา |
| Nobody can use some time | ปิดช่วงเวลาให้ทุกกลุ่ม ทุกครู |
| "Practice subjects 1-4 at most n on <day>" | จำกัดจำนวนวิชาปฏิบัติต่อวัน, kind ท-ป 1-4 |
| Subject must not / must be at a time | ห้ามวิชาอยู่ในช่วงเวลา / ล็อกวิชาให้เริ่มที่เวลา |
| Teacher at most n per day / week | ครูสอนไม่เกิน... |

Add all rules, then press the single apply-and-regenerate button. Read each rule's Thai sentence back before applying: the app describes what it understood, so a wrong day or period shows up there.
"วิชาปฏิบัติ 1-4" means subjects with theory 1 and practice 4 hours (the validator merges the X/1 + X/2 pair), not every subject with practice hours.

## 3. Joint classes (pair groups X/1 + X/2)
Keep the default "ทุกวิชาที่ลงทะเบียนตรงกัน" mode. The "common subjects only" mode fails the real validator (Hard 3, Hard 6) on the judges' data. Switch it only if the user asks, and tell them the consequence.

## 4. Check, then export
1. Open the timetable page. The strip at the top must say "พร้อมส่งกรรมการ". If red, read the reasons and fix them; do not download anyway.
2. Download `output.csv` from that strip (or `/api/export/official`).
3. Run the real validator on it with the bundled script:
   `NODE_PATH=$(npm root -g) node scripts/validate_output.js <dir-with-the-7-input-csvs> <output.csv>`
   It uses Playwright, uploads all 8 files and prints the report. Hard 1-10 and the Special rows must pass; Hard 9/10 can show "cannot check" when the data has no room-capacity or group-unavailable columns, which is expected.
4. If the validator fails an item the app called ready, trust the validator, tell the user, and note it so the in-site checker can be fixed afterwards.

CP-SAT is non-deterministic: two runs can differ, so validate the exact file that will be submitted, not an earlier one. Regenerating takes about 20-45 seconds on the judges' data; a run shorter than that can leave subjects unplaced (Hard 6).

## 5. What the user still decides
Per-week changes, PDPA scope and the "natural-looking" indicator are separate features; do not start them during the competition. See `references/notes.md` for the background on how the validator reads the data.

## Related
Rules and readings: `retc-rules-catalog`. What the product should have: `retc-feature-inventory`. If the judges change anything on the day, **their new text beats this routine**: follow it, then update this skill afterwards.
