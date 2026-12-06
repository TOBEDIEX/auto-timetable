---
name: cp-sat-modeling
description: How the OR-Tools CP-SAT timetable model in app/solvers/cpsat.py is built and how to change it safely - two stages, two phases, optional blocks with big cost, Hall-type room constraints, keep-weights for stable regeneration, batching for large inputs, determinism and time limits. Use when adding or changing a hard/soft constraint, tuning solve time or quality, debugging unplaced subjects or slow solves, or asked about "the solver", "CP-SAT", "model", "objective".
---

# CP-SAT modeling for the timetable

## Shape of the model (`app/solvers/cpsat.py`)
- **Unit** = one session of a course (`Problem.units()`, block lengths from `piece_lengths`). Each unit has options (day, start) from `common.build_options`, filtered by teacher/group/room availability, forbids, pins and breaks.
- **Stage 1** chooses *when*. Rooms are not variables here: a **Hall-type capacity constraint** per room type and size threshold is enough because eligible rooms are nested (capacity ≥ group size). This keeps hundreds of groups tractable.
- **Stage 2** assigns concrete rooms (best fit first, CP-SAT fallback).
- **Phase A** maximises placed periods with no soft terms (small, fast). **Phase B** keeps A's count as a floor, minimises soft penalties, warm-started from A.
- **Every unit may stay unplaced at cost `BIG`** (placing a period is worth 10000), so the model is never infeasible and unplaced units are reported with reasons by `agent.diagnose`.
- **Soft terms** use weights in `common.DEFAULT_WEIGHTS` (group gaps, teacher gaps, spread, late, avoid-times `AVOID_W`, soft end, every-day, evenness). Wishes may never cost a placement or break a hard rule.
- **Stable regenerate**: `KEEP_WEIGHT` charges for moving a block away from the previous timetable, so a changed condition moves only what it must (median 7 of 272 blocks in rehearsal).
- **Big inputs**: more than `MAX_VARS` (60,000) start variables → group batches with `Fixed` occupancy; a batch CP-SAT cannot finish falls back to greedy.
- **Joint classes**: `join_options` forces paired groups to the same time; the teacher and room are counted once (`joint_followers`).
- Determinism: one worker + seed = reproducible; more workers are faster but may differ run to run. Time limit default `10 + units/8` seconds (max 240) in `main.auto_time_limit`; joint data uses at least 45 s.

## Adding a constraint (checklist)
1. Write the rule in plain words and the exact data it needs (`model.py` field, `Config` or `Course` or `Teacher`).
2. Add it to `_build` in `cpsat.py` (hard: prune options or add linear constraints; soft: add a weighted term).
3. **Mirror it in every other engine**: `dense.py`, `greedy.py`, and `solvers/ga.py` if it uses the data, because the agent falls back between them. The practice-kind limit touched cpsat, dense, greedy and verify.
4. Teach the **independent verifier** (`verify.py`) the same rule, written separately.
5. Tests: a tiny problem where the rule must bite (positive) and one where it must not (negative); then solve and verify.
6. Time a medium dataset: add no variables per (unit × slot) unless needed.

## Performance pitfalls
- Model size is units × options. Cut options early (availability, forbids) before creating variables.
- A very tight lab utilisation (>90%) often cannot place everything; check with `filecheck.feasibility` before blaming the solver.
- Short runs leave subjects unplaced; judges' data needs about 20-45 s. Never export a timetable from a 5 s run as a fixture.
- Do not read a variable's value after a timeout without checking solver status.
- Do not rely on exact placements in tests; assert properties (no clash, all placed, rule respected).
