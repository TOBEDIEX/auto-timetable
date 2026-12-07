---
name: lucky-challenge-adaptation
description: Engineering side of the competition's "lucky challenge" - special constraints drawn by lottery on the day (a teacher cannot teach some period, a room is banned, practice subjects per day, block a time, ...). How to rehearse them, measure how much of the timetable moves, make the system accept a new unseen constraint kind, and verify against the judges' validator. Use when preparing for or adapting to lottery constraints, when a new constraint type appears, or when asked "what if the judges add a rule on the day".
---

# Lucky-challenge adaptation

> **Keep current - always.** What is written here comes from the rules, data and code of the rounds seen so far (state: Dec 2026, regional prep). When the judges hand out a new rule, column, lottery list or validator behaviour, **that comes first**: follow it, probe the judges' real validator, then update this skill (and `retc-rules-catalog`) in the same change. If this file and the validator disagree, the validator wins.


Lottery rules change each round and arrive as short Thai sentences. The system must absorb one in minutes, change as little of the timetable as possible, and still pass the validator. For the step-by-step day routine see `retc-competition-day`; this skill is about being ready for kinds we have not seen.

## Seen so far (map to condition kinds)
| Sentence | Kind |
|---|---|
| ครู T05 ห้ามสอนวันศุกร์ตั้งแต่ 13:00 | `teacher_unavailable` (days + from/to) |
| ห้อง R422 ห้ามใช้ | `room_unavailable` (all days) |
| วิชาปฏิบัติ 1-4 วันจันทร์ไม่เกิน 1 วิชาต่อกลุ่ม | `group_practice_limit` + `practice_kind` "1-4" |
| ครู TX06 ห้ามสอนพฤหัส คาบ 1-2 | `teacher_unavailable` |
Other available kinds: block_time, group_unavailable, subject_forbid, subject_pin, teacher_max_per_day/week.

## Procedure for a new kind
1. Read the sentence twice; write it as one precise rule with who/when/how many.
2. Find the closest existing kind. Prefer composing existing kinds over a new one.
3. If new: follow the end-to-end checklist in `timetable-constraint-engine`, then `cp-sat-modeling` for solver + verifier support.
4. Teach `judge_validator.specials_from_conditions` the matching special kind so the in-site report counts it as the validator will.
5. **Probe the real validator** with a tiny output that breaks the rule and one that obeys it; confirm both verdicts (negative and positive).
6. Add to the form (`SPEC_KINDS`).

## Rehearsal
`python tools/rehearse.py [small|medium|large] [seconds]` applies conditions one at a time to the same base timetable, regenerates, and reports: hard-rule conflicts (must be 0), whether everything could still be placed (depends on data, reported separately), and blocks moved. Aim: small median moves (30 conditions on medium data moved a median of 7 of 272 blocks - `docs/rehearsal_medium.md`).

Rehearse combinations too: three or four rules together, including two that touch the same teacher, and one rule that is impossible, to see that the explanation is clear.

## Timing
Regeneration with all rules takes 20-45 s on the judges' data; budget it. Do not stack other CPU-heavy jobs while it runs. CP-SAT is non-deterministic: validate the final file, not an earlier one.

## Pitfalls
- A rule that only the validator sees (e.g. practice kind merged across pairs) must be mirrored in our checker or we will report "ready" falsely.
- Entering a rule on the wrong day/period: always read back the Thai sentence the form shows.
- Specials not entered at all: the validator row shows "ตรวจไม่ได้" in-site, which is not a pass.

## Standalone essentials (rebuild from this alone)
On the day the judges draw special constraints. Routine: (1) copy the sentence verbatim; (2) map to a kind (table in `timetable-constraint-engine`); (3) enter it via the structured form; (4) regenerate (stable: few blocks move); (5) read the impact ("ย้ายกี่บล็อก"); (6) run the **real validator** on the exact file; (7) submit only if every Special row says ok.
Rehearsal: keep 10+ sentences of each kind, apply each to the medium dataset, record blocks moved (target: a handful out of hundreds), unplaced count (target 0), and validator verdict. Known readings: practice-per-day = theory 1 / practice 4 subjects, pair counted once; blocks of a joint class move together.
If a rule has **no kind**: write the smallest dataset + rule, decide hard or wish, add the kind end to end (validate/apply/revert/solver/checker/form/validator mapping/tests), expect about a day - so keep the kinds generic (teacher|group|room|subject x slots/caps/counts) instead of one-off.
If the rule cannot be satisfied with the data: say so with the arithmetic, offer the nearest feasible version, never submit a file that breaks a Hard rule to satisfy a Special one - ask the judges.
