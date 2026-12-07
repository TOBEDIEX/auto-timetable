---
name: cp-sat-modeling
description: How the OR-Tools CP-SAT timetable model in app/solvers/cpsat.py is built and how to change it safely - two stages, two phases, optional blocks with big cost, Hall-type room constraints, keep-weights for stable regeneration, batching for large inputs, determinism and time limits. Use when adding or changing a hard/soft constraint, tuning solve time or quality, debugging unplaced subjects or slow solves, or asked about "the solver", "CP-SAT", "model", "objective".
---

# CP-SAT modeling for the timetable

> **Keep current - always.** What is written here comes from the rules, data and code of the rounds seen so far (state: Dec 2026, regional prep). When the judges hand out a new rule, column, lottery list or validator behaviour, **that comes first**: follow it, probe the judges' real validator, then update this skill (and `retc-rules-catalog`) in the same change. If this file and the validator disagree, the validator wins.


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

## Standalone essentials (rebuild from this alone)
Model sketch with OR-Tools (`pip install ortools`): one boolean per (unit, option), exactly-one-or-unplaced per unit, no-overlap by resource and slot, a big reward for placing.
```python
from ortools.sat.python import cp_model
m = cp_model.CpModel()
BIG = 10_000                                   # placing a period is worth far more than any wish
x = {}                                         # x[u, o] = unit u starts at option o = (day, start)
for u in units:                                # unit = one block of a course (length 1..4 periods)
    for o in options[u]:                       # options pre-filtered: teacher free, group free, not in break, inside a run
        x[u, o] = m.NewBoolVar(f"x{u}_{o}")
    placed = sum(x[u, o] for o in options[u])
    m.Add(placed <= 1)                         # NOT == 1: a unit may stay unplaced, so the model is never infeasible
def covers(u, o):                              # the (day, period) cells a unit occupies
    d, s = o; return [(d, s + i) for i in range(length[u])]
for res in ("teacher", "group"):               # at most one unit per resource per cell
    for key, cell in resource_cells[res]:
        m.Add(sum(x[u, o] for u, o in cell_users[res][key, cell]) <= 1)
# rooms (stage 1): Hall-type bound per room type per cell: units needing type T <= number of rooms of type T
m.Maximize(BIG * sum(length[u] * sum(x[u, o] for o in options[u]) for u in units) - soft_penalty)
solver = cp_model.CpSolver(); solver.parameters.max_time_in_seconds = limit; solver.parameters.random_seed = 1
solver.parameters.num_workers = 1              # deterministic; more workers = faster but may differ run to run
```
- **Two phases**: A maximise placements only; B fix `placed >= A` and minimise soft terms, with A's solution as a hint (`m.AddHint`). Wishes must never cost a placement.
- **Rooms in two stages**: stage 1 decides *when*, with a Hall-type count per room type (eligible rooms are nested by capacity); stage 2 assigns concrete rooms best-fit first.
- **Joint classes**: force paired groups to the same option; count the teacher and room once.
- **Stable regenerate**: add `KEEP_WEIGHT * (1 - x[u, previous_option])` so a new rule moves as few blocks as possible.
- **Block policy**: block lengths from `piece_lengths(periods, max_block)`; options only start inside an unbroken run (never across lunch/break); default max block 4 (5 if a 5-period unbroken afternoon exists). Rule "ห้ามซอยคาบ" = fewest blocks, one block per day per subject (see `retc-rules-catalog` §5.1).
- Scale: > ~60,000 start variables -> batches of groups with already-fixed occupancy; fall back to greedy for a batch that cannot finish. Time limit about `10 + units/8` s (max 240); real judge-size data needs 20-45 s.
- Tests assert **properties** (no clash, all placed, rule respected), never exact placements.
