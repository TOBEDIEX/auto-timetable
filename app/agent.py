"""Plan -> Act -> Check orchestration around the solvers.

The "agent" here is a transparent loop, not a language model: each step is a
tool call (preflight analysis, solver run, independent verifier, diagnosis) and
every decision is written to a trace the user can read.
"""
from __future__ import annotations

import time
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Callable, Optional

from .metrics import compute_metrics
from .model import DAY_SHORT, Placement, Problem
from .solvers.common import DEFAULT_WEIGHTS, SolveResult, build_options, soft_cost
from .solvers.cpsat import solve_cpsat
from .solvers.ga import solve_ga
from .solvers.greedy import solve_greedy
from .verify import verify


@dataclass
class RunResult:
    id: str
    method: str
    seed: int
    params: dict
    trace: list = field(default_factory=list)
    placements: list = field(default_factory=list)
    verification: dict = field(default_factory=dict)
    metrics: dict = field(default_factory=dict)
    comparison: list = field(default_factory=list)
    unplaced: list = field(default_factory=list)
    seconds: float = 0.0
    status: str = "pending"
    created: float = field(default_factory=time.time)


def preflight(prob: Problem) -> dict:
    """PLAN: how hard is this instance and where is the bottleneck?"""
    units = prob.units()
    opts = build_options(prob, units)
    total = prob.config.total_slots
    t_load = defaultdict(int)
    for c in prob.courses.values():
        t_load[c.teacher_id] += c.periods
    busiest = sorted(((n / max(1, total - len(prob.teachers[t].unavailable)), t) for t, n in t_load.items()
                      if t in prob.teachers), reverse=True)[:3]
    type_load = defaultdict(int)
    for c in prob.courses.values():
        type_load[c.room_type] += c.periods
    room_pressure = []
    for rt, n in type_load.items():
        k = sum(1 for r in prob.rooms.values() if r.type == rt)
        if k:
            room_pressure.append((n / (k * total), rt))
    room_pressure.sort(reverse=True)
    no_opts = [u.uid for u in units if not opts[u.uid]]
    from .metrics import forced_late_group_days
    return {
        "late_forced": forced_late_group_days(prob),
        "units": len(units), "no_options": no_opts,
        "avg_options": round(sum(len(v) for v in opts.values()) / max(1, len(units)), 1),
        "busiest_teachers": [(prob.teachers[t].name, round(100 * p)) for p, t in busiest],
        "room_pressure": [(rt, round(100 * p)) for p, rt in room_pressure[:3]],
    }


def diagnose(prob: Problem, placements: list[Placement], unplaced_uids: list[int]) -> list[dict]:
    """Explain, in plain words, why each unplaced unit could not be placed."""
    units = {u.uid: u for u in prob.units()}
    opts = build_options(prob, list(units.values()))
    cfg = prob.config
    total = cfg.total_slots
    t_used = defaultdict(int)
    g_used = defaultdict(int)
    r_used = defaultdict(int)
    for pl in placements:
        c = prob.courses[pl.course_id]
        t_used[c.teacher_id] += pl.length
        g_used[c.group_id] += pl.length
        r_used[c.room_type] += pl.length
    out = []
    for uid in unplaced_uids:
        u = units[uid]
        c = prob.courses[u.course_id]
        t = prob.teachers.get(c.teacher_id)
        g = prob.groups.get(c.group_id)
        reasons = []
        if t is None:
            reasons.append("ไม่มีครูที่มีสิทธิ์สอนวิชานี้ในข้อมูล (ห้ามให้ครูนอกรายการสอน)")
        elif not opts[uid]:
            if not prob.compatible_rooms(c):
                reasons.append(f"ไม่มีห้องประเภท '{c.room_type}' ที่จุ {g.size if g else '?'} คนได้")
            else:
                reasons.append("ครูไม่ว่างในช่วงที่รองรับบล็อกคาบนี้")
        else:
            if t and t_used[t.id] >= min(total - len(t.unavailable), t.max_per_day * cfg.days) * 0.9:
                reasons.append(f"ครู {t.name} แทบเต็มแล้ว ({t_used[t.id]} คาบ)")
            if g and g_used[g.id] >= total * 0.9:
                reasons.append(f"กลุ่ม {g.name} คาบแทบเต็มสัปดาห์ ({g_used[g.id]}/{total})")
            n_rooms = sum(1 for r in prob.rooms.values() if r.type == c.room_type)
            if n_rooms and r_used[c.room_type] >= 0.9 * n_rooms * total:
                reasons.append(f"ห้อง '{c.room_type}' แน่น ({r_used[c.room_type]}/{n_rooms * total})")
            if not reasons:
                reasons.append("เวลาที่ครู/กลุ่ม/ห้องว่างตรงกันไม่เหลือ ลองเพิ่มเวลาประมวลผลหรือคลายเงื่อนไข")
        out.append({"course_id": c.id, "index": u.index, "subject": c.subject, "group": g.name if g else c.group_id,
                    "teacher": t.name if t else c.teacher_id, "length": u.length, "reasons": reasons})
    return out


