---
name: retc-rules-catalog
description: Self-contained catalog of every rule the RETC Auto Table timetable competition has used so far - the 7 input CSVs and the 6-column output.csv, the judges' validator rows (format rows, Hard 1-10, lottery Special rows), the older 17-row score sheet (e.g. "do not split a subject's periods", lunch 12-13, scouts Wednesday 15-17, computer rooms, advisor-only teachers), and how each was read and settled. Written so it works with NO repo and NO sample files in front of you. Use it at the start of any competition round or whenever someone asks "what are the rules", "is X allowed", "ห้ามซอยคาบ/ฉีกคาบ หมายความว่าอะไร", "did we miss a rule", or when building a new timetable system for the regional or national level from scratch.
---

# RETC rules catalog (regional round, state as of Dec 2026)

> **Keep current - always.** Everything here was collected from the rounds seen so far. The judges can change a rule, a column or the lottery list at any round. **The rules and data the judges hand out *now* beat this file; the judges' real validator beats any document** (https://aitimetablevalidatorbytarn.vercel.app/). When something differs, follow the new rule, run a probe through the validator, then edit this catalog (rule text, reading, date). Rows marked **[reading]** are our interpretation, tested against the validator, not quoted law.

## 1. What is being built
A web system that takes the college's data (7 CSV files), produces a weekly timetable for every student group (and so for every teacher and room) and hands in one file, `output.csv`. The judges' validator reads the 7 CSVs + `output.csv` and prints rows: format rows, **Hard** rules (must hold), and **Special** rules (drawn by lottery on the day). The older score sheet adds wishes ("ถ้าเป็นไปได้").

## 2. Input: the 7 CSV files (UTF-8, header row; tolerate BOM, odd spacing, Excel/ZIP wrappers)
| file | columns the validator needs | notes |
|---|---|---|
| `teacher.csv` | `teacher_id` (+ `teacher_name`) | position/department/limits columns may exist; validator ignores them |
| `room.csv` | `room_id` (+ `room_name`) | sample has **no capacity and no room type** |
| `student_group.csv` | `group_id`, `group_name` (+ `student_count`, `advisor`) | names look like `ชทส.1`, `สทส.1/1`, `สทส.1/2` |
| `subject.csv` | `subject_id`, `theory_hours` (alias `theory`), `practice_hours` (alias `practice`) (+ `subject_name`, `credit`) | periods of a subject = theory + practice |
| `teach.csv` | `teacher_id`, `subject_id` | who MAY teach what |
| `timeslot.csv` | `day`, `period`, `start_time` (alias `start`), `teaching_allowed` | `teaching_allowed` false = break/blocked; also `timeslot_id`, `end` |
| `register.csv` | `group_id`, `subject_id` | what each group studies |

File-name aliases: `student_group` or `student_groups`. Real data uses IDs such as `T001`, `G01`, `R101`, `20000-1004`.

## 3. Output: `output.csv`, exactly 6 columns, in this order
`group_id, day, period, subject_id, teacher_id, room_id` - one row per **period** (a 3-period class = 3 rows). Day is the label used in `timeslot.csv` (e.g. `Mon`..`Fri` or Thai), period is the number. Some older documents show a 7-column variant (with `timeslot_id`): **the validator wants 6**. UTF-8 with BOM is accepted. Duplicate rows are a violation.

## 4. The judges' validator rows (in its order)
Format/structure: (1) Output has 6 columns. (2) The 7 dataset files and required columns exist. (3) IDs reference each other correctly (no duplicate ids, no dangling refs). Then:

