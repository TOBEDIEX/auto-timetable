"""When a timetable does not hold every period: why (proved from the data), and what the administrator can decide.

`diagnose` only states what can be proved: a teacher whose forced load is above what their free time can hold, or a group whose
periods are above the hours it may study. Anything the proofs do not cover is reported as "not proved", never guessed.
`options` turns a proved teacher shortage into concrete choices (hand whole subjects to another teacher), listing teachers who may
already teach them (teach.csv) and, when nobody may, the teachers who could be given that right by the administrator.
`compare` sets a draft timetable beside the current one. Nothing here changes the data or the timetable.
"""
from __future__ import annotations

import itertools
import time
from collections import defaultdict

from . import filecheck
from .model import is_computer_dept


def forced_teacher(c) -> str:
    """The one teacher the engine cannot replace for this course ('' when it may still choose among several)."""
    if c.teacher_id and not (c.candidates and c.auto_teacher):
        return c.teacher_id
    if c.candidates and len(set(c.candidates)) == 1:
        return c.candidates[0]
    return ""


def _placed(placements) -> dict:
    got: dict = defaultdict(int)
    for pl in placements:
        got[pl.course_id] += pl.length
    return got


def missing_courses(prob, placements) -> list:
    got = _placed(placements)
    out = []
    for c in prob.courses.values():
        n = got.get(c.id, 0)
        if n < c.periods:
            g = prob.groups.get(c.group_id)
            out.append({"course_id": c.id, "subject": c.subject or c.code or c.id, "code": c.code, "group": g.name if g else c.group_id,
                        "periods": c.periods, "placed": n, "missing": c.periods - n})
    out.sort(key=lambda x: (x["placed"] > 0, -x["missing"], x["group"], x["subject"]))
    return out


def teacher_load(prob, tid: str, plus=()) -> int:
    """Periods the teacher holds now (every course whose teacher is this one), plus the courses about to be handed to them."""
    skip = prob.joint_followers()
    return sum(c.periods for c in prob.courses.values() if c.teacher_id == tid and c not in plus and c.id not in skip) + sum(c.periods for c in plus)


def teacher_capacity(prob, tid: str) -> int:
    t = prob.teachers[tid]
    return filecheck._capacity(prob.config, min(t.max_per_day, prob.config.usable_periods), t.unavailable, t.max_per_week)


def diagnose(prob, placements, budget: float = 8.0) -> dict:
    """{"missing", "demand", "causes": [...], "proved_min", "unproved"}: what is short, and what is proved to be the reason."""
    miss = missing_courses(prob, placements)
    missing = sum(m["missing"] for m in miss)
    demand = sum(c.periods for c in prob.courses.values())
    out = {"missing": missing, "demand": demand, "subjects": miss[:12], "causes": [], "proved_min": 0, "unproved": missing, "note": ""}
    if not missing:
        return out
    cfg = prob.config
    deadline = time.monotonic() + budget
    by_t: dict = defaultdict(list)
    shared_t = prob.joint_followers()   # a class two groups share with one teacher is taught once
    for c in prob.courses.values():
        f = forced_teacher(c)
        if f in prob.teachers and c.periods and c.id not in shared_t:
            by_t[f].append(c)
    causes = []
    for tid, cs in sorted(by_t.items(), key=lambda kv: -sum(c.periods for c in kv[1])):
        load = sum(c.periods for c in cs)
        cap = teacher_capacity(prob, tid)
        best = cap if load > cap else None
        if best is None and load >= 0.5 * cap and time.monotonic() < deadline:
            pk = filecheck._teacher_packing_max(prob, tid, cs, limit=min(1.5, max(0.2, deadline - time.monotonic())))
            if pk is not None and pk < load:
                best = pk
        elif best is not None and time.monotonic() < deadline:   # the sum already shows it; the blocks can only make it lower
            pk = filecheck._teacher_packing_max(prob, tid, cs, limit=min(1.5, max(0.2, deadline - time.monotonic())))
            if pk is not None:
                best = min(best, pk)
        if best is None or best >= load:
            continue
        t = prob.teachers[tid]
        causes.append({"kind": "teacher_capacity", "teacher_id": tid, "teacher": t.name, "load": load, "capacity": best, "excess": load - best,
                       "slots_closed": len(t.unavailable),
                       "text": f"ครู {t.name} ถูกกำหนดให้สอน {load} คาบ แต่มีเวลาสอนได้สูงสุด {best} คาบ"
                               + (f" (หลังหักเวลาที่ไม่ว่าง {len(t.unavailable)} คาบ)" if t.unavailable else "")
                               + f" จึงขาดอย่างน้อย {load - best} คาบ ตารางแบบไหนก็ทำไม่ได้"})
    gload: dict = defaultdict(int)
    for c in prob.courses.values():
        gload[c.group_id] += c.periods
    for gid, n in gload.items():
        g = prob.groups.get(gid)
        cap = filecheck._capacity(cfg, cfg.group_max_per_day or cfg.usable_periods, g.unavailable if g else set())
        if n > cap:
            causes.append({"kind": "group_capacity", "group_id": gid, "group": g.name if g else gid, "load": n, "capacity": cap, "excess": n - cap,
                           "text": f"กลุ่ม {g.name if g else gid} มี {n} คาบ แต่เรียนได้สูงสุด {cap} คาบต่อสัปดาห์ ต้องแก้ที่ข้อมูล (ลดคาบหรือเปิดเวลาเพิ่ม)"})
    t_sum = sum(c["excess"] for c in causes if c["kind"] == "teacher_capacity")
    g_sum = sum(c["excess"] for c in causes if c["kind"] == "group_capacity")
    proved = min(missing, max(t_sum, g_sum))   # periods of different teachers are different periods; group shortages overlap with them, so they are not added
    out.update(causes=causes, proved_min=proved, unproved=max(0, missing - proved))
    return out


