"""Random stress test of the whole pipeline (files -> loader -> agent -> verifier), with a PLANTED answer.

Every case is built from a timetable that is valid by construction (so a complete answer exists), then written as the
competition's 7 CSV files, optionally with the mess real files have (BOM, Windows Thai encoding, blank rows, duplicates,
unknown ids). Some cases are made impossible on purpose. The checks do not depend on the case:

  C1  nothing crashes (loader, agent)
  C2  the timetable has NO clash and breaks no rule, checked here again by a small independent checker (not verify.py)
  C3  the wall time stays within the limit (+ a small margin)
  C4  what is reported matches what is placed (no "complete" when periods are missing, reasons given when they are)
  C5  an impossible case is never reported as complete
  C6  (soft, reported not failed) a feasible case is placed completely; counted per tightness

Usage:  python tools/fuzz.py [--cases 30] [--seed 1] [--limit 10] [--big] [--keep DIR] [--only N]
A failing case is written to DIR/case_<seed>/ (the 7 files) so it can become a fixture.
"""
from __future__ import annotations

import argparse
import csv
import io
import os
import random
import sys
import time
import traceback
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri"]


def plant(rng: random.Random, n_groups: int, n_teachers: int, per_group: int, balance: float, policy_split: bool, n_periods: int = 12,
          break_after: int = 4):
    """A valid timetable by construction. Returns dict of what the CSVs need plus the planted facts."""
    periods = [p for p in range(1, n_periods + 1) if p != break_after + 1]
    halves = [[p for p in periods if p <= break_after], [p for p in periods if p > break_after]]
    t_busy, g_busy = set(), set()
    use = defaultdict(int)
    teach_of = {}
    subjects = []                       # (id, periods)
    regs = []                           # (group, subject)
    teacher_load = defaultdict(int)
    sessions_all = []

    def cut(p):
        if policy_split:
            out = []
            while p > 0:
                k = min(4, p)
                if 0 < p - k < 2 and k > 2:
                    k = p - 2           # never leave a 1-period tail (the system's own policy)
                out.append(k)
                p -= k
            return out
        k = rng.randint(max(1, -(-p // 5)), min(5, p))
        base = [p // k] * k
        for i in range(p % k):
            base[i] += 1
        rng.shuffle(base)
        return [min(4, b) for b in base] if max(base) <= 4 else None

    for g in range(n_groups):
        left, tries = per_group, 0
        while left > 1 and tries < 60:
            tries += 1
            p = rng.choice([2, 2, 3, 3, 4, 4, 5, 6, 7])
            p = min(p, left)
            parts = cut(p)
            if not parts or len(parts) > 5 or sum(parts) != p:
                continue
            days = rng.sample(range(5), len(parts))
            chosen = []
            ok = True
            for k, d in zip(parts, days):
                cands = []
                for half in halves:
                    for i in range(len(half) - k + 1):
                        seg = half[i:i + k]
                        if seg != list(range(seg[0], seg[0] + k)):
                            continue
                        if any((g, d, q) in g_busy for q in seg):
                            continue
                        day_load = sum(1 for q in periods if (g, d, q) in g_busy)
                        if day_load + k > 10:
                            continue
                        cands.append((sum(use[(d, q)] for q in seg) / k + rng.random() * (1 - balance) * 6, seg))
                cands.sort(key=lambda x: x[0])
                placed = False
                for _s, seg in cands[:8]:
                    free_t = [t for t in range(n_teachers) if all((t, d, q) not in t_busy for q in seg)]
                    if not free_t:
                        continue
                    t = min(rng.sample(free_t, min(3, len(free_t))), key=lambda x: teacher_load[x])
                    chosen.append((d, seg, t))
                    for q in seg:
                        g_busy.add((g, d, q)); t_busy.add((t, d, q)); use[(d, q)] += 1
                    teacher_load[t] += k
                    placed = True
                    break
                if not placed:
                    ok = False
                    break
            if not ok:
                for d, seg, t in chosen:
                    for q in seg:
                        g_busy.discard((g, d, q)); t_busy.discard((t, d, q)); use[(d, q)] -= 1
                    teacher_load[t] -= len(seg)
                continue
            sid = f"S{len(subjects) + 1:03d}"
            subjects.append((sid, p))
            regs.append((f"G{g + 1:02d}", sid))
            teach_of[sid] = sorted({t for _d, _seg, t in chosen})
            sessions_all.append((g, sid, chosen))
            left -= p
    n_rooms = max(use.values()) if use else 1
    return {"subjects": subjects, "regs": regs, "teach_of": teach_of, "n_rooms": n_rooms, "n_groups": n_groups,
            "n_teachers": n_teachers, "periods": n_periods, "break_after": break_after,
            "demand": sum(p for g, s, ch in sessions_all for _d, seg, _t in ch for p in [len(seg)]),
            "slot_use_max": n_rooms}


def write_files(rng: random.Random, pl: dict, mess: bool, impossible: bool, extra_teachers: float):
    """CSV bytes for the competition's 7-file format."""
    def table(header, rows):
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\r\n" if mess and rng.random() < 0.5 else "\n")
        w.writerow(header)
        w.writerows(rows)
        return buf.getvalue()

    subs = list(pl["subjects"])
    regs = list(pl["regs"])
    teach = {s: list(ts) for s, ts in pl["teach_of"].items()}
    nT = pl["n_teachers"]
    if extra_teachers:                                           # other teachers who could also teach the subject
        for s in teach:
            for t in range(nT):
                if rng.random() < extra_teachers and t not in teach[s]:
                    teach[s].append(t)
    if impossible:
        kind = rng.choice(["group_over_week", "no_teacher", "teacher_unknown"])
        g = f"G{rng.randint(1, pl['n_groups']):02d}"
        if kind == "group_over_week":
            have = sum(p for (gg, s) in regs if gg == g for ss, p in subs if ss == s)
            sid = "SX01"
            subs.append((sid, max(4, 56 - have)))
            regs.append((g, sid))
            teach[sid] = [0]
        elif kind == "no_teacher":
            sid = "SX02"
            subs.append((sid, 3))
            regs.append((g, sid))
        else:
            sid = "SX03"
            subs.append((sid, 3))
            regs.append((g, sid))
            teach[sid] = [nT + 5]
    files = {}
    srows = []
    for s, p in subs:
        th = rng.randint(0, p)
        srows.append([s, f"วิชา {s}", th, p - th, th + (p - th + 1) // 2])
    files["subject.csv"] = table(["subject_id", "subject_name", "theory", "practice", "credit"], srows)
    files["teacher.csv"] = table(["teacher_id", "teacher_name"], [[f"T{t + 1:03d}", f"ครู {t + 1}"] for t in range(nT)])
    files["room.csv"] = table(["room_id", "room_name"], [[f"R{r + 1:03d}", f"{r + 1:03d}"] for r in range(pl["n_rooms"])])
    files["student_group.csv"] = table(["group_id", "group_name", "student_count"],
                                       [[f"G{g + 1:02d}", f"กลุ่ม {g + 1}", rng.randint(10, 40)] for g in range(pl["n_groups"])])
    trows = [[f"T{t + 1:03d}" if t < nT else f"T{t + 1:03d}", s] for s, ts in teach.items() for t in ts]
    files["teach.csv"] = table(["teacher_id", "subject_id"], trows)
    k, ts = 0, []
    for d in DAYS:
        for p in range(1, pl["periods"] + 1):
            k += 1
            ts.append([k, d, p, f"{7 + p}:00", f"{8 + p}:00"])
    files["timeslot.csv"] = table(["timeslot_id", "day", "period", "start", "end"], ts)
    if mess:
        regs = regs + [r for r in regs if rng.random() < 0.03]                    # duplicated rows
        if rng.random() < 0.5:
            regs.append(("G99", subs[0][0]))                                       # unknown group
        if rng.random() < 0.5:
            regs.append((regs[0][0], "NOPE-1"))                                    # unknown subject
        rng.shuffle(regs)
    files["register.csv"] = table(["group_id", "subject_id"], regs)
    out = {}
    for n, text in files.items():
        if mess and rng.random() < 0.3:
            text = text.replace("\n", "\n\n", 1) if rng.random() < 0.3 else text + "\n,,\n"
        data = text.encode("utf-8")
        if mess and rng.random() < 0.25:
            data = b"\xef\xbb\xbf" + data                                          # BOM
        elif mess and rng.random() < 0.15:
            data = text.encode("cp874", errors="replace")                          # Windows Thai
        out[n] = data
    return out


def independent_check(prob, placements, break_after: int) -> list:
    """Clashes and rule breaks, from the raw placements only (does not use verify.py)."""
    bad = []
    t_at, g_at, r_at = {}, {}, {}
    g_day = defaultdict(int)
    for pl in placements:
        c = prob.courses.get(pl.course_id)
        if c is None:
            bad.append(f"placement of unknown course {pl.course_id}")
            continue
        slots = [(pl.day, pl.start + i) for i in range(pl.length)]
        if any(prob.config.is_break(s[1]) for s in slots):
            bad.append(f"{pl.course_id} crosses the break")
        for sl in slots:
            for key, table, who in (((c.teacher_id, *sl), t_at, "teacher"), ((c.group_id, *sl), g_at, "group"), ((pl.room_id, *sl), r_at, "room")):
                if key in table and not (c.joint and table[key] == c.joint and who != "room" or c.joint and who == "room" and table[key] == c.joint):
                    bad.append(f"{who} clash {key}")
                table[key] = c.joint or c.id
            g_day[(c.group_id, pl.day)] += 1
            t = prob.teachers.get(c.teacher_id)
            if t is not None and sl in t.unavailable:
                bad.append(f"teacher {c.teacher_id} at unavailable {sl}")
        if c.candidates and c.teacher_id not in c.candidates:
            bad.append(f"{c.teacher_id} may not teach {c.subject}")
    cap = prob.config.group_max_per_day
    if cap:
        bad += [f"group {g} day {d}: {n} > {cap}" for (g, d), n in g_day.items() if n > cap]
    seen = defaultdict(list)
    for pl in placements:
        seen[(pl.course_id, pl.day)].append(pl)
    return bad


def run_case(seed: int, limit: float, big: bool, keep: str | None):
    from app import loader
    from app.agent import run_agent

    rng = random.Random(seed)
    if big:
        ng, nt, pg = rng.randint(24, 40), rng.randint(40, 60), rng.randint(40, 50)
    else:
        ng, nt, pg = rng.randint(3, 14), rng.randint(5, 24), rng.randint(20, 48)
    balance = rng.choice([0.2, 0.6, 1.0, 1.0])
    pl = plant(rng, ng, nt, pg, balance, rng.random() < 0.5)
    impossible = rng.random() < 0.2
    mess = rng.random() < 0.4
    files = write_files(rng, pl, mess, impossible, rng.choice([0.0, 0.0, 0.05, 0.15]))
    total = pl["demand"]
    pressure = total / max(1, pl["n_rooms"] * 55)
    tag = f"seed={seed} g={ng} t={nt} rooms={pl['n_rooms']} periods={total} pressure={pressure:.2f} bal={balance} " \
          f"{'IMPOSSIBLE ' if impossible else ''}{'mess ' if mess else ''}"
    fails, soft = [], []
    t0 = time.time()
    try:
        prob, _issues = loader.auto_load(sorted(files.items()))
        load_s = time.time() - t0
        if load_s > 6 + 0.02 * len(prob.courses):
            fails.append(f"C3 loading the files took {load_s:.1f}s for {len(prob.courses)} registrations")
        t0 = time.time()
    except Exception:
        return tag, [f"C1 loader crashed: {traceback.format_exc(limit=3)}"], [], files, 0.0
    try:
        run = run_agent(prob, method="cpsat", seed=seed, time_limit=limit)
    except Exception:
        return tag, [f"C1 agent crashed: {traceback.format_exc(limit=4)}"], [], files, time.time() - t0
    wall = time.time() - t0
    run_case.last = run
    v = run.verification
    if v.get("conflicts"):
        fails.append(f"C2 verifier reports {v['conflicts']} rule breaks: " +
                     "; ".join(f"{c['key']}:{c['details'][:1]}" for c in v["checks"] if not c["ok"] and c["key"] != "coverage"))
    mine = independent_check(prob, run.placements, pl["break_after"])
    if mine:
        fails.append(f"C2 independent check: {mine[:3]} (+{max(0, len(mine) - 3)})")
    if wall > limit * 1.15 + 3:
        notes = next((r.get("notes") for r in (run.comparison or []) if r.get("method") == "cpsat"), None)
        fails.append(f"C3 wall {wall:.1f}s over the limit {limit}s; cpsat notes {notes}")
    demand = sum(c.periods for c in prob.courses.values())
    got = sum(p.length for p in run.placements)
    if (got == demand) != (v.get("unplaced_courses", 0) == 0) and not prob.skipped:
        fails.append(f"C4 placed {got}/{demand} but verifier says unplaced_courses={v.get('unplaced_courses')}")
    if got < demand and not (run.unplaced or prob.skipped or v.get("unplaced_courses")):
        fails.append("C4 periods missing but nothing is reported as unplaced")
    if impossible and v.get("ok"):
        fails.append("C5 impossible data reported as a complete, valid timetable")
    if not impossible and got < demand:
        soft.append(f"C6 incomplete {got}/{demand}")
    return tag + f"wall={wall:.0f}s placed={got}/{demand}", fails, soft, files, wall


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", type=int, default=30)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--limit", type=float, default=10)
    ap.add_argument("--big", action="store_true")
    ap.add_argument("--keep", default="/tmp/fuzz_fail")
    ap.add_argument("--only", type=int, default=None)
    a = ap.parse_args()
    seeds = [a.only] if a.only is not None else [a.seed + i for i in range(a.cases)]
    bad = soft_n = 0
    for s in seeds:
        tag, fails, soft, files, wall = run_case(s, a.limit, a.big, a.keep)
        mark = "FAIL" if fails else ("soft" if soft else "ok  ")
        print(f"{mark} {tag}", flush=True)
        for f in fails + soft:
            print("      ", f[:400], flush=True)
        if fails:
            bad += 1
            d = os.path.join(a.keep, f"case_{s}")
            os.makedirs(d, exist_ok=True)
            for n, data in files.items():
                open(os.path.join(d, n), "wb").write(data)
        soft_n += bool(soft) and not fails
    print(f"\n{len(seeds)} cases: {bad} failed, {soft_n} incomplete-but-valid")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
