---
name: timetable-constraint-engine
description: How user rules ("conditions") work in app/conditions.py - kinds, validate → apply → revert → impact, records, defaults, Thai rule parsing, the structured special-rules form - and the checklist for adding a new condition kind end to end. Use when adding or changing a rule type, debugging a condition that does not apply or does not undo, mapping a lottery constraint to a rule, or asked how "เงื่อนไข" work.
---

# Timetable constraint engine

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