| # | Rule (as the validator words it) | How we read / settled it |
|---|---|---|
| Hard 1 | ครูไม่สอนซ้ำเวลาเดียวกัน | one teacher, one place per (day, period). Exception we rely on: a **joint class** (two paired groups) is ONE row so the teacher is not double-booked |
| Hard 2 | ห้องไม่ถูกใช้ซ้ำเวลาเดียวกัน | one room, one class per (day, period) |
| Hard 3 | กลุ่มเรียนไม่เรียนซ้ำเวลาเดียวกัน | a group has at most one subject per (day, period) |
| Hard 4 | จัดเฉพาะวิชาที่ลงทะเบียน | every row must exist in `register.csv` for that group |
| Hard 5 | ใช้ครูตาม teach.csv | (teacher, subject) must be in `teach.csv` |
| Hard 6 | ชั่วโมงเรียนครบและไม่เกิน | per (group, subject): rows == theory+practice. **[reading]** a subject two *paired* groups both registered is counted ONCE for the pair (hours and a clash both) |
| Hard 7 | วัน/คาบอยู่ใน timeslot ที่อนุญาต | day+period must exist with `teaching_allowed` true (so never the lunch/break period) |
| Hard 8 | ข้อจำกัดเวลาครู | the sample data holds none; they arrive as lottery Specials ("ครูX ไม่ว่างวัน…คาบ…") |
| Hard 9 | เวลาที่กลุ่มเรียนไม่สามารถเรียนได้ | needs data the sample lacks -> **"ตรวจไม่ได้"** unless a Special gives it. Never report "ผ่าน" |
| Hard 10 | ความจุห้องเพียงพอ | needs room capacity + student counts, absent -> **"ตรวจไม่ได้"** |
| Special n | lottery rule of the day | see §6 |
| - | ไม่มีแถว Output ซ้ำกัน | no identical rows |
| - | กลุ่มเรียนร่วมถูกตีความจากการลงทะเบียน | **[reading]** groups `X/1` + `X/2` (same level prefix, sections taken two at a time: 1+2, 3+4, ...) are read as ONE group ("รวมกลุ่มเรียนร่วมแล้ว") |
| - | รหัสใน Output มีอยู่จริง | every group/subject/teacher/room id exists in the dataset |

Other document rules that shaped the model: **period 5 of every day is a break** (12:00-13:00, lunch together); **at most 10 periods per group per day**; every registered subject is scheduled in full; a room hosts one class per period.

