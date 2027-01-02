"""The numbers behind the dashboard page: rooms, teachers, students' days, what the college is short of, and how healthy the timetable is.

Everything is counted from the data and the placements. There is no composite score: the health figure is the share of class days (one group on one
day) with nothing to remark on, and every remark is listed with its own rule, so each number can be checked by hand on the timetable."""
from __future__ import annotations

from collections import defaultdict

from .metrics import forced_late_group_days
from .model import DAY_NAMES, Problem

KIND_TH = {"computer_lab": "คอมพิวเตอร์", "electrical_lab": "ปฏิบัติการไฟฟ้า", "lecture": "ทฤษฎี", "hall": "บรรยายรวม"}   # the codes of the sections workbook
LONG_RUN = 5     # periods in a row without any break that count as "long" (a full morning is 4)
DAY_MAX = 7      # periods a day above which a group's day is called heavy (rule S3 of the sections format)
HEAVY, LIGHT = 80, 30   # % of a room's open time: used hard / often empty
TIGHT = 85       # % of the open room time that the subjects need: above it there is hardly any slack
NEAR = 90        # % of what a teacher can teach


def _open(cfg, closed) -> list:
    """Schedulable (day, period) slots left after breaks, closed times and this person's / room's own closed times."""
    return [(d, p) for d in range(cfg.days) for p in range(cfg.periods) if not cfg.is_break(p) and (d, p) not in cfg.blocked and (d, p) not in closed]


def _pct(n, of) -> int:
    return round(100 * n / of) if of else (100 if n else 0)


def _runs(ps) -> list:
    """Lengths of the runs of neighbouring periods (the lunch break is never in `ps`, so it ends a run)."""
    out, last = [], None
    for p in sorted(ps):
        if last is not None and p == last + 1:
            out[-1] += 1
        else:
            out.append(1)
        last = p
    return out


def rooms(prob: Problem, placements: list) -> list:
    cfg = prob.config
    used = defaultdict(set)
    for pl in placements:
        used[pl.room_id].update(pl.slots())
    out = []
    for r in prob.rooms.values():
        free = set(_open(cfg, r.unavailable))
        u = used.get(r.id, set())
        cap = len(free | u)
        pct = _pct(len(u), cap)
        out.append({"id": r.id, "name": r.name, "type": r.type, "seats": r.capacity, "used": len(u), "open": cap, "pct": pct,
                    "level": "heavy" if pct >= HEAVY else "light" if pct <= LIGHT else "normal",
                    "days": [{"used": sum(1 for d2, _p in u if d2 == d), "open": sum(1 for d2, _p in free | u if d2 == d)} for d in range(cfg.days)]})
    return sorted(out, key=lambda x: (-x["pct"], x["name"]))


def teachers(prob: Problem, placements: list, has_run: bool) -> dict:
    from .shortfall import teacher_capacity
    cfg = prob.config
    shared = prob.joint_followers()
    occ = defaultdict(lambda: defaultdict(set))
    for pl in placements:
        c = prob.courses.get(pl.course_id)
        if c and c.id not in shared:
            for d, p in pl.slots():
                occ[c.teacher_id][d].add(p)
    rows = []
    for t in prob.teachers.values():
        days = occ.get(t.id, {})
        per = [len(days.get(d, ())) for d in range(cfg.days)]
        got, want, cap = sum(per), prob.teacher_periods(t.id), teacher_capacity(prob, t.id)
        if not got and not want:
            continue
        run = max((n for ps in days.values() for n in _runs(ps)), default=0)
        pct = _pct(want, cap)
        rows.append({"id": t.id, "name": t.name, "dept": t.dept, "periods": got if has_run else want, "wanted": want, "capacity": cap, "pct": pct,
                     "per_day": per, "peak": max(per, default=0), "run": run, "max_per_day": t.max_per_day, "max_per_week": t.max_per_week,
                     "level": "over" if want > cap else "near" if pct >= NEAR else "normal"})
    rows.sort(key=lambda x: (-x["periods"], x["name"]))
    avg = round(sum(x["periods"] for x in rows) / len(rows), 1) if rows else 0
    return {"rows": rows, "avg": avg, "idle": len(prob.teachers) - len(rows)}


