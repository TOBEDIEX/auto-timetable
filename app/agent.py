"""Plan -> Act -> Check orchestration around the solvers.

The "agent" here is a transparent loop, not a language model: each step is a
tool call (preflight analysis, solver run, independent verifier, diagnosis) and
every decision is written to a trace the user can read.
"""
from __future__ import annotations

import threading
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


def _evaluate(prob, res: SolveResult, weights, used: Optional[SolveResult] = None) -> dict:
    v = verify(prob, res.placements)
    s = soft_cost(prob, res.placements, weights)
    placed = sum(p.length for p in res.placements)
    demand = sum(c.periods for c in prob.courses.values())
    return {
        "method": res.method, "placed": placed, "demand": demand,
        "conflicts": v["conflicts"], "soft": s["total"], "soft_detail": s,
        "seconds": round(res.seconds, 2), "status": res.status, "notes": res.notes,
        "used": res is used, "fallback": res.status == "FALLBACK_HINT",   # fallback: the optimiser found nothing in time, these are Greedy's numbers
    }


def _has_wishes(prob: Problem) -> bool:
    """Wishes (teacher_avoid, soft_end, even hours, one teacher per subject): only CP-SAT and the teacher assignment understand them."""
    return (prob.config.soft_end is not None or any(t.avoid or t.even for t in prob.teachers.values())
            or any(c.same_teacher for c in prob.courses.values()))


def _has_wishes(prob: Problem) -> bool:
    """Wishes (a latest end time, teachers' free time, even hours, one teacher per subject) are not part of the plain cost, and the
    baseline ignores them, so it cannot be compared fairly when any is set."""
    return (prob.config.soft_end is not None or any(t.avoid or t.even for t in prob.teachers.values())
            or any(c.same_teacher for c in prob.courses.values()))


def _not_worse_than_baseline(prob: Problem, primary: Optional[SolveResult], base: Optional[SolveResult], weights: dict, step) -> Optional[SolveResult]:
    """The optimiser starts from the baseline (Greedy) but, when time is short or the data is awkward, can still end with a worse
    soft cost. The user must never get a worse timetable than the one the system already had in hand: keep whichever places more
    periods and, at equal placement, costs less. The baseline is only used if the independent checker finds no clash in it."""
    if primary is None or base is None or primary.method != "cpsat" or _has_wishes(prob):
        return primary
    placed = lambda r: sum(p.length for p in r.placements)
    if placed(base) < placed(primary):
        return primary
    if verify(prob, base.placements)["conflicts"]:
        return primary
    cost_p, cost_b = soft_cost(prob, primary.placements, weights)["total"], soft_cost(prob, base.placements, weights)["total"]
    if placed(base) > placed(primary) or cost_b < cost_p:
        step("act", f"ตารางตั้งต้นให้ผลดีกว่าผลที่ปรับ (โทษ {cost_b:g} เทียบกับ {cost_p:g}) จึงใช้ตารางตั้งต้น ไม่ให้ผู้ใช้ได้ผลที่แย่กว่าเดิม")
        return base
    return primary


def _same_day_pieces(placements) -> bool:
    seen = set()
    for pl in placements:
        k = (pl.course_id, pl.day)
        if k in seen:
            return True
        seen.add(k)
    return False


def _short_courses(prob: Problem, placements) -> set:
    got: dict = {}
    for pl in placements:
        got[pl.course_id] = got.get(pl.course_id, 0) + pl.length
    return {c.id for c in prob.courses.values() if got.get(c.id, 0) < c.periods}


def _demotable(prob: Problem, only: Optional[set] = None) -> list:
    """Courses whose session length was chosen by the system (not by the file) and may still be cut shorter: ids."""
    out = []
    for c in prob.courses.values():
        if only is not None and c.id not in only:
            continue
        if getattr(c, "block_free", False) and c.block >= 3 and 2 < c.periods <= c.block:   # only a subject still in ONE piece is cut (3+2); one already in several is left as it is
            out.append(c.id)
    return out


