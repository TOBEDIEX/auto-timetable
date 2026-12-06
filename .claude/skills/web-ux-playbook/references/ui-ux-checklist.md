# What a complete web app has

## Pages and navigation
- **Home / start**: what this tool is for and the next step; if work exists, where it stands.
- **Data in**: upload or import, with a check step that lists problems *before* the user continues (severe problems block, small ones warn).
- **Main work page**: the thing the user came for (e.g. the timetable) shown first, big. Controls above or beside it, not between the user and the content.
- **Settings / conditions**: rules the user can add and remove. Every added rule is listed and removable ("ยกเลิกเงื่อนไขนี้").
- **Results / report**: verdict first, details collapsible, link from the verdict to the details.
- **Search / lookup**, **summary / dashboard** for people who need to see the whole.
- **Admin**: users, status, backups, audit log. Hidden from non-admins.
- **Help**: a short guide in plain language, reachable from every page; first-run guide that can be switched off.
- Sidebar or top menu: current page highlighted, counts as small badges (e.g. number of conditions), steps in work order.

## Every screen must handle these states
| State | What to show |
|---|---|
| Empty | what this is, and the button that fills it |
| Loading | a skeleton or text, never a blank gap |
| Running a long job | progress bar, elapsed time, cancel button, what the system is doing now |
| Success | a quiet confirmation (toast) and the changed result visible |
| Partial / warning | what is incomplete and how to fix it |
| Error | what happened, why if known, what to do |
| No permission / logged out | a clear login prompt, not a broken page |

## Forms
- Visible label for every field; helper text only when it prevents a mistake.
- Choose from lists when options are known; numbers use number inputs with min/max.
- Validate against the real data on the server; show the problem next to the field and keep what the user entered.
- Add several items, then apply once. Show the list of pending items with a remove button.
- Defaults that are right for most users; "advanced" options folded away and marked optional.

## Feedback and trust
- After any change that regenerates results, say it is regenerating and show the progress.
- Show the source of every verdict ("ตรวจด้วยตัวตรวจของกรรมการ"), and what could not be checked and why ("ตรวจไม่ได้ ข้อมูลไม่มี").
- Offer undo or a way back for every change (remove condition, discard draft). A draft never replaces the main result unless the user chooses it.
- Keep an audit trail for changes that affect other people.

## Accessibility and responsive
- Text contrast AA at least, in light **and** dark mode. Tokens on `:root`, dark overrides in `prefers-color-scheme` and a `[data-theme]` switch; give `body` an explicit background.
- Visible keyboard focus, labels for icon buttons (`aria-label`), `aria-live` for status messages, `[hidden]` must really hide.
- No colour-only meaning: pair colour with an icon or word (✓ / !).
- Works at phone width; side gutters about 16px; tables scroll inside their own wrapper.
- Respect reduced motion. Animate only what answers an action (opening, confirming).

## Thai typography and wording
- Use a Thai-capable pair (display + body), body at least 16px, generous line-height (Thai marks stack above and below).
- Buddhist-era dates when users expect them (d/m/BE); week pickers as labelled lists ("สัปดาห์นี้", "สัปดาห์หน้า", date range), not raw date inputs.
- Short sentence case labels. Verbs on buttons. Avoid English jargon; if a technical term is needed, put it in a small note.

## Security and privacy
- Authentication on every write; admin-only actions checked on the server, not only hidden in the UI.
- No default password in production; show a clear warning until it is changed.
- Validate every input on the server. Never trust uploaded files.
- Personal data (student, teacher names): privacy notice and consent, a way to export or delete a college's data, minimise what shared views show (PDPA).
- Do not put personal details in requests to outside services.

## Data safety
- Backups and restore, export in the formats people need (CSV, PDF, print view).
- Each college's data separated; the page always states which college is open.
- Nothing is overwritten silently: confirm replacing data, keep the previous version where cheap.
