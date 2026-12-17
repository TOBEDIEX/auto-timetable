---
name: retc-feature-inventory
description: Self-contained inventory of the features a school timetable web system for the RETC Auto Table competition should have (regional and national level), grouped by area and ranked by effect on score and on competition-day risk, with what the existing RETC Auto Table already has and what is still missing. Use when planning or reviewing the product, deciding what to build next, starting a new level (regional/national) or a rewrite, writing a demo script, or when the user asks "what features should it have", "ฟีเจอร์ควรมีอะไรบ้าง", "did we forget anything", "what's missing".
---

# Feature inventory for a competition-grade timetable web

> **Keep current - always.** This list reflects the RETC Auto Table at Dec 2026 (provincial look, regional prep branch). New rules or a new level's brief come first: re-rank, add, delete here accordingly. Priority = effect on the competition result and on the risk of failing on the day. P0 = without it you lose points or the file is rejected; P1 = judges/users will notice; P2 = polish.

Statuses: **HAVE** (built and tested), **PART** (partly), **GAP** (not built / decision pending).

## A. Getting data in
| P | Feature | Status |
|---|---|---|
| P0 | Upload the judges' 7 CSVs (single files, a ZIP, or a multi-sheet Excel); detect file kinds by name AND by header; tolerate BOM, delimiters, odd headers | HAVE |
| P0 | One-click "load sample data" (small/medium/large) so anyone can try without files | HAVE |
| P0 | Downloadable templates (7-CSV ZIP, Excel, single-table CSV, JSON) | HAVE |
| P1 | Merge/append several uploads (new teachers, new groups) without losing earlier data | HAVE |
| P1 | Auto-fix harmless problems (trim, duplicate ids, case) and **report every fix** | HAVE |
| P1 | Column mapping screen for files with unknown headers (and an optional LLM helper that only proposes) | HAVE |
| P2 | Paste a table straight from Excel in the manage page | GAP |
| P2 | Sample data that includes room capacity and group-unavailable columns (so Hard 9/10 can be demonstrated) | GAP |

## B. Checking the data before solving
| P | Feature | Status |
|---|---|---|
| P0 | Findings list with severity; fatal problems **stop** generation with a plain explanation (never generate from broken data silently) | HAVE |
| P0 | Capacity pre-check: teacher hours, room hours, joint classes - say "cannot fit" BEFORE solving, with arithmetic | HAVE |
| P1 | Edit data in the browser (manage page: add/edit/delete teachers, rooms, groups, subjects, registrations) with Thai labels, dropdowns for references, next free code suggested | HAVE |
| P1 | Warn that editing data clears the current timetable and conditions (and offer to re-apply the conditions) | PART (warning only; re-apply option is a pending user decision) |

## C. Rules / conditions
| P | Feature | Status |
|---|---|---|
| P0 | **Structured special-rule form** (pick teacher/room/group/subject/days/periods from lists; no typing) for the lottery rules | HAVE |
| P0 | Add / list / remove / undo a rule; removing restores the exact previous state | HAVE |
| P0 | Preview what a rule would move before confirming | HAVE |
| P1 | Thai sentence entry ("ครูสมชายไม่ว่างวันศุกร์") parsed by rules, optional LLM proposes - always validated, always confirmed by a click | HAVE |
| P1 | Defaults visible as removable rules (the system never hides an assumption) | HAVE |
| P1 | Rules covering: unavailable teacher/group/room, blocked time, caps per day/week, pins/forbids, practice subjects per day, joint classes, advisor-only teachers, every-day teachers, wishes (avoid times, even load, same teacher) | HAVE |
| P1 | A genuinely new unseen rule kind can be added in about a day (see `lucky-challenge-adaptation`) | HAVE (process) |

## D. Solving
| P | Feature | Status |
|---|---|---|
| P0 | Always return the best **partial** timetable plus reasons for anything unplaced; never "error: infeasible" | HAVE |
| P0 | Hard rules never broken for a wish; periods placed > soft terms | HAVE |
| P0 | Regenerate after a rule change **moves as few blocks as possible** | HAVE |
| P1 | Progress/cancel for long jobs; sensible auto time limit | HAVE |
| P1 | Large inputs via batches with fallback engines | HAVE |
| P1 | "Why can't it fit" explanation + repair options + draft comparison (shortfall tools) | HAVE |