def _evaluate(prob, res: SolveResult, weights) -> dict:
    v = verify(prob, res.placements)
    s = soft_cost(prob, res.placements, weights)
    placed = sum(p.length for p in res.placements)
    demand = sum(c.periods for c in prob.courses.values())
    return {
        "method": res.method, "placed": placed, "demand": demand,
        "conflicts": v["conflicts"], "soft": s["total"], "soft_detail": s,
        "seconds": round(res.seconds, 2), "status": res.status, "notes": res.notes,
    }


def run_agent(prob: Problem, method: str = "cpsat", seed: int = 42, time_limit: float = 30.0,
              deterministic: bool = False, weights: Optional[dict] = None, cancel=None,
              log: Optional[Callable[[str, str], None]] = None, quick: bool = False,
              keep: Optional[list] = None) -> RunResult:
    """keep: earlier placements to disturb as little as possible (set when only a condition changed)."""
    weights = {**DEFAULT_WEIGHTS, **(weights or {})}
    run = RunResult(uuid.uuid4().hex[:8], method, seed,
                    {"time_limit": time_limit, "deterministic": deterministic, "weights": weights})
    t0 = time.time()

    def step(kind: str, text: str):
        run.trace.append({"step": kind, "text": text, "t": round(time.time() - t0, 1)})
        if log:
            log(kind, text)

    # ---- TEACHERS: conditions added after the upload (hours, minimums, unavailable times, advisors) change who can teach what,
    # so the choice among eligible teachers is made again now (it keeps the current teacher unless something forces a change)
    if any(c.candidates and (not c.teacher_id or c.auto_teacher) for c in prob.courses.values()):
        from .assign import assign_teachers
        before = {c.id: c.teacher_id for c in prob.courses.values()}
        st = assign_teachers(prob, seed=int(seed) % 1000, time_limit=min(10.0, max(3.0, time_limit / 4)))
        moved = sum(1 for c in prob.courses.values() if before.get(c.id) != c.teacher_id)
        if moved or st.get("overloaded"):
            run.trace.append({"step": "plan", "text": f"เลือกครูผู้สอนใหม่ตามเงื่อนไขปัจจุบัน: เปลี่ยนครู {moved} วิชา" + (f" (ครู {st['overloaded']} คนยังเกินเพดาน)" if st.get("overloaded") else ""), "t": round(time.time() - t0, 1)})
            if log:
                log("plan", run.trace[-1]["text"])

    if method != "cpsat" and any(c.joint for c in prob.courses.values()):
        run.trace.append({"step": "plan", "text": "มีวิชาเรียนรวมหลายกลุ่ม ซึ่ง greedy/GA ยังไม่รองรับ จึงใช้ CP-SAT แทน", "t": round(time.time() - t0, 1)})
        if log:
            log("plan", run.trace[-1]["text"])
        method = "cpsat"
        run.method = "cpsat"

    # ---- PLAN
    pf = preflight(prob)
    step("plan", f"วิเคราะห์โจทย์: {pf['units']} บล็อกคาบ, ตัวเลือกเฉลี่ย {pf['avg_options']} ช่องต่อบล็อก")
    if pf["busiest_teachers"]:
        txt = ", ".join(f"{n} {p}%" for n, p in pf["busiest_teachers"])
        step("plan", f"คอขวดฝั่งครู (โหลดต่อเวลาว่าง): {txt}")
    if pf["room_pressure"]:
        step("plan", "ความแน่นของห้อง: " + ", ".join(f"{rt} {p}%" for rt, p in pf["room_pressure"]))
    if pf.get("late_forced"):
        step("plan", f"ห้องแน่นจนบางคาบสุดท้ายของวันต้องถูกใช้: เลิกดึก (หลัง 16:00) เลี่ยงไม่ได้อย่างน้อย {pf['late_forced']} วัน-กลุ่ม "
                     "ตารางจะเลิกดึกหลายวันแม้จัดดีที่สุด ต้องเพิ่มห้องหรือลดคาบถึงจะเลิกเร็วขึ้น")
    if pf["no_options"]:
        step("plan", f"พบ {len(pf['no_options'])} บล็อกที่ไม่มีช่องลงได้เลย จะรายงานแยกให้")
    step("plan", {
        "cpsat": "แผน: จัดแบบ greedy เป็นจุดตั้งต้น แล้วให้ CP-SAT หาคำตอบที่ดีกว่าภายใต้ข้อจำกัดบังคับ",
        "ga": "แผน: ใช้ Genetic Algorithm เริ่มจากผล greedy แล้วพัฒนาต่อ",
        "greedy": "แผน: จัดแบบ greedy (วิธีพื้นฐาน)",
        "compare": "แผน: รันทั้ง 3 วิธี (greedy, GA, CP-SAT) แล้วเทียบตัวเลข ใช้ผล CP-SAT เป็นตารางหลัก",
    }.get(method, ""))

    # ---- ACT
    results: dict[str, SolveResult] = {}
    cancelled = lambda: cancel is not None and cancel.is_set()

    def act_greedy():
        step("act", "รัน greedy (เรียงบล็อกที่ตัวเลือกน้อยที่สุดก่อน)")
        r = solve_greedy(prob, seed, cancel)
        results["greedy"] = r
        step("act", f"greedy เสร็จ: วางได้ {sum(p.length for p in r.placements)} คาบ ใน {r.seconds:.1f} วิ")
        return r

    def act_ga():
        tl = min(time_limit, 15) if method == "compare" else time_limit
        step("act", f"รัน Genetic Algorithm {tl:.0f} วินาที (seed {seed})")
        r = solve_ga(prob, seed, tl, weights, cancel=cancel)
        results["ga"] = r
        step("act", f"GA เสร็จ: {r.notes[0] if r.notes else ''}")
        return r

    def act_cpsat(hint):
        step("act", f"รัน CP-SAT สูงสุด {time_limit:.0f} วินาที (seed {seed}{', 1 เธรดเพื่อทำซ้ำได้' if deterministic else ''})")
        r = solve_cpsat(prob, seed, time_limit, weights, deterministic, hint, cancel, quick=quick, keep=keep)
        results["cpsat"] = r
        step("act", f"CP-SAT: สถานะ {r.status}, วาง {sum(p.length for p in r.placements)} คาบ ใน {r.seconds:.1f} วิ")
        return r

    primary: Optional[SolveResult] = None
    if method in ("greedy", "compare", "cpsat"):
        g = act_greedy()
        primary = g
    big = pf["units"] > 4000
    if method == "compare" and big:
        step("plan", f"ข้อมูลใหญ่ ({pf['units']} บล็อก): ข้าม Genetic Algorithm ในโหมดเทียบ เพราะช้าเกินไป ใช้ greedy เทียบกับ CP-SAT")
    elif method in ("ga", "compare") and not cancelled():
        primary = act_ga()
    if method in ("cpsat", "compare") and not cancelled():
        if keep:
            step("plan", "เปลี่ยนแค่เงื่อนไข: เริ่มจากตารางเดิมและพยายามย้ายบล็อกให้น้อยที่สุด")
        primary = act_cpsat(keep if keep else results["greedy"].placements)

    # ---- CHECK
    if primary is None:
        run.status = "cancelled"
        return run
    v = verify(prob, primary.placements)
    step("check", f"ตรวจด้วยตัวตรวจอิสระ: conflict {v['conflicts']} จุด, วางไม่ครบ {v['unplaced_courses']} วิชา")
    if (primary.unplaced or v["unplaced_courses"]) and primary.method == "cpsat" and not primary.placement_optimal and primary.status not in ("OPTIMAL", "BATCHED", "BATCHED_PARTIAL") \
            and not cancelled() and time.time() - t0 < time_limit * 3:
        step("act", "ยังวางไม่ครบ: ลองรอบสองด้วยเวลาเพิ่มอีก 50% โดยใช้ผลรอบแรกเป็นจุดเริ่มต้น")
        tl_bak = time_limit
        r2 = solve_cpsat(prob, seed + 1, tl_bak * 1.5, weights, deterministic, primary.placements, cancel, quick=quick, keep=keep)
        if sum(p.length for p in r2.placements) >= sum(p.length for p in primary.placements):
            primary = r2
            results["cpsat"] = r2
            v = verify(prob, primary.placements)
            step("check", f"รอบสอง: conflict {v['conflicts']}, วางไม่ครบ {v['unplaced_courses']} วิชา")

    run.placements = primary.placements
    run.verification = v
    run.metrics = compute_metrics(prob, primary.placements, weights)
    run.unplaced = diagnose(prob, primary.placements, primary.unplaced) if primary.unplaced else []
    if run.unplaced:
        step("check", f"มี {len(run.unplaced)} บล็อกที่วางไม่ได้ พร้อมเหตุผลในผลลัพธ์")
    else:
        step("check", "วางครบทุกบล็อก ผ่านเงื่อนไขบังคับทั้งหมด" if v["ok"] else "วางครบแต่ยังมีเงื่อนไขไม่ผ่าน ดูรายละเอียดที่แผงตรวจสอบ")
    run.comparison = [_evaluate(prob, results[k], weights) for k in ("greedy", "ga", "cpsat") if k in results]
    run.seconds = round(time.time() - t0, 2)
    run.status = "done" if not cancelled() else "cancelled"
    return run