# ------------------------------------------------------------------ options
def _bundles(prob, tid: str) -> list:
    """The forced courses of one teacher, grouped by subject (a subject goes to one teacher in every group)."""
    by: dict = defaultdict(list)
    for c in prob.courses.values():
        if forced_teacher(c) == tid and c.periods:
            by[c.code or c.subject or c.id].append(c)
    return [sorted(cs, key=lambda c: c.id) for _k, cs in sorted(by.items())]


def _choose(bundles: list, need: int, want: int = 3) -> list:
    """Sets of whole subjects whose periods cover `need`: fewest subjects first, then fewest periods handed over."""
    sums = [sum(c.periods for c in b) for b in bundles]
    found = []
    n = len(bundles)
    if n <= 14:
        for r in range(1, min(n, 3) + 1):
            for comb in itertools.combinations(range(n), r):
                s = sum(sums[i] for i in comb)
                if s >= need:
                    found.append((r, s, comb))
    else:
        order = sorted(range(n), key=lambda i: -sums[i])
        for i in order:
            if sums[i] >= need:
                found.append((1, sums[i], (i,)))
    found.sort()
    out, seen = [], set()
    for r, s, comb in found:
        if len(out) >= want:
            break
        out.append([bundles[i] for i in comb])
        seen.add(comb)
    return out


def _candidate(prob, t, cs, rights: bool) -> dict:
    before = teacher_load(prob, t.id)
    after = before + sum(c.periods for c in cs if c.teacher_id != t.id)
    cap = teacher_capacity(prob, t.id)
    return {"teacher_id": t.id, "name": t.name, "dept": t.dept or "", "rights": rights, "before": before, "after": after, "capacity": cap,
            "fits": after <= cap, "computer": is_computer_dept(t.dept or "")}


def options(prob, cause: dict, limit_candidates: int = 5) -> list:
    """What the administrator can decide for one proved teacher shortage."""
    if cause.get("kind") != "teacher_capacity":
        return []
    tid, need = cause["teacher_id"], cause["excess"]
    out = []
    for n, cs_list in enumerate(_choose(_bundles(prob, tid), need)):
        cs = [c for b in cs_list for c in b]
        ids = [c.id for c in cs]
        eligible, grantable = [], []
        for t in prob.teachers.values():
            if t.id == tid:
                continue
            has = all((not c.candidates) or t.id in c.candidates for c in cs)
            (eligible if has else grantable).append(_candidate(prob, t, cs, has))
        rank = lambda x: (not x["fits"], x["after"], x["name"])
        eligible.sort(key=rank)
        grantable.sort(key=lambda x: (not x["fits"], not x["computer"], x["after"], x["name"]))
        subjects = sorted({c.subject or c.code for c in cs})
        groups = sorted({prob.groups[c.group_id].name if c.group_id in prob.groups else c.group_id for c in cs})
        periods = sum(c.periods for c in cs)
        out.append({
            "id": f"o{n + 1}", "from_teacher": tid, "from_name": cause["teacher"], "course_ids": ids, "periods": periods,
            "subjects": subjects, "codes": sorted({c.code for c in cs if c.code}), "groups": groups,
            "from_before": cause["load"], "from_after": cause["load"] - periods, "from_capacity": cause["capacity"],
            "text": f"โอนวิชา {', '.join(sorted({c.code or c.subject for c in cs}))} ทั้ง {len(groups)} กลุ่ม ({', '.join(groups)}) รวม {periods} คาบ ให้ครูอีกคน"
                    if len(groups) > 1 else f"โอนวิชา {', '.join(sorted({c.code or c.subject for c in cs}))} ({', '.join(groups)}) รวม {periods} คาบ ให้ครูอีกคน",
            "eligible": [x for x in eligible if x["fits"]][:limit_candidates] or eligible[:limit_candidates],
            "grantable": grantable[:limit_candidates],
            "no_eligible": not any(x["fits"] for x in eligible),
        })
    return out