def groups(prob: Problem, placements: list) -> list:
    """Every group's week as its students live it: the periods of each day, the empty ones in between, the longest stretch without a break."""
    from .solvers.common import late_from
    cfg = prob.config
    late = late_from(cfg)
    occ = defaultdict(lambda: defaultdict(set))
    for pl in placements:
        c = prob.courses.get(pl.course_id)
        if c:
            for d, p in pl.slots():
                occ[c.group_id][d].add(p)
    out = []
    for g in prob.groups.values():
        days = []
        for d in range(cfg.days):
            ps = sorted(occ[g.id].get(d, ()))
            gaps = [p for p in range(ps[0], ps[-1]) if p not in ps and not cfg.is_break(p)] if ps else []
            days.append({"on": ps, "gaps": gaps, "run": max(_runs(ps), default=0), "late": sum(1 for p in ps if p >= late),
                         "end": cfg.time_of(ps[-1] + 1) if ps else ""})
        out.append({"id": g.id, "name": g.name, "size": g.size, "days": days, "gaps": sum(len(x["gaps"]) for x in days),
                    "run": max(x["run"] for x in days) if days else 0, "late_days": sum(1 for x in days if x["late"]),
                    "peak": max(len(x["on"]) for x in days) if days else 0, "study_days": sum(1 for x in days if x["on"])})
    return out


