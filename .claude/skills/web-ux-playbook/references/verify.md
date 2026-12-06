# How to verify a web change

## 1. Syntax and unit level
- `node --check app/static/app.js` after JS edits.
- Run the focused tests for the area first (seconds), then the full suite.
- Full suite is long (about 11 minutes here): start it in the background, wait with a monitor, do not poll. Stop demo servers first so solver timing tests are not starved.

## 2. Real browser with Playwright
Pre-installed Chromium works with `require('playwright')`. A good script:
- seeds a demo data directory and starts the app on its own port (`TT_DATA_DIR=... uvicorn app.main:app --port 87xx`);
- logs in by reusing the saved cookie and tab storage (`addInitScript` for the college id; switch off the first-run guide);
- registers `pageerror` and `dialog` handlers (print dialog text, accept or dismiss on purpose);
- takes screenshots at the real viewport (1400x900 desktop, also 390 wide for phone) and reads them;
- prints the visible text of the key element (`innerText`) so the check is not only visual;
- reaches hidden wizard steps through the app's own navigation function.
Check **every state you built**: ok, failing, empty, running, error, confirm dialogs.

## 3. External source of truth
When a third party scores the result (the judges' validator), run the real thing on the exact output with a script, parse the report, and compare with the in-app verdict. When they disagree, the external one wins; fix the in-app checker and add a test with a real-validator-derived expectation.

## 4. Before saying "done"
- Say which checks passed and which did not run.
- If something failed, report it with the output; do not hide it.
- Then commit on the working branch with the repository's attribution lines, and push.
