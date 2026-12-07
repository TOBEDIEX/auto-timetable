---
name: automated-test-engineering
description: How to test the RETC auto-timetable system - pytest layout, API tests with TestClient, handling the non-deterministic CP-SAT solver, positive and negative tests, real-validator-derived expectations, fuzz, Playwright UI smoke scripts, running the 11-minute suite in the background, and the commit-after-green rule. Use when adding or fixing tests, when a test is flaky or slow, before committing or pushing, or when asked "how do we know this works".
---

# Automated test engineering

> **Keep current - always.** What is written here comes from the rules, data and code of the rounds seen so far (state: Dec 2026, regional prep). When the judges hand out a new rule, column, lottery list or validator behaviour, **that comes first**: follow it, probe the judges' real validator, then update this skill (and `retc-rules-catalog`) in the same change. If this file and the validator disagree, the validator wins.


## Layout
`tests/` (~560 tests, ~11 min): unit and API tests per area (`test_conditions`, `test_judge_validator`, `test_weeks`, `test_official`, `test_messy_import`, `test_security`, `test_special_form`, ...), fixtures in `tests/fixtures/`. `tools/fuzz.py` (planted-answer stress), `tools/rehearse.py` (condition rehearsal), `tools/ui_smoke_*.js` and ad-hoc Playwright scripts (UI).

## Running
- Focused first: `PYTHONPATH=. python -m pytest tests/test_x.py -q` (seconds).
- Full suite in the **background**, wait with a monitor, do not poll; stop other CPU-heavy processes (demo servers) first or time-limited solver tests starve.
- Environment: `TT_DATA_DIR` set to a temp dir at the top of the test module; `conftest.py` resets the staged upload between tests.

## API test pattern
```python
os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())
c = TestClient(app); c.post("/api/login", json={...})
c.post("/api/auto/import", files=[("files", (n, d)) for n, d in _files()], data={"start": "false"})
job = c.post("/api/generate", json={"method": "cpsat", "seed": 1, "time_limit": 6}).json()["job_id"]
# poll /api/jobs/{id} until status != "running"
```
Cheap endpoints (options, check, list) need no solve - test them without generating.

## Writing good tests
- **Assert properties, not placements**: CP-SAT is non-deterministic. Check no clash, all placed, the rule respected, the base timetable unchanged.
- **Positive and negative**: one case where the rule must bite, one where it must not. For checkers, an output that breaks only that rule.
- **Real-validator-derived expectations** for anything the judges score; fixtures validated by the real validator.
- **Assert exactly what the rule promises** - not wider (a test assuming a group had no rows broke when non-joint subjects legitimately existed).
- **Revert tests**: apply a condition, remove it, state returns to the original.
- **Persistence tests**: reload the app state (`_restore`) and compare.
- **Security tests**: anonymous client gets 401; non-admin cannot write.
- Give solves a time limit (6-20 s) and small data; use `small` samples.

## UI testing
Playwright (preinstalled Chromium): seed a demo data dir, start uvicorn on its own port, reuse the saved login cookie and college id, register `pageerror` + `dialog` handlers, screenshot at 1400x900 and 390 wide, print `innerText` of key elements, test pass **and** fail states and confirm dialogs. Reach hidden wizard steps through the app's own function (`goStep(4)`). Run `node --check app/static/app.js` after JS edits.

## Before commit
1. Focused tests, then the full suite green.
2. Say what ran and what did not.
3. Commit on `fix/regional-prep` only after the suite passes; never push `claude/initial-import`; do not falsify history or timestamps.
4. A stop-hook asking to commit while tests run is answered with "tests pending".

## Flaky tests
Re-run alone; if it passes alone and fails in the suite, look for shared state (module-level `S`, staged uploads, data dir). If timing-based, widen the time limit, not the assertion.

## Standalone essentials (rebuild from this alone)
- Layout: one test module per feature; API tests with FastAPI `TestClient`; pure tests for importers/checkers; a UI smoke script with Playwright (real browser, screenshot, console errors) for anything visual.
- The solver is non-deterministic across machines: assert **properties** (no clash, everything placed, rule respected, verifier ok), not exact cells; for hard cases fix `seed` and one worker.
- Every rule needs a **positive** test (the rule bites) and a **negative** one (it does not over-trigger); every importer fix needs a before/after pair; every regression gets a test first.
- Expectations come from the **real validator** (record the verdict of a known file and assert the mirror agrees), not from our own checker.
- Fuzz: random messy files must never crash (error or partial result only).
- The full suite takes ~11 minutes (560 tests at Dec 2026). **A background run dies when the session pauses** (seen twice): start it with `setsid nohup`, watch it with a monitor *inside the same turn*, and only end the turn when it finishes. Stop demo servers before a full run.
- Rule: **commit and push only after the full suite passes**; if it cannot finish, say so and do not commit. Never skip a failing test to get green.
