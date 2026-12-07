---
name: timetable-constraint-engine
description: How user rules ("conditions") work in app/conditions.py - kinds, validate → apply → revert → impact, records, defaults, Thai rule parsing, the structured special-rules form - and the checklist for adding a new condition kind end to end. Use when adding or changing a rule type, debugging a condition that does not apply or does not undo, mapping a lottery constraint to a rule, or asked how "เงื่อนไข" work.
---

# Timetable constraint engine

> **Keep current - always.** What is written here comes from the rules, data and code of the rounds seen so far (state: Dec 2026, regional prep). When the judges hand out a new rule, column, lottery list or validator behaviour, **that comes first**: follow it, probe the judges' real validator, then update this skill (and `retc-rules-catalog`) in the same change. If this file and the validator disagree, the validator wins.


## Lifecycle of a condition
`action dict` → `validate` (`conditions.validate`, checks against the real data, returns a clean action with Thai `text` or an error) → `apply` (`apply_conditions` → `_apply_one` → `_apply_new`, mutates the Problem, returns a **record**) → stored in `S.conditions` → `revert` (`revert_condition` / `_revert_new` restores the exact previous state) → `_refresh_run` re-verifies the current timetable → regenerate.

- A record keeps `id, action, text, key` plus extras needed to undo (`added` slots, `changes`, `prev_kind`/`kind`). Anything you need to revert must be in the record.
- `impact` previews which blocks a change would move before the user confirms.
- Defaults (`default_conditions`) are conditions too and can be removed; removal is remembered in `defaults_off`, which is a **list**.
- Hard rules (unavailability, caps, pins, forbids, minimum/maximum hours, joint classes) vs wishes (`teacher_avoid`, `soft_end`, `teachers_even`, `subject_same_teacher`).

## Kinds (see `KINDS`, `NEW_KINDS`)
teacher_unavailable, teacher_max_per_day/week, teacher_replace, group_unavailable, room_unavailable, block_time, subject_periods, subject_pin, subject_forbid, teacher_role, group_advisor, room_type, subject_type, teacher_hours, teacher_every_day, subject_advisor_only, group_practice_limit (with `practice_kind` "T-P"), subject_joint, teacher_avoid, soft_end, teachers_even, subject_same_teacher, groups_joint_common.

## Three ways in
1. **Form** `/api/special/options`, `/api/special/check`, then `/api/assistant/apply` - pick from lists, nothing typed.
2. **Chat** `assistant.py` (LLM proposes, optional) with the rule-based fallback `rules_th.py`.
3. **Defaults** from the data.
All three produce the same action dicts and go through `validate`.

## Adding a new kind (end to end)
1. Action schema + validation in `conditions._validate_new` (clear Thai error for every invalid input; reject unknown ids and ranges).
2. Apply and revert in `_apply_new` / `_revert_new`; put undo data into the record.
3. Impact in `_impact_new` if blocks can be forced to move.
4. Solver support (see `cp-sat-modeling`) and verifier support.
5. Parser: a pattern in `rules_th.py` and a documentation line for the LLM in `assistant.py`.
6. Form entry in `app.js` `SPEC_KINDS` (fields, builder) if it is a competition-day rule.
7. Validator mapping: `judge_validator.specials_from_conditions` if the judges' validator will check it.
8. Tests: validate good/bad, apply, revert returns the same state, solve + verify, regenerate keeps unrelated blocks.

## Pitfalls
- Key clash: do not reuse `"kind"` for two meanings in one dict.
- Never rewrite `conditions.py` with a script that opens it for writing in the same expression that reads it (an empty file happened). Use Edit.
- A condition that cannot be satisfied must be explained, not silently dropped (`relax_minimums` is the friendly route for minimum hours).

## Standalone essentials (rebuild from this alone)
A **condition** is a plain dict, validated against the real data, applied to the problem, stored as a record that can undo itself:
```json
{"action": "teacher_unavailable", "teacher": "T007", "slots": [[4, 0], [4, 1]], "text": "ครูสมชาย ไม่ว่างวันศุกร์ คาบ 1-2"}
{"action": "group_practice_limit", "limit": 1, "days": [2], "practice_kind": [1, 4], "text": "วิชาปฏิบัติ ท-ป 1-4 ไม่เกิน 1 วิชาต่อวัน เฉพาะวันพุธ"}
```
Record = `{id, action, text, key, added/changes (whatever is needed to undo)}`. Contract: `validate(action) -> clean action | Thai error`, `apply(problem, action) -> record`, `revert(problem, record)` restores the **exact** previous state, `impact(problem, action) -> blocks that would move`.
Mapping of lottery text to kinds (extend as new texts appear):

| Lottery text | action | judges' Special row |
|---|---|---|
| ครู X ไม่ว่าง วัน/คาบ | teacher_unavailable | teacher |
| กลุ่ม X ห้ามเรียน ... | group_unavailable | group |
| ห้อง X ห้ามใช้ ... | room_unavailable | room |
| ห้ามมีคาบเวลา ... | block_time | block |
| วิชา X ห้ามอยู่เวลา ... / ต้องอยู่ ... | subject_forbid / subject_pin | forbid / pin |
| ครู X สอนไม่เกิน N คาบ/วัน(สัปดาห์) | teacher_max_per_day / _week | tmax |
| วิชาปฏิบัติ ... ไม่เกิน N วิชาต่อวัน | group_practice_limit | practice |

Kinds modelled: teacher_unavailable, teacher_max_per_day/week, teacher_replace, group_unavailable, room_unavailable, block_time, subject_periods, subject_pin, subject_forbid, teacher_role, group_advisor, room_type, subject_type, teacher_hours, teacher_every_day, subject_advisor_only, group_practice_limit, subject_joint, groups_joint_common (**do not use for the official file**), and wishes teacher_avoid, soft_end, teachers_even, subject_same_teacher.
Three entrances (form with pick-lists; Thai sentence parser with an optional LLM that only *proposes*; defaults from data) all produce the same dicts and all pass `validate`. A condition that cannot be satisfied is **explained**, never silently dropped. Rules are hard (prune options) or wishes (weighted term); a wish may never cost a placement.
Adding a kind (any codebase): schema+validation -> apply/revert (undo data in the record) -> impact -> solver -> independent checker -> parser pattern -> form entry -> validator mapping -> tests (valid/invalid, apply, revert == original, solve+verify, unrelated blocks unmoved).
