---
name: web-ux-playbook
description: Playbook for building or reshaping a web app so ordinary (non-technical, Thai-speaking) people can use it - what pages and states a web app needs, UI/UX rules, wording, forms, accessibility, how to verify it in a real browser, and the concrete mistakes already made on the RETC Auto Table project that must not be repeated. Use this whenever the user asks to build, redesign, polish or review a website/web app/dashboard/form, talks about UI, UX, ease of use (ใช้งานง่าย), หน้าเว็บ, หน้าตา, or asks "what should the web have", even if they never say "skill" or "UX".
---

# Web UX playbook

> **Keep current - always.** What is written here comes from the rules, data and code of the rounds seen so far (state: Dec 2026, regional prep). When the judges hand out a new rule, column, lottery list or validator behaviour, **that comes first**: follow it, probe the judges' real validator, then update this skill (and `retc-rules-catalog`) in the same change. If this file and the validator disagree, the validator wins.


The goal of every web page is that the person in front of it knows three things within five seconds: **where am I, what is the state of my work, and what is the one thing to do next.** Everything below serves that. The mistakes file exists because each item there was a real bug or a real confusion for the user - read it before shipping.

## How to work (in this order)

1. **Name the user and the job.** Who opens this page (teacher, admin, judge), under what pressure (competition day?), with what knowledge? Write the job in one sentence. A page that serves two jobs gets split or gets one clearly primary action.
2. **Decide the verdict first.** For any result page, the top of the page states the answer in plain words ("พร้อมส่งกรรมการ" / "ยังไม่ควรส่ง") with at most 3 reasons, then the details. Users should not have to interpret numbers to learn whether things are fine.
3. **Design all the states**, not only the happy one: empty, loading, running (with progress), partial, error, success, "needs data first". See `references/ui-ux-checklist.md`.
4. **Build small, reuse the existing design system** (tokens, fonts, components already in the repo). Do not introduce a second look.
5. **Verify in a real browser** (Playwright screenshots, console errors, the failing state as well as the passing one) and with the real tests. See `references/verify.md`. "It compiles" is not verification.
6. **Commit only after verification**, on the working branch the user named; protected branches are untouched without explicit permission.

## The rules that matter most

- **Show the current mode loudly.** If a screen can show "main" or "this week", "draft" or "final", the mode needs a switch, a banner and a visual frame. Users cannot tell otherwise.
- **Pick from lists instead of typing**, whenever the options are known (teachers, rooms, days, periods). Then echo what the system understood in a plain sentence *before* applying. Typing Thai free-form for rules is error-prone.
- **Plain words.** No internal vocabulary in user-facing text (solver names, "agent loop", "rubric"). Say what happens: "จัดตารางใหม่", not "re-run CP-SAT". Same action = same word everywhere.
- **Dangerous or irreversible actions ask once, clearly**, and say the consequence ("ถ้าส่งกรรมการอาจโดนตัดคะแนน"). Do not ask for harmless ones.
- **Errors say what happened and what to do.** No apologies, no codes alone.
- **Do not show things that are zero or meaningless** (a legend entry for a category with no items, a score nobody defined).
- **Do not invent a metric.** If there is no agreed standard (e.g. "looks natural"), show raw facts with examples, not a composite score, and name it honestly.
- **One primary button per area**, labelled with the verb ("ดาวน์โหลด output.csv"), not "Submit".
- **Small screens work too**: phone width, no horizontal page scroll, touch targets about 44px.

## Reference files

- `references/ui-ux-checklist.md` - what a complete web app contains: pages, navigation, states, forms, accessibility, Thai typography, security/PDPA, export/backup, help. Read when planning or reviewing a page.
- `references/mistakes.md` - mistakes already made here (UX confusions, engineering slips, process errors) with the rule each one produced. Read before you ship anything.
- `references/verify.md` - how to check a change: Playwright patterns, running the full suite in the background, verifying against an external source of truth.

## Related and a lesson
Product features and their priority: `retc-feature-inventory`; rules the UI must explain: `retc-rules-catalog`.
**"New look" is not "new workflow".** When the user asks for a different design for another competition level (regional/national), they mean the *same functions and steps* with a new look unless they say otherwise - ask once if unsure; do not invent a new workflow. Implement it as an opt-in **skin** (a CSS layer scoped by `data-skin="..."` loaded after the base styles; same HTML/JS, so tests are shared) with the fonts bundled; show real pages (screenshots of the actual app with the skin applied) before building in the repo, in light, dark and mobile; keep the menu complete at 1400px wide.
