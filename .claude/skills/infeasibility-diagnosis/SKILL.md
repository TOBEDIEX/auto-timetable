---
name: infeasibility-diagnosis
description: How to find and explain why a timetable cannot place everything - bottleneck preflight, capacity arithmetic for teachers/rooms/joint classes, condition conflicts, per-block causes, repair options and draft comparison (app/agent.py, filecheck.feasibility, shortfall.py, relax_minimums). Use when subjects stay unplaced, a new condition makes the timetable worse, a solve is "infeasible" or incomplete, or the user asks "why can't it fit" or "what should we change".
---

# Infeasibility diagnosis

Our model is never infeasible: unplaced blocks cost a lot but are allowed. So the question is never "did it fail?" but **"what is the smallest reason these periods could not be placed, and what is the cheapest fix?"**

## Tools in the codebase
- `agent.preflight` - busiest teachers (load / usable slots), room-type pressure, units with no options at all.
- `filecheck.feasibility` / `_rule_feasibility` / `_teacher_packing_max` / `_capacity` - arithmetic *before* solving: a teacher's weekly hours vs available slots and per-day caps; minimum hours that cannot be reached; labs above ~90% utilisation.
- `agent.diagnose` - per unplaced unit: which resource blocks it.
- `shortfall.diagnose` → causes (teacher full, room type full, pinned/forbidden, joint partner), `options` → concrete repairs (move subjects to another qualified teacher, raise a cap, relax a rule), `compare` → a **draft** timetable solved with the change, compared to the main one (placed before/after, groups affected, blocks changed). A draft never replaces the main timetable unless the user chooses "ใช้ฉบับนี้".
- `filecheck.relax_minimums` + `/api/conditions/relax` - lowers impossible minimum hours to what the teacher can actually reach, as normal removable conditions.

## Procedure
1. **Count first.** For each teacher: required periods vs (usable slots − unavailable), per-day cap × days, weekly cap. For each room type: periods needed vs rooms × slots. A joint class consumes one teacher and one room for two groups. Counting finds most causes in seconds.
2. **Look for conflicting rules**: pinned slot inside a forbidden/unavailable slot; forced teacher unavailable at the only possible time; practice cap vs number of practice subjects; every-day rule vs weekly cap.
3. **Classify** the shortfall: data (qualification list too small, hours exceed capacity), condition (a rule the user added), solver (time too short - re-run with more time before concluding anything).
4. **Propose options, ranked**, each with its cost (who is affected). Test the top option as a draft; report placed after vs before.
5. **Explain in plain Thai**: what could not be placed, why, and what to change. Never blame "the solver" unless time ran out.

## Rules
- Never silently drop a condition to make things fit; propose relaxing it and let the user decide.
- Respect `forced_teacher`: when the data names the one teacher for a course, never hand it to someone else just to place it.
- A short run proves nothing: re-run with the normal limit (20-45 s on judges' data) before diagnosing.
- State the evidence (numbers) in the explanation: "ครู X ต้องสอน 26 คาบ แต่ว่างได้ 24".

## Pitfalls
- Reporting a lab utilisation problem as a solver problem.
- Showing a score for a draft computed against a different condition set than the main run.
- Diagnosing a stale run after conditions changed: `_refresh_run` first.