def run_agent(prob: Problem, method: str = "cpsat", seed: int = 42, time_limit: float = 30.0,
              deterministic: bool = False, weights: Optional[dict] = None, cancel=None,
              log: Optional[Callable[[str, str], None]] = None, quick: bool = False,
              keep: Optional[list] = None, live: Optional[Callable[[str, dict], None]] = None) -> RunResult:
    """keep: earlier placements to disturb as little as possible (set when only a condition changed).
    live(stage, board): the timetable the solver really holds right now, {(course_id, index): (day, start, length)}, sent after the
    quick first timetable and again whenever the solver finds a better one (for the page to draw while it works)."""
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
        st = assign_teachers(prob, seed=int(seed) % 1000, time_limit=min(10.0, max(3.0, time_limit / 4)), deterministic=deterministic)
        moved = sum(1 for c in prob.courses.values() if before.get(c.id) != c.teacher_id)
        if moved or st.get("overloaded"):
            run.trace.append({"step": "plan", "text": f"เงื่อนไขที่เพิ่มเข้ามาทำให้ต้องเลือกครูสอนใหม่: เปลี่ยนครูผู้สอน {moved} วิชา" + (f" (ครู {st['overloaded']} คนยังสอนเกินที่กำหนด)" if st.get("overloaded") else ""), "t": round(time.time() - t0, 1)})
            if log:
                log("plan", run.trace[-1]["text"])

    why = ("มีวิชาที่หลายกลุ่มเรียนรวมกัน" if any(c.joint for c in prob.courses.values()) else
           "มีเงื่อนไขจำกัดวิชาปฏิบัติต่อวัน" if prob.config.practice_cap else
           "มีเงื่อนไขแบบ “ถ้าเป็นไปได้” (ความต้องการ) ที่วิธีอื่นไม่รู้จัก" if _has_wishes(prob) else "")
    if method != "cpsat" and why:
        run.trace.append({"step": "plan", "text": why + " วิธีที่เลือกไว้จัดแบบนี้ไม่ได้ ระบบจึงเปลี่ยนไปใช้วิธีที่แม่นกว่าให้เอง", "t": round(time.time() - t0, 1)})
        if log:
            log("plan", run.trace[-1]["text"])
        method = "cpsat"
        run.method = "cpsat"

    # ---- PLAN
    pf = preflight(prob)
    step("plan", f"อ่านข้อมูลครบแล้ว: ต้องหาที่ลงให้ {pf['units']} ช่วงเรียน (จาก {len(prob.courses)} รายการลงทะเบียน {len({c.code or c.subject for c in prob.courses.values()})} รายวิชา {len(prob.groups)} กลุ่มเรียน ครู {len(prob.teachers)} คน ห้อง {len(prob.rooms)} ห้อง) "
                 f"แต่ละช่วงมีที่ลงได้เฉลี่ย {pf['avg_options']} แบบ")
    if pf["busiest_teachers"]:
        txt = ", ".join(f"{n} (ใช้เวลาว่างไป {p}%)" for n, p in pf["busiest_teachers"])
        step("plan", f"คนที่ตารางแน่นที่สุดคือ {txt} คนกลุ่มนี้จัดยากที่สุด ระบบจะดูแลก่อน")
    if pf["room_pressure"]:
        step("plan", "เทียบจำนวนคาบกับห้องที่มี: " + ", ".join(f"{rt} จะถูกใช้ราว {p}% ของเวลาทั้งสัปดาห์" for rt, p in pf["room_pressure"]) + (" (แน่นมาก จัดยาก)" if any(p >= 85 for _, p in pf["room_pressure"]) else ""))
    if pf.get("late_forced"):
        step("plan", f"ห้องไม่พอทำให้อย่างน้อย {pf['late_forced']} วันของกลุ่มเรียนต้องเรียนหลัง 16:00 เลี่ยงไม่ได้ "
                     "ถ้าอยากให้เลิกเร็วขึ้นต้องเพิ่มห้องหรือลดจำนวนคาบ")
    if pf["no_options"]:
        step("plan", f"มี {len(pf['no_options'])} ช่วงเรียนที่หาเวลาลงไม่ได้เลย (เช่น ครูหรือกลุ่มเรียนไม่ว่างตลอดสัปดาห์) ระบบจะบอกสาเหตุให้ทีหลัง")
    step("plan", {
        "cpsat": "วิธีทำ: จัดแบบเร็ว ๆ ให้มีตารางตั้งต้นก่อน แล้วค่อย ๆ ปรับให้ดีขึ้นโดยไม่ให้ครู ห้อง หรือกลุ่มเรียนชนกันเลย",
        "ga": "วิธีทำ: ลองจัดหลายแบบ แล้วคัดแบบที่ดีที่สุดมาปรับต่อไปเรื่อย ๆ",
        "greedy": "วิธีทำ: จัดแบบเร็ว ไล่วางช่วงเรียนที่จัดยากที่สุดก่อน",
        "compare": "วิธีทำ: ลองจัดทั้ง 3 วิธี แล้วเทียบผลให้ดู ใช้ผลของวิธีที่แม่นที่สุดเป็นตารางหลัก",
    }.get(method, ""))

    # the limit the user set is for the whole run: what choosing teachers and reading the data took is taken from it
    time_limit = max(3.0, float(time_limit) - (time.time() - t0))

    if prob.source_format == "sections":   # its rules (different days, students across groups) have their own model
        from .solvers.sections import first_fit, solve_sections
        base = first_fit(prob)
        short = sum(c.periods for c in prob.courses.values()) - sum(p.length for p in base.placements)
        step("check", f"ลองวิธีพื้นฐานก่อน (วางตามลำดับในไฟล์ ลงช่องแรกที่ว่าง): " + (f"วางไม่ลง {short} คาบ" if short else "วางครบ แต่ยังไม่ได้ลดคาบว่างหรือกระจายภาระ") + " ใช้เป็นตัวเทียบ")
        step("act", f"ข้อมูลแบบตอนเรียน: หาวัน คาบ และห้องให้ทุกช่วง โดยไม่ให้ใครชนกัน ให้เวลาไม่เกิน {time_limit:.0f} วินาที")

        def show_blocks(stage, blocks):
            if live is not None:
                try:
                    live(stage, {(cid, idx): (d, s, ln) for cid, idx, d, s, ln in blocks if d is not None})
                except Exception:
                    pass

        r = solve_sections(prob, seed, time_limit, deterministic, keep, show_blocks, cancel)
        v = verify(prob, r.placements)
        step("check", f"ตรวจแล้ว: วางได้ {sum(p.length for p in r.placements)} คาบ คาบชนกัน {v['conflicts']} จุด, วิชาที่ยังวางไม่ครบ {v['unplaced_courses']} วิชา")
        run.placements, run.verification = r.placements, v
        run.metrics = compute_metrics(prob, r.placements, weights)
        run.unplaced = diagnose(prob, r.placements, r.unplaced) if r.unplaced else []
        run.comparison = [_evaluate(prob, base, weights, r), _evaluate(prob, r, weights, r)]
        run.seconds = round(time.time() - t0, 2)
        run.status = "cancelled" if cancel is not None and cancel.is_set() else "done"
        return run

    # ---- live narration: the solver reports what it is doing, a heartbeat keeps the page talking while nothing new happens
    phase = {"now": "place", "last": time.time()}
    board: dict = {}            # the live board: one entry per block the solver has placed now
    board_lock = threading.Lock()

    def show(stage: str, blocks):
        """Blocks of the solver's current answer onto the live board (a block it does not place now leaves the board)."""
        if live is None:
            return
        with board_lock:
            for cid, idx, d, s, ln in blocks:
                if d is None:
                    board.pop((cid, idx), None)
                else:
                    board[(cid, idx)] = (d, s, ln)
            snap = dict(board)
        try:
            live(stage, snap)
        except Exception:
            pass

    def narrate(kind: str, kw: dict):
        if kind == "snapshot":   # not a line of the log: the page draws it
            show("polish" if kw["stage"] == "B" else "place", kw["blocks"])
            return
        phase["last"] = time.time()
        if kind == "phaseA":
            phase["now"] = "place"
            step("act", f"กำลังหาที่ลงให้ครบทั้ง {kw['units']} ช่วงเรียน โดยไม่ให้ใครชนกัน (เป็นขั้นที่ใช้เวลามากที่สุด)")
        elif kind == "dense":
            phase["now"] = "place"
            step("act", ("ห้องถูกใช้เกือบเต็มทุกคาบ จึงใช้ตัวจัดที่ตัดสินใจเองว่าแต่ละวันเรียนกี่คาบและเลือกครูไปพร้อมกับเวลา"
                         if kw.get("why") == "tight" else
                         "ยังวางไม่ครบ แต่ยังมีเวลา จึงค้นต่อจากตารางที่ได้ โดยให้ย้ายคาบที่วางแล้วได้ทุกคาบ เพื่อหาวิธีแบ่งคาบที่วางได้มากขึ้น"
                         if kw.get("why") == "improve" else
                         "ตัวจัดแบบแรกยังวางไม่ครบ จึงลองตัวจัดที่ตัดสินใจเองว่าแต่ละวันเรียนกี่คาบและเลือกครูไปพร้อมกับเวลา"))
        elif kind == "join":
            phase["now"] = "place"
            step("act", f"มี {kw['n']} วิชาที่ยาวกว่าช่วงเช้า: ลองจัดให้เรียนวันเดียวกัน ท้ายเช้าต่อด้วยคาบแรกหลังพักเที่ยง ไม่แยกไปคนละวัน")
        elif kind == "join_done":
            step("act", (f"จัดให้ทั้ง {kw['n']} วิชาเรียนวันเดียวกันคร่อมพักเที่ยงได้ครบ ใช้เวลา {kw['seconds']} วินาที" if kw["ok"] else
                         f"จัดแบบคร่อมพักเที่ยงให้ครบทุกวิชาไม่ได้ (วางไม่ครบหรือไม่ทันเวลา) จึงกลับไปวิธีเดิมที่แบ่งไปคนละวันได้"))
        elif kind == "placed":
            phase["placed"], phase["total"] = kw["placed"], kw["total"]
            step("act", f"ตอนนี้วางได้แล้ว {kw['placed']} จาก {kw['total']} คาบ")
        elif kind == "phaseA_done":
            full = kw["placed"] >= kw["total"]
            step("act", ("วางได้ครบทุกคาบแล้ว" if full else f"วางได้ {kw['placed']} จาก {kw['total']} คาบ") + f" ใช้เวลา {kw['seconds']} วินาที")
        elif kind == "phaseB":
            phase["now"] = "polish"
            step("act", f"ต่อไปจัดให้ตารางเรียบร้อยขึ้น: ลดคาบว่างคั่นกลางวันของนักเรียนและครู ไม่ให้เลิกดึก และกระจายคาบให้พอดีในแต่ละวัน (ให้เวลาอีกไม่เกิน {kw['seconds']} วินาที)")
        elif kind == "polish":
            phase["rounds"] = kw["rounds"]
            step("act", f"ปรับแล้วดีขึ้นอีก (ครั้งที่ {kw['rounds']}) ยังหาทางที่ดีกว่านี้ต่อ")
        elif kind == "rooms":
            phase["now"], phase["rooms"] = "rooms", kw["n"]
            step("act", f"กำลังจัดห้องให้ทั้ง {kw['n']} ช่วงเรียน ให้ห้องจุพอและตรงชนิด")

    phase.update({"placed": None, "total": None, "rounds": 0, "rooms": None})
    hb_stop = threading.Event()

    def heartbeat():
        n = 0
        while not hb_stop.wait(2.0):
            if time.time() - t0 > time_limit * 5 + 60:
                break   # safety: a run that died must not leave a talking thread behind
            if time.time() - phase["last"] >= 3.0 and not (cancel is not None and cancel.is_set()):
                # only what is really known: the time, and the latest count the solver reported (no made-up "now checking ..." lines)
                sec = round(time.time() - t0)
                if phase["now"] == "place" and phase["placed"] is not None:
                    step("act", f"ยังทำงานอยู่ ผ่านไป {sec} วินาที · ล่าสุดวางได้ {phase['placed']} จาก {phase['total']} คาบ")
                elif phase["now"] == "polish":
                    step("act", f"ยังทำงานอยู่ ผ่านไป {sec} วินาที · ปรับตารางให้ดีขึ้นแล้ว {phase['rounds']} ครั้ง")
                elif phase["now"] == "rooms":
                    step("act", f"ยังทำงานอยู่ ผ่านไป {sec} วินาที · กำลังจัดห้องให้ {phase['rooms']} ช่วงเรียน")
                else:
                    step("act", f"ยังทำงานอยู่ ผ่านไป {sec} วินาที")
                phase["last"] = time.time()

    from .solvers import cpsat as _cp
    _cp.set_notify(narrate)
    threading.Thread(target=heartbeat, daemon=True).start()

    # ---- ACT
    results: dict[str, SolveResult] = {}
    cancelled = lambda: cancel is not None and cancel.is_set()

    def act_greedy():
        step("act", "ขั้นแรก: ไล่วางช่วงเรียนที่จัดยากที่สุดก่อน (ช่วงที่มีที่ลงน้อยที่สุด) ให้ได้ตารางตั้งต้นอย่างเร็ว")
        r = solve_greedy(prob, seed, cancel)
        results["greedy"] = r
        show("first", [(p.course_id, p.index, p.day, p.start, p.length) for p in r.placements])
        step("act", f"ได้ตารางตั้งต้นแล้ว: วางได้ {sum(p.length for p in r.placements)} คาบ ใช้เวลา {r.seconds:.1f} วินาที")
        return r

    def act_ga():
        tl = min(time_limit, 15) if method == "compare" else time_limit
        step("act", f"ลองจัดหลายแบบแล้วคัดแบบที่ดีที่สุด ให้เวลา {tl:.0f} วินาที")
        r = solve_ga(prob, seed, tl, weights, cancel=cancel)
        results["ga"] = r
        step("act", f"ลองจัดหลายแบบเสร็จแล้ว: {r.notes[0] if r.notes else ''}")
        return r

    def act_cpsat(hint):
        step("act", f"ขั้นต่อไป: ปรับตารางให้ดีขึ้นและไม่ให้ใครชนกัน ให้เวลาไม่เกิน {first_limit:.0f} วินาที")
        r = solve_cpsat(prob, seed, first_limit, weights, deterministic, hint, cancel, quick=quick, keep=keep)
        results["cpsat"] = r
        good = {"OPTIMAL": "ได้ผลดีที่สุดเท่าที่เป็นไปได้", "FEASIBLE": "ได้ผลที่ใช้ได้ (ถ้าให้เวลามากกว่านี้อาจดีขึ้นอีก)"}.get(r.status, "")
        step("act", f"ปรับตารางเสร็จแล้ว: วางได้ {sum(p.length for p in r.placements)} คาบ ใช้เวลา {r.seconds:.1f} วินาที" + (f" · {good}" if good else ""))
        return r

    primary: Optional[SolveResult] = None
    first_limit = time_limit
    if method in ("cpsat", "compare") and not keep and any(p_ > 100 for _n, p_ in (pf.get("busiest_teachers") or [])) and _demotable(prob):
        # someone is asked to teach more hours than the week has: not everything can be placed, so the first solve would run to its
        # limit looking for the impossible. Keep a part of the time to place what a shorter session can still fit.
        # (not when the dense model runs: it places as many periods as can be placed by itself, cutting sessions as it likes,
        # so nothing has to be kept back for a second try)
        from .solvers import dense as _dn0
        if not (_dn0.free_courses(prob) and len(prob.units()) <= 400):
            first_limit = max(5.0, time_limit * 0.65)
    if method in ("greedy", "compare", "cpsat"):
        g = act_greedy()
        primary = g
    big = pf["units"] > 4000
    if method == "compare" and big:
        step("plan", f"ข้อมูลใหญ่ ({pf['units']} ช่วงเรียน): ข้ามวิธีลองจัดหลายแบบในโหมดเทียบ เพราะช้าเกินไป ใช้วิธีจัดเร็วเทียบกับวิธีแม่นแทน")
    elif method in ("ga", "compare") and not cancelled():
        primary = act_ga()
    if method in ("cpsat", "compare") and not cancelled():
        if keep:
            step("plan", "เปลี่ยนแค่เงื่อนไขเล็กน้อย: เริ่มจากตารางเดิม แล้วย้ายเฉพาะช่วงเรียนที่จำเป็น เพื่อให้ตารางเปลี่ยนน้อยที่สุด")
        primary = act_cpsat(keep if keep else results["greedy"].placements)
        if not keep and not cancelled():   # a first timetable is never worse than the plain baseline it started from
            primary = _not_worse_than_baseline(prob, primary, results.get("greedy"), weights, step)

    # ---- CHECK
    hb_stop.set()
    _cp.set_notify(None)
    if primary is not None:   # the answer it ends with (rooms too): the board shows exactly what will be saved
        with board_lock:
            board.clear()
        show("final", [(p.course_id, p.index, p.day, p.start, p.length) for p in primary.placements])
    if primary is None:
        run.status = "cancelled"
        return run
    v = verify(prob, primary.placements)
    step("check", "ตรวจทุกคาบอีกรอบด้วยตัวตรวจที่แยกต่างหากจากตัวจัด: " + ("ไม่พบครู ห้อง หรือกลุ่มเรียนชนกัน" if not v["conflicts"] else f"พบคาบชนกัน {v['conflicts']} จุด")
         + (f" · วิชาที่ยังวางไม่ครบ {v['unplaced_courses']} วิชา" if v["unplaced_courses"] else ""))
    _cut_now = [] if keep else _demotable(prob, _short_courses(prob, primary.placements))
    # "proved the best for these session lengths" is not "nothing more fits": shorter sessions may still place what is left
    if (primary.unplaced or v["unplaced_courses"]) and primary.method == "cpsat" \
            and (_cut_now or (not primary.placement_optimal and primary.status not in ("OPTIMAL", "BATCHED", "BATCHED_PARTIAL"))) \
            and not cancelled() and time_limit - (time.time() - t0) >= max(5.0, 0.15 * time_limit):
        # the time limit is the whole budget: a second try only gets what is left of it (it used to add half as much again, so a
        # 90 second limit could take four minutes)
        left = time_limit - (time.time() - t0)
        short = _short_courses(prob, primary.placements)
        cut = [] if keep else _demotable(prob, short)
        if cut:
            # "ห้ามซอยถ้าเป็นไปได้": a session is kept whole as long as it can be placed whole. These could not be, so only they are
            # cut into shorter sessions (a 5-period subject 3+2) and the rest of the timetable is left as it was.
            was = {cid: prob.courses[cid].block for cid in cut}
            for cid in cut:
                prob.courses[cid].block = prob.courses[cid].block - 1
            step("act", f"ยังวางไม่ครบ: วิชา {len(cut)} วิชาลงทั้งช่วงไม่ได้ จึงแบ่งเป็นช่วงสั้นลงเฉพาะวิชาเหล่านี้ (ที่เหลือยังเรียนช่วงเดียวต่อเนื่อง) แล้วลองใหม่ ใช้เวลาไม่เกิน {left:.0f} วินาที")
            g2 = solve_greedy(prob, seed, cancel)
            r2 = solve_cpsat(prob, seed + 1, left, weights, deterministic, g2.placements, cancel, quick=quick, keep=keep)
            if sum(p.length for p in r2.placements) > sum(p.length for p in primary.placements) and (prob.config.split_same_day or not _same_day_pieces(r2.placements)):
                primary = r2
                results["cpsat"] = r2
                v = verify(prob, primary.placements)
                step("check", f"ผลหลังแบ่งช่วง: วางได้ {sum(p.length for p in r2.placements)} คาบ คาบชนกัน {v['conflicts']} จุด, วิชาที่ยังวางไม่ครบ {v['unplaced_courses']} วิชา")
            else:
                for cid, b0 in was.items():
                    prob.courses[cid].block = b0
                step("check", "แบ่งช่วงแล้วก็ไม่ได้ผลดีกว่าเดิม จึงใช้ผลเดิม")
        else:
            step("act", f"ยังวางไม่ครบและยังมีเวลาเหลือ {left:.0f} วินาที จึงลองอีกรอบโดยเริ่มจากผลรอบแรก")
            r2 = solve_cpsat(prob, seed + 1, left, weights, deterministic, primary.placements, cancel, quick=quick, keep=keep)
            if sum(p.length for p in r2.placements) >= sum(p.length for p in primary.placements):
                primary = r2
                results["cpsat"] = r2
                v = verify(prob, primary.placements)
                step("check", f"ผลรอบสอง: คาบชนกัน {v['conflicts']} จุด, วิชาที่ยังวางไม่ครบ {v['unplaced_courses']} วิชา")

    run.placements = primary.placements
    run.verification = v
    run.metrics = compute_metrics(prob, primary.placements, weights)
    run.unplaced = diagnose(prob, primary.placements, primary.unplaced) if primary.unplaced else []
    if run.unplaced:
        step("check", f"มี {len(run.unplaced)} ช่วงเรียนที่ยังหาที่ลงไม่ได้ สาเหตุของแต่ละช่วงอยู่ในหน้าผลลัพธ์")
    else:
        step("check", "วางครบทุกช่วงเรียนและผ่านเงื่อนไขบังคับทั้งหมด เสร็จเรียบร้อย" if v["ok"] else "วางครบทุกช่วงเรียนแล้ว แต่ยังมีเงื่อนไขบางข้อไม่ผ่าน ดูรายละเอียดในหน้าสรุปผล")
    run.comparison = [_evaluate(prob, results[k], weights, primary) for k in ("greedy", "ga", "cpsat") if k in results]
    run.seconds = round(time.time() - t0, 2)
    run.status = "done" if not cancelled() else "cancelled"
    return run
