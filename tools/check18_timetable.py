"""Measures a solved timetable against the checkable conditions of the competition score sheet (8, 9, 11/12, 13, 15, 16 and teacher hours)."""
import sys; import os; sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from collections import defaultdict
from app import official
from app.loader import auto_load
from app.agent import run_agent
prob, _ = auto_load(official.sample_files(groups=8))
run = run_agent(prob, "cpsat", 1, 20)
pl = run.placements; cfg = prob.config
print("placed", run.metrics["placed_periods"], "/", run.metrics["demand_periods"], "| hard ok:", run.verification["ok"])
# 2/1: teacher weekly hours
load = defaultdict(int)
for p in pl: load[prob.courses[p.course_id].teacher_id] += p.length
vals = sorted(load.values()); print("teacher weekly hours: min", vals[0], "max", vals[-1], "all:", vals)
# 8: every group-day starts at period 1
gd = defaultdict(list)
for p in pl: gd[(prob.courses[p.course_id].group_id, p.day)].append(p.start)
first1 = sum(1 for v in gd.values() if min(v) == 0); print(f"cond8 group-days starting at 08:00 (period 1): {first1}/{len(gd)}")
# 9: ends by 17:00 (period 9 ends 17:00 -> period index<=8 ... compute end time)
late = 0
for (g, d), v in gd.items():
    ends = [p.start + p.length for p in pl if prob.courses[p.course_id].group_id == g and p.day == d]
    if cfg.time_of(max(ends)) > "17:00": late += 1
print(f"cond9 group-days ending after 17:00: {late}/{len(gd)}")
# 11/12: a course whose sessions on the same day are not adjacent / course split into several sessions
split = defaultdict(list)
for p in pl: split[p.course_id].append(p)
multi = sum(1 for c, v in split.items() if len(v) > 1); sameday = sum(1 for c, v in split.items() if len({x.day for x in v}) < len(v))
print(f"cond11/12 courses taught in >1 session: {multi}/{len(split)} (same-day twice: {sameday})")
# 16: one teacher per subject
subj = defaultdict(set)
for c in prob.courses.values(): subj[c.code or c.subject].add(c.teacher_id)
print("cond16 subjects taught by >1 teacher:", sum(1 for s in subj.values() if len(s) > 1), "/", len(subj))
# 15: spread
import statistics; print("cond15 teacher hours stdev:", round(statistics.pstdev(vals), 2))
# 13: teachers teaching every day
days = defaultdict(set)
for p in pl: days[prob.courses[p.course_id].teacher_id].add(p.day)
print("cond13 teachers teaching all", cfg.days, "days:", sum(1 for d in days.values() if len(d) == cfg.days), "/", len(days))
