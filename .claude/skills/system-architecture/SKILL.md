---
name: system-architecture
description: Map of the auto-timetable (RETC Auto Table) codebase - data flow from upload to export, module responsibilities, design principles (independent verifier, LLM only proposes, partial results instead of failure, severity gate), per-college storage - and where to change what. Use whenever you need to modify, extend, review or explain the system, add a feature, find "where is X done", or decide which layer a change belongs in, even if the user only says "add this to the web".
---

# System architecture

> **Keep current - always.** What is written here comes from the rules, data and code of the rounds seen so far (state: Dec 2026, regional prep). When the judges hand out a new rule, column, lottery list or validator behaviour, **that comes first**: follow it, probe the judges' real validator, then update this skill (and `retc-rules-catalog`) in the same change. If this file and the validator disagree, the validator wins.


Python 3.13, FastAPI, SQLite (one DB, per-college workspaces), vanilla JS front end, OR-Tools CP-SAT. Run: `./run.sh` or `uvicorn app.main:app`. Tests: `PYTHONPATH=. pytest -q tests` (~11 min).

## Data flow
```
upload ─► loader.py / official.py / relational.py ─► autofix.py (repairs, each reported)
        ─► filecheck.py + severity.py (findings, weight 0-100; ≥80 STOP)
        ─► merge.py (append semantics for the 7-file format)
        ─► conditions.py (user rules, defaults) ─► agent.py (plan → act → check)
        ─► solvers/{cpsat,dense,greedy,ga}.py ─► verify.py (independent)
        ─► metrics.py, rubric.py, judge_validator.py ─► views.py / export (PDF, XLSX, CSV, output.csv)
```
`main.py` holds the API and the per-college workspace middleware (`X-College` header or session cookie, `S` = state). `weeks.py` = per-week overlay on a run. `store.py` = SQLite persistence (`save_state`). `static/` = `index.html`, `app.js`, `app.css`.

## Principles (each one prevents a past failure)
- **The verifier shares no code with the solvers** (`verify.py`, tests with their own checker). Otherwise a solver bug hides itself.
- **The model is never "infeasible"**: every block may stay unplaced at a huge cost, so we always return the best partial timetable plus reasons.
- **LLM proposes, code decides**: `assistant.py` proposals are validated against real data and need a click to apply; a rule-based Thai parser (`rules_th.py`) works without any key.
- **Stop instead of lying**: fatal data problems block generation (severity gate). Missing data = "ตรวจไม่ได้", never "ผ่าน".
- **Everything the system assumed is shown to the user** (data adjustments are reported, defaults are named).
- **One source of truth per setting**: file column → config file → document default.
- **Conditions are records** (id/action/text/key + extras) that can be listed and removed; revert must restore the exact previous state.

## Where does my change go?
| Change | Layer |
|---|---|
| New input column / file format | loader/official/relational + filecheck + test_messy_import style test |
| New user rule | conditions.py (see `timetable-constraint-engine`) |
| New solver constraint | solvers/cpsat.py **and** dense.py, greedy.py, verify.py (see `cp-sat-modeling`) |
| New check on results | verify.py / rubric.py / judge_validator.py |
| New screen/control | static/index.html + app.js + app.css; API in main.py; see `web-ux-playbook` |
| Export | report_pdf.py / report_xlsx.py / main.py export endpoints |

## Working rules
Work on `fix/regional-prep`; never touch `claude/initial-import` without explicit permission. Add a test with every change; commit after the suite passes.

## Standalone essentials (rebuild from this alone)
Minimum viable architecture for a competition timetable web, in build order:
1. **Data model**: Teacher, Room(type, capacity), Group(size, advisor), Course(group, subject, teacher candidates, theory+practice hours, room type), Config(days, periods, break periods, group max/day, block policy). Hours of a course = theory + practice.
2. **Importer** reading the 7 CSVs / Excel / ZIP tolerantly -> Problem + a list of reported fixes and findings.
3. **Severity gate**: findings with weight; fatal ones stop the run with a Thai explanation.
4. **Conditions** (rules) layered on the Problem (see `timetable-constraint-engine`).
5. **Solver** with partial results (see `cp-sat-modeling`); fallback engines.
6. **Independent verifier** with no shared code (see `independent-schedule-verification`) + a mirror of the judges' validator rows.
7. **API** (FastAPI is fine): login/me, import, problem, generate (as a cancellable job), timetable, conditions CRUD, special-form options/check/apply, status, export (csv/pdf/xlsx/output.csv), manage rows, colleges, admin.
8. **UI**: pages in task order (Home, Upload, Check, Rules, Generate, Review, Export) - see `web-ux-playbook`; features in `retc-feature-inventory`.
9. **Storage**: SQLite per-college workspace + snapshots/audit.
Principles: verifier independent; model never infeasible; LLM proposes, code decides; stop instead of lying; show every assumption; one source of truth per setting (file column > config file > document default); conditions are undoable records.