def recommended(report: dict):
    """The one choice the system puts first, for the biggest proved shortage. A teacher who already has the right to teach it (teach.csv) and the
    time for it comes first; when the data has none, the best teacher who has the time but not the right, marked grant=True so the screen says
    plainly that the right is added. None when nobody has the time."""
    best = None
    for c in report.get("causes", []):
        if c.get("kind") != "teacher_capacity":
            continue
        for o in report["options"].get(c["teacher_id"], []):
            cand, grant = None, False
            if not o["no_eligible"] and o["eligible"] and o["eligible"][0]["fits"]:
                cand = o["eligible"][0]
            else:
                g = [x for x in o["grantable"] if x["fits"]]
                if g:
                    cand, grant = g[0], True
            if cand is None:
                continue
            rec = {"teacher_id": c["teacher_id"], "course_ids": o["course_ids"], "teacher": cand["teacher_id"], "teacher_name": cand["name"], "grant": grant,
                   "text": o["text"], "from_name": o["from_name"], "from_before": o["from_before"], "from_after": o["from_after"],
                   "from_capacity": o["from_capacity"], "before": cand["before"], "after": cand["after"], "capacity": cand["capacity"], "periods": o["periods"],
                   "groups": o["groups"]}
            if not grant:
                return rec
            best = best or rec
    return best


def options_report(prob, placements) -> dict:
    """Everything the panel shows: the diagnosis, the options per proved shortage, and what stays unproved."""
    d = diagnose(prob, placements)
    d["options"] = {c["teacher_id"]: options(prob, c) for c in d["causes"] if c["kind"] == "teacher_capacity"}
    d["recommended"] = recommended(d)
    if d["unproved"]:
        d["note"] = ("รอบนี้ยังจัดได้ไม่ครบ " + (f"อีก {d['unproved']} คาบ " if d["proved_min"] else "") +
                     "ระบบยังพิสูจน์สาเหตุของส่วนนี้ไม่ได้ จึงไม่เดาสาเหตุ ลองจัดใหม่ด้วยเวลานานขึ้นอาจได้เพิ่ม")
    return d


# ------------------------------------------------------------------ draft vs current
def _key(p):
    return (p.course_id, p.index, p.day, p.start, p.room_id)


def compare(cur_prob, cur_run, draft_prob, draft_run, conditions: list) -> dict:
    from . import rubric
    placed_a = sum(p.length for p in cur_run.placements)
    placed_b = sum(p.length for p in draft_run.placements)
    demand = sum(c.periods for c in draft_prob.courses.values())
    old = {_key(p) for p in cur_run.placements}
    new_only = [p for p in draft_run.placements if _key(p) not in old]
    moved_by_group: dict = defaultdict(int)
    for p in new_only:
        c = draft_prob.courses.get(p.course_id)
        if c:
            moved_by_group[c.group_id] += 1
    groups = [{"group_id": gid, "group": draft_prob.groups[gid].name if gid in draft_prob.groups else gid, "blocks_changed": n}
              for gid, n in sorted(moved_by_group.items(), key=lambda kv: -kv[1])]

    def rub(prob, run):
        try:
            return {i["n"]: i for i in rubric.evaluate(prob, list(run.placements), run.verification, run.metrics)}
        except Exception:
            return {}
    ra, rb = rub(cur_prob, cur_run), rub(draft_prob, draft_run)
    items = []
    for n in sorted(set(ra) | set(rb)):
        a, b = ra.get(n), rb.get(n)
        sa, sb = a["status"] if a else "na", b["status"] if b else "na"
        items.append({"n": n, "text": (b or a)["text"], "before": sa, "after": sb, "detail": (b or a)["detail"],
                      "change": "better" if (sa, sb) in (("violate", "ok"), ("na", "ok")) else "worse" if (sa, sb) in (("ok", "violate"), ("ok", "na")) else "same"})
    va, vb = {c["key"]: c for c in cur_run.verification["checks"]}, {c["key"]: c for c in draft_run.verification["checks"]}
    checks = [{"key": k, "label": c["label"], "ok": c["ok"], "count": c["count"], "na": bool(c.get("na") or c.get("partial")),
               "before_ok": va.get(k, {}).get("ok", None)} for k, c in vb.items()]
    granted = [c["text"] for c in conditions if c.get("action") == "course_teacher" and c.get("grant")]
    return {
        "placed_before": placed_a, "placed_after": placed_b, "demand": demand,
        "missing_before": demand - placed_a, "missing_after": demand - placed_b,
        "conflicts_before": cur_run.verification["conflicts"], "conflicts_after": draft_run.verification["conflicts"],
        "blocks_changed": len(new_only), "blocks_total": len(draft_run.placements), "groups": groups, "groups_total": len(groups),
        "checks": checks, "rubric": items, "rubric_counts": {k: sum(1 for i in items if i["after"] == k) for k in ("ok", "violate", "na")},
        "conditions_kept": [c["text"] for c in conditions if c.get("action") != "course_teacher"],
        "outside_teach_csv": granted,
        "still_missing": missing_courses(draft_prob, draft_run.placements)[:12],
        "better": placed_b > placed_a, "seconds": draft_run.seconds,
    }
