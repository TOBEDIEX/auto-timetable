# How the judges' validator reads the data (learned in rehearsal)

- Pairs X/1 and X/2 are ONE group to the validator. Subjects registered identically for both count once, so a joint class is one output row, not two.
- Special "practice 1-4" counts subjects with theory=1 and practice=4, merged across the pair.
- Hard 9 (room capacity) and Hard 10 (group unavailable) need columns the sample data may not have; without them the validator says it cannot check.
- Hard 6 failures after a quick run usually mean subjects were left unplaced: regenerate with the normal time limit.
- Lottery constraints seen in rehearsal (they change each round): a teacher not teaching Friday afternoon, one room banned, practice 1-4 at most one on Monday, a teacher not teaching Thursday periods 1-2.
- The app exports one week's timetable with `&week=YYYY-MM-DD`, but the official output.csv is for the main timetable only (week + official export is refused).