## 5. The older 17-row score sheet (kept for non-official data; soft ones marked ~)
Numbering skips 12. Soft = "ถ้าเป็นไปได้".
1. หัวหน้าครูสอน 18-24 ชม./สัปดาห์ (needs a position column; otherwise "ตรวจไม่ได้").
2. ครูทุกคนสอนอย่างน้อย 18 ชม. **[reading]** counts every teacher in the file; if total demand < 18 x teachers the shortfall is *unavoidable* and must be shown as such with the arithmetic.
3-6. no group / teacher (two subjects) / teacher (two groups) / room used twice in one period.
7. **ลูกเสือ: Wednesday 15:00-17:00 at the field (สนาม).** Room check needs a room type; without it say so.
8. **The day starts at 08:00.** **[reading]** the first teaching period of the grid is 08:00; it does NOT force every group to have a class then.
9. ~ นักเรียนไม่ควรเรียนเกิน 17:00. **[reading]** no period *starting* at/after 17:00 unless the total period count makes it unavoidable (compute the minimum forced days).
10. **พักเที่ยง 12:00-13:00 ทุกวัน พร้อมกัน** - no class inside the break.
11. ~ **ไม่ควรฉีกคาบเรียน / ห้ามซอยคาบ** - see §5.1.
13. ครูแผนกคอมพิวเตอร์ทุกคนต้องสอนทุกวัน (needs a department column; names containing คอมพิวเตอร์/สารสนเทศ/IT count; otherwise "ตรวจไม่ได้").
14. ~ ครูเมธา free Mon 08-12 and Fri 13-16 if possible (in practice: any teacher's "avoid" wishes).
15. ~ ครูประจำสอนชั่วโมงใกล้เคียงกัน **[reading]** spread <= max(2, 20% of mean); only courses with 2+ eligible teachers can be balanced.
16. ~ แต่ละวิชาควรเป็นผู้สอนคนเดียว **[reading]** one teacher for all periods of a subject per group (no swapping teacher between periods).
17. วิชาคอมพิวเตอร์ต้องเรียนในห้องคอมพิวเตอร์เท่านั้น (needs room types; we infer them from names: ห้องคอม / lab, ภาษาจีน, สนาม, วิทยาศาสตร์ ...).
18. วิชาลูกเสือ ครูผู้สอนต้องเป็นครูที่ปรึกษาของห้องนั้น (needs `advisor` in `student_group.csv`).

### 5.1 "Do not split a subject's periods" (ห้ามซอย/ฉีกคาบ) - exactly what it means
- **[reading]** All periods of one subject for one group on one day must be **consecutive** (one block), and a subject should use **as few blocks as needed** across the week.
- A block may not cross the lunch break or the end of the day. A subject longer than the longest unbroken run **must** be split (e.g. a 5-period subject with a 3-period morning run) - that is "necessary", not a violation. Our default policy is blocks of up to **4** periods (5 if the afternoon run is 5 unbroken periods).
- A block may not run past 17:00 when it can be split into pieces that end in time (rule 9 outranks 11): such a split is also "necessary".
- Two optional settings, both **off by default** (the score sheet reads "one run a day"): `split_same_day` lets a subject meet twice in one day (a morning part and an afternoon part); `lunch_join` cuts a long subject into the end of the morning + the start of the afternoon of the same day, counted as one lesson with lunch between. Turn on only if the judges allow it.
- Verifier check name: "คาบติดกันไม่ข้ามพัก/ไม่เกินวัน". The judges' validator may not score this row at all in the official format - it is a quality wish; **never** trade a hard rule for it. Hard rules > placing every period > wishes.

## 6. Lottery Special constraints (change every round - expect new ones)
Kinds seen or modelled so far (each becomes a Special row and must hold exactly):
- ครู X ไม่ว่าง วัน/คาบ ... (teacher unavailable) · กลุ่ม X ห้ามเรียน วัน/คาบ ... (group unavailable) · ห้อง X ห้ามใช้ ... (room banned) · ห้ามมีคาบเรียนเวลา ... ทั้งวิทยาลัย (block a time for everyone)
- วิชา X ห้ามอยู่เวลา ... (subject forbidden slots) · วิชา X ต้องอยู่ วัน/คาบ ... (subject pinned)
- ครู X สอนไม่เกิน N คาบต่อวัน/สัปดาห์ (teacher cap)
- **วิชาปฏิบัติ (ท-ป เช่น 1-4) ไม่เกิน N วิชาต่อวัน เฉพาะวัน...** **[reading]** "practice 1-4" = subjects whose theory=1 and practice=4; the pair of groups X/1+X/2 counts as one; counted per group-pair per day (our first reading counted all subjects with practice hours and was wrong).
- Seen in discussion but needing a decision on the day: joint class (เรียนรวม) for named subjects, "common" joint mode **fails the real validator** - do not use it for the official file.

Procedure on the day: write the rule as text -> enter it -> regenerate -> run the real validator on the exact file -> only then submit. If a new kind appears that the system cannot express, describe it in a tiny probe, fix the model, add a test (see `lucky-challenge-adaptation`).

## 7. What data cannot decide (say it, never fake it)
Hard 9, Hard 10, score rows 1, 13, 17, 18 need columns the sample may not have. The verdict is **"ตรวจไม่ได้" (cannot check)**, shown in neutral colour, and **not counted as pass**. If asked to treat "cannot check" as "pass", refuse and explain.

## 8. Ambiguity protocol
1. Quote the rule verbatim. 2. List readings. 3. Build the smallest output.csv that separates them. 4. Run it through the real validator. 5. Record the winning reading here with the date. 6. Show the reading to the user in the UI ("อ่านว่า ...") so a human can disagree.

## 9. Where this lives in the RETC Auto Table repo (only if you have it)
`app/official.py` (7 CSV + output), `app/judge_validator.py` (mirror of the validator), `app/rubric.py` (score sheet `SHEET`, readings), `app/verify.py` (independent checker), `app/conditions.py` (lottery rules), `tests/fixtures/judges_ds`, `judges_out_validator_pass.csv`.
