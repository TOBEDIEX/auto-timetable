# Mistakes already made - and the rule each produced

## UX confusions the user reported
| What happened | Rule |
|---|---|
| Week picker used a date input; user found it confusing ("งงๆใช้ยาก") | Offer a list of labelled weeks (this week, next week, range). Only Mondays make sense, so never ask for an arbitrary date. |
| User could not tell whether they were looking at the main timetable or a single week | Any mode switch needs: a segmented switch, a banner naming the mode, and a frame/colour on the content. |
| Two groups (X/1, X/2) showed identical timetables and the user asked "ทำไมมันซ้ำ" | When data looks duplicated on purpose, explain it where the user sees it, and give a switch if both interpretations are legitimate. |
| Results page buried the answer under charts and numbers | Verdict strip first ("พร้อมส่งกรรมการ"), at most 3 reasons, details one click away. |
| Constraints had to be typed in Thai | Structured form with lists; echo the understood sentence before applying. |
| Internal words ("ตัวตรวจอิสระ", CP-SAT, agent loop) in user text | Plain-Thai wording pass before every release. |
| Failing state was a giant red block that pushed the timetable off-screen | Cap reasons at 3 and shorten them; keep the main content visible. |
| Toolbar wrapped to a second row | Set max widths on selects, `white-space:nowrap` on checkboxes; check at the real viewport. |
| Legend listed a category with zero items | Hide empty categories. |
| Invented a "natural-looking" idea with no standard | Say plainly there is no ground truth; show facts, not a score. |

## Engineering slips
| What happened | Rule |
|---|---|
| Our own checker flagged things the judges' validator did not (practice subjects counted differently) | The external validator is the source of truth. Reproduce its rules, test our checker against its verdicts, and re-check after every change. |
| A test fixture came from a 5-second run with unplaced subjects, so the real validator rejected it | Every generated fixture must be validated by the real validator before it is committed. Short runs leave subjects unplaced. |
| `open(p,'w').write(open(p).read())` emptied a source file | Never open a file for writing in the same expression that reads it. Use the Edit tool, and check `git diff --stat` after scripted edits. Commit often so a file can be restored. |
| A dict used the key `"kind"` for two meanings | Name keys by meaning; grep for existing keys before adding one. |
| Assumed a list was a set (`defaults_off.add`) | Check the actual type in the code before calling methods on it. |
| A test assumed a group had no rows when other subjects legitimately existed | Assert exactly what the rule promises, nothing wider. |
| "Common subjects only" joint mode failed the real validator | A convenience option that can fail the official check needs a warning, and must not be the default. |
| Solver output differs between runs (CP-SAT) | Validate the exact file you will submit; never reuse an earlier result's verdict. |
| Playwright waited on panels that are hidden by design | Wait for an element that is really visible; reach hidden steps through the app's own function (e.g. `goStep(4)`). |

## Process errors
| What happened | Rule |
|---|---|
| A Stop hook asks to commit while tests are still running | Say tests are pending; commit and push only after the full suite passes. |
| Almost verified only the passing state of a new UI | Test both: pass and fail states, the confirm dialog, empty and error states. |
| Built features the user had not confirmed (PDPA scope, natural-looking card) | If the scope has options that change the build, ask once with a recommendation, then build. |
| Risk of touching the protected branch | Work only on the branch the user named; never push `claude/initial-import` without explicit permission. |
| Temptation to adjust timestamps or history to look consistent | Never falsify timestamps or history. |
| A demo server kept running during the full test suite | Stop other CPU-heavy processes before timing-sensitive tests. |