def bottleneck(prob: Problem, placements: list, trows: list) -> dict:
    """Is there enough of each kind of room, and enough teaching time in each department? Needs only the data (no timetable).
    Rooms are compared per kind AND per size: a class of 40 can only use the rooms that hold 40, so the tightest size is the one reported."""
    cfg = prob.config
    need = defaultdict(list)   # kind -> [(head-count, periods)], a class several groups take together needs one room once
    seen = set()
    for c in prob.courses.values():
        if c.joint:
            if c.joint in seen:
                continue
            seen.add(c.joint)
        need[c.room_type].append((prob.joint_size(c), c.periods, c.subject))
    at = defaultdict(lambda: defaultdict(set))
    for pl in placements:
        r = prob.rooms.get(pl.room_id)
        if r:
            for s in pl.slots():
                at[r.type][s].add(r.id)
    kinds = []
    for kind in sorted(set(need) | {r.type for r in prob.rooms.values()}):
        rs = [(r, len(_open(cfg, r.unavailable))) for r in prob.rooms.values() if r.type == kind]
        cls = need.get(kind, [])
        worst = None
        for size in sorted({s for s, _n, _x in cls} or {0}):
            dem = sum(n for s, n, _x in cls if s >= size)
            fit = [(r, n) for r, n in rs if r.capacity >= size]
            cap = sum(n for _r, n in fit)
            ratio = dem / cap if cap else (float("inf") if dem else 0)
            if worst is None or ratio > worst["ratio"] + 1e-9:
                worst = {"ratio": ratio, "size": size, "need": dem, "open": cap, "rooms": len(fit)}
        per_room = max((n for _r, n in rs), default=len(_open(cfg, set())))
        short = max(0, worst["need"] - worst["open"])
        peak = max(((len(v), s) for s, v in at[kind].items()), key=lambda x: (x[0], (-x[1][0], -x[1][1])), default=(0, None))
        pct = _pct(worst["need"], worst["open"])
        kinds.append({"kind": kind, "rooms": len(rs), "need": worst["need"], "open": worst["open"], "pct": pct, "size": worst["size"] if worst["rooms"] < len(rs) else 0,
                      "fit_rooms": worst["rooms"], "short": short, "add": -(-short // per_room) if short and per_room else 0,
                      "pct_plus": _pct(worst["need"], worst["open"] + per_room), "peak": peak[0],
                      "peak_at": f"{DAY_NAMES[peak[1][0]]} {cfg.time_of(peak[1][1])}" if peak[1] else "",
                      "level": "short" if short else "tight" if pct >= TIGHT else "ok"})
    kinds.sort(key=lambda x: (-x["pct"], x["kind"]))
    depts = defaultdict(lambda: {"need": 0, "open": 0, "teachers": 0, "over": []})
    for t in trows:
        x = depts[t["dept"] or "ไม่ระบุแผนก"]
        x["need"] += t["wanted"]; x["open"] += t["capacity"]; x["teachers"] += 1
        if t["level"] == "over":
            x["over"].append({"id": t["id"], "name": t["name"], "extra": t["wanted"] - t["capacity"]})
    ds = []
    for name, x in depts.items():
        pct, over = _pct(x["need"], x["open"]), sum(o["extra"] for o in x["over"])
        ds.append({"dept": name, **x, "pct": pct, "short": max(over, x["need"] - x["open"]), "level": "short" if x["over"] or x["need"] > x["open"] else "tight" if pct >= TIGHT else "ok"})
    ds.sort(key=lambda x: (-len(x["over"]), -x["pct"], x["dept"]))
    return {"rooms": kinds, "teachers": ds, "dept_known": any(t["dept"] for t in trows)}


def health(prob: Problem, placements: list, verification: dict, grows: list, tdata: dict) -> dict:
    """The share of class days with nothing to remark on, and what the remarks are. Must-fix matters (clashes, missing periods, teachers over their
    limit) are apart from the comfort ones: one of them makes the timetable "not ready" whatever the share is."""
    from .shortfall import missing_courses
    cfg = prob.config
    total = clean = 0
    hit = {"gap": [], "run": [], "late": [], "heavy": []}
    for g in grows:
        for d, x in enumerate(g["days"]):
            if not x["on"]:
                continue
            total += 1
            ok = True
            for key, bad, text in (("gap", len(x["gaps"]), f"ว่างคั่น {len(x['gaps'])} คาบ"), ("run", x["run"] if x["run"] >= LONG_RUN else 0, f"ติดกัน {x['run']} คาบ"),
                                   ("late", x["late"], f"เลิก {x['end']} น."), ("heavy", len(x["on"]) if len(x["on"]) > DAY_MAX else 0, f"เรียน {len(x['on'])} คาบ")):
                if bad:
                    ok = False
                    hit[key].append((bad, {"view": "group", "id": g["id"], "text": f"{g['name']} วัน{DAY_NAMES[d]} {text}"}))
            clean += ok
    soft = []
    for key, label, rule in (("gap", "มีคาบว่างคั่นกลางวัน", "นับคาบว่างระหว่างคาบแรกกับคาบสุดท้ายของวัน ไม่รวมพักเที่ยง"),
                             ("run", f"เรียนติดกัน {LONG_RUN} คาบขึ้นไป", "ติดกันโดยไม่มีพัก พักเที่ยงนับเป็นการพัก"),
                             ("late", "เลิกหลัง 16:00", "มีคาบที่เริ่มตั้งแต่ 16:00 เป็นต้นไป"),
                             ("heavy", f"เรียนเกิน {DAY_MAX} คาบต่อวัน", "นับคาบเรียนทั้งวันของกลุ่ม")):
        rows = [e for _n, e in sorted(hit[key], key=lambda x: (-x[0], x[1]["text"]))]
        if rows:
            soft.append({"key": key, "label": label, "rule": rule, "days": len(rows), "pct": _pct(len(rows), total), "items": rows[:60]})
    for x in soft:
        if x["key"] == "late" and (floor := forced_late_group_days(prob)):
            x["rule"] += f" · ห้องไม่พอให้ทุกกลุ่มเลิกก่อนนั้น จึงเลี่ยงไม่ได้อย่างน้อย {floor} วัน"
    soft.sort(key=lambda x: -x["days"])
    must = []
    miss = missing_courses(prob, placements)
    if miss:
        must.append({"key": "missing", "label": f"ยังวางไม่ครบ ขาด {sum(m['missing'] for m in miss):,} คาบ", "count": sum(m["missing"] for m in miss), "fix": "shortfall",
                     "items": [{"text": f"{m['subject']} ({m['group']}) ขาด {m['missing']} คาบ", "view": "group", "id": prob.courses[m["course_id"]].group_id} for m in miss[:60]]})
    for c in (verification or {}).get("checks", []):
        if not c["ok"] and not c.get("na") and c["key"] != "coverage":
            must.append({"key": "check", "label": f"ไม่ผ่าน: {c['label']} ({c['count']} จุด)", "count": c["count"], "fix": "report", "items": [{"text": str(x)} for x in c["details"][:30]]})
    over = [t for t in tdata["rows"] if t["level"] == "over"]
    if over:
        must.append({"key": "overload", "label": f"ครู {len(over)} คนถูกกำหนดคาบเกินเวลาที่สอนได้", "count": len(over), "fix": "teachers",
                     "items": [{"text": f"{t['name']} ต้องสอน {t['wanted']} คาบ สอนได้ {t['capacity']}", "view": "teacher", "id": t["id"]} for t in over[:60]]})
    pct = int(100 * clean / total) if total else 0   # rounded down: 100% only when every day is clean
    return {"total": total, "clean": clean, "pct": pct, "must": must, "soft": soft, "level": "bad" if must else "good" if pct >= 80 else "fair"}


def analyse(prob: Problem, placements: list | None, verification: dict | None = None) -> dict:
    """`placements` None = no timetable yet: only what the data alone says (bottlenecks and each teacher's assigned load)."""
    cfg = prob.config
    has = placements is not None
    pls = list(placements or [])
    t = teachers(prob, pls, has)
    out = {"has_run": has, "days": [DAY_NAMES[d] for d in range(cfg.days)], "periods": cfg.periods, "breaks": sorted(cfg.break_set()),
           "times": [cfg.time_of(p) for p in range(cfg.periods)], "teachers": t, "bottleneck": bottleneck(prob, pls, t["rows"]),
           "kind_names": KIND_TH, "limits": {"run": LONG_RUN, "day": DAY_MAX, "heavy": HEAVY, "light": LIGHT, "tight": TIGHT, "near": NEAR}}
    if has:
        g = groups(prob, pls)
        out.update(rooms=rooms(prob, pls), groups=g, health=health(prob, pls, verification or {}, g, t))
    return out