## E. Verification and honesty
| P | Feature | Status |
|---|---|---|
| P0 | **Independent checker** that shares no code with the solver | HAVE |
| P0 | Mirror of the judges' validator rows on the exact `output.csv`; "ตรวจไม่ได้" is never a pass | HAVE |
| P0 | Readiness strip: ready / not ready, up to 3 reasons, one next action | HAVE |
| P0 | Download of `output.csv` gated until the lottery rules question has been asked (a reminder, not a block) | HAVE |
| P1 | Score-sheet view with each row's "อ่านว่า ..." reading | HAVE |
| P1 | Tell the user plainly which score rows are unavoidable and why | HAVE |
| P2 | A card "ตารางดูเป็นธรรมชาติไหม" - **advised to skip** (no objective criterion); a plain "ข้อสังเกตเรื่องความสะดวก" list is the safer form | GAP (decision pending) |

## F. Viewing and editing the timetable
| P | Feature | Status |
|---|---|---|
| P0 | Timetable per group, per teacher, per room; weekly grid with break column | HAVE |
| P1 | Main timetable vs per-week overlay (change one week only) | HAVE |
| P1 | Cancel a class for one week -> it stays on the list of คาบค้างสอน until a make-up (ชดเชย) is placed in that or any week, checked by the same hard rules; a joint class is made up as one | HAVE (weekdays only; weekend make-ups are GAP) |
| P1 | Substitute teacher (สอนแทน) for one week: same day/time/room, teach.csv first, others only when the admin confirms; joint class taken as one | HAVE |
| P1 | Teacher leave request -> proposed fixes -> admin approval | GAP |
| P1 | Drag/move a block with legal-target hints and undo; clash explained, not blocked silently | HAVE |
| P1 | Search anything (teacher/group/room/subject) | HAVE |
| P1 | Student/teacher personal pages after sign-in | HAVE |
| P2 | Statistics dashboard (coverage, rule pass ring, load per teacher, heat map) | HAVE |

## G. Exporting
| P | Feature | Status |
|---|---|---|
| P0 | `output.csv` in the 6-column format, UTF-8 | HAVE |
| P1 | PDF (Thai fonts embedded, wrapped text) and Excel with the college's letterhead/logo | HAVE |
| P1 | Preview of the official file before download | HAVE |

## H. People, colleges, operations
| P | Feature | Status |
|---|---|---|
| P1 | Roles: admin / teacher / student; sign-up with approval; password change | HAVE |
| P1 | Several colleges (workspaces) with logos; per-college storage | HAVE |
| P1 | Backups/snapshots, audit log, per-college restore | HAVE |
| P1 | Security: signed sessions, login lockout after repeated failures, refuses insecure default accounts in production, admin-only writes | HAVE |
| P1 | **PDPA**: notice + consent, export/delete my data, optional masking of teacher names | GAP (scope decision pending: notice+consent / +tools [recommended] / +masking) |
| P2 | Health endpoint, environment-driven settings, deploy doc | HAVE |

## I. UX (see `web-ux-playbook`)
Home with "what to do first", step order Upload -> Check -> Rules -> Generate -> Review -> Export, plain Thai wording, light/dark, mobile, keyboard focus, no jargon, every number explained. **HAVE**; the **regional skin** (a different look, same functions) is in design - **GAP** until approved and built; national level after that.

## J. Competition-day safety net
Rehearsal data, a demo script, a timed run-through, offline-capable fonts (bundled), a script that runs the real validator on the exact output file. **HAVE** (see `retc-competition-day`). Missing and worth doing: a printed one-page checklist and a second machine with the same build.

## How to use this list
1. Start of a round: re-read the new brief, add features it implies, re-rank. 2. Before building: make sure the feature serves a P0/P1 row; otherwise ask why. 3. After building: update the status here in the same commit.
