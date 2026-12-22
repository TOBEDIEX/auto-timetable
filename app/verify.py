"""Independent checker. It does not share code with the solvers, so it is the
evidence that a produced timetable really has no clashes."""
from __future__ import annotations

from collections import Counter, defaultdict

from .model import DAY_SHORT, Placement, Problem, counts_as_practice


def verify(prob: Problem, placements: list[Placement]) -> dict:
    cfg = prob.config
    t_use = defaultdict(list)
    g_use = defaultdict(list)
    r_use = defaultdict(list)
    t_day = defaultdict(int)
    t_week = defaultdict(int)
    g_day = defaultdict(int)
    bad_teach: list = []
    placed_by_course = defaultdict(int)
    bad_room, bad_unavail, bad_block, bad_ref = [], [], [], []

    def lab(d, p):
        return f"{DAY_SHORT[d]}{p + 1}"

    shared_t = prob.joint_followers()

    for pl in placements:
        c = prob.courses.get(pl.course_id)
        if c is None:
            bad_ref.append(f"ไม่รู้จักวิชา {pl.course_id}")
            continue
        g = prob.groups.get(c.group_id)
        t = prob.teachers.get(c.teacher_id)
        r = prob.rooms.get(pl.room_id)
        if r is None or g is None or t is None:
            bad_ref.append(f"วิชา {c.id}: อ้างอิงครู/กลุ่ม/ห้องไม่ครบ")
            continue
        placed_by_course[c.id] += pl.length
        if not (0 <= pl.day < cfg.days) or not cfg.can_start_block(pl.start, pl.length):
            bad_block.append(f"{c.id} ({c.subject}) วาง {lab(pl.day, pl.start)} ยาว {pl.length} คาบ ข้ามพักหรือเกินวัน")
        need = prob.joint_size(c) if c.joint else g.size   # a joint class needs room for all of its groups together
        if c.joint:
            need = sum(prob.groups[x.group_id].size for x in {y.group_id: y for y in prob.courses.values() if y.joint == c.joint}.values() if x.group_id in prob.groups)
        need = c.head or need
        if r.type != c.room_type or r.capacity < need:   # the real head-count, not the one autofix relaxed
            note = " (ระบบผ่อนให้เพราะไม่มีห้องใหญ่พอ)" if g.relax_to and r.capacity >= g.need else ""
            bad_room.append(f"{c.id} ใช้ห้อง {r.name} ({r.type}, จุ {r.capacity}) แต่ต้องการ {c.room_type} สำหรับ {need} คน{note}")
        if c.id not in shared_t:
            t_day[(t.id, pl.day)] += pl.length
            t_week[t.id] += pl.length
        g_day[(g.id, pl.day)] += pl.length
        if c.candidates and t.id not in c.candidates:
            bad_teach.append(f"ครู {t.name} สอนวิชา {c.code or c.id} ซึ่งไม่อยู่ในรายการที่สอนได้")
        for (d, p) in pl.slots():
            if (d, p) in r.unavailable:
                bad_unavail.append(f"ห้อง {r.name} ปิดใช้งาน {DAY_SHORT[d]}{p + 1} แต่ถูกจัด {c.id}")
            if c.id not in shared_t:   # taught together with another group by the same teacher: the teacher is there once
                t_use[(t.id, d, p)].append(c.id)
            g_use[(g.id, d, p)].append(c.id)
            r_use[(r.id, d, p)].append(c.id)
            if (d, p) in t.unavailable:
                bad_unavail.append(f"ครู {t.name} ไม่ว่าง {lab(d, p)} แต่ถูกจัด {c.id}")
            if (d, p) in g.unavailable:
                bad_unavail.append(f"กลุ่ม {g.name} ไม่ว่าง {lab(d, p)} แต่ถูกจัด {c.id}")
            if (d, p) in cfg.blocked:
                bad_unavail.append(f"{lab(d, p)} ถูกปิดไม่ให้จัดเรียน แต่ถูกจัด {c.id}")
            if (d, p) in c.forbid:
                bad_unavail.append(f"วิชา {c.id} ถูกกำหนดไม่ให้จัด {lab(d, p)} แต่ถูกจัด")
        if c.pin and (pl.day, pl.start) != tuple(c.pin) and pl.index == 0:
            bad_unavail.append(f"วิชา {c.id} ถูกล็อกที่ {lab(*c.pin)} แต่ถูกจัด {lab(pl.day, pl.start)}")

    def overlaps(use, names, who):
        out = []
        for (k, d, p), cs in use.items():
            if len(cs) > 1 and who == "ห้อง" and len({prob.courses[x].joint for x in cs}) == 1 and prob.courses[cs[0]].joint:
                continue   # one joint class: several groups sharing a room at the same time is the point of it
            if len(cs) > 1:
                out.append(f"{who} {names.get(k, k)} ซ้อนกัน {lab(d, p)}: {', '.join(cs)}")
        return out

    teacher_names = {k: v.name for k, v in prob.teachers.items()}
    group_names = {k: v.name for k, v in prob.groups.items()}
    room_names = {k: v.name for k, v in prob.rooms.items()}
    teacher_clash = overlaps(t_use, teacher_names, "ครู")
    group_clash = overlaps(g_use, group_names, "กลุ่ม")
    room_clash = overlaps(r_use, room_names, "ห้อง")

    over_day = []
    for (tid, d), n in t_day.items():
        t = prob.teachers[tid]
        if n > t.max_per_day:
            over_day.append(f"ครู {t.name} สอน {n} คาบ วัน{DAY_SHORT[d]} เกินเพดาน {t.max_per_day}")

    for tid, n in t_week.items():
        t = prob.teachers[tid]
        if t.max_per_week is not None and n > t.max_per_week:
            over_day.append(f"ครู {t.name} สอน {n} คาบ/สัปดาห์ เกินเพดาน {t.max_per_week}")

    over_group = []
    if cfg.group_max_per_day:
        for (gid, d), n in g_day.items():
            if n > cfg.group_max_per_day:
                over_group.append(f"กลุ่ม {prob.groups[gid].name} เรียน {n} คาบ วัน{DAY_SHORT[d]} เกิน {cfg.group_max_per_day} คาบ")

    over_practice = []
    if cfg.practice_cap:
        prac = defaultdict(set)
        for pl in placements:
            c = prob.courses.get(pl.course_id)
            if c is not None and counts_as_practice(cfg, c) and pl.day in cfg.practice_cap:
                prac[(c.group_id, pl.day)].add(c.id)
        for (gid, d), ids in sorted(prac.items()):
            if len(ids) > cfg.practice_cap[d]:
                over_practice.append(f"กลุ่ม {prob.groups[gid].name} มีวิชาปฏิบัติ {len(ids)} วิชาในวัน{DAY_SHORT[d]} เกิน {cfg.practice_cap[d]} วิชา")

    missing = []
    for c in prob.courses.values():
        got = placed_by_course.get(c.id, 0)
        if got != c.periods:
            missing.append(f"วิชา {c.id} ({c.subject}) ได้ {got}/{c.periods} คาบ")

    def chk(key, label, details):
        return {"key": key, "label": label, "ok": not details, "count": len(details), "details": details[:50]}

    room_fit = chk("room_fit", "ห้องจุพอและประเภทตรงวิชา", bad_room)
    used = [prob.rooms[pl.room_id] for pl in placements if pl.room_id in prob.rooms]
    unknown_use = sum(1 for r in used if r.capacity >= 10 ** 5)   # a room with no stated capacity cannot be checked
    if used and unknown_use == len(used):
        room_fit.update(na=True, ok=True, count=0, details=[], label="ห้องจุพอ: ตรวจไม่ได้ (ห้องที่ใช้ไม่มีข้อมูลความจุ)")
    elif unknown_use:
        room_fit["partial"] = True
        room_fit["label"] = f"ห้องจุพอ: ตรวจได้ {len(used) - unknown_use} จาก {len(used)} บล็อก (อีก {unknown_use} บล็อกอยู่ห้องที่ไม่ทราบความจุ)"
    bad_min, bad_every, bad_adv, bad_joint = [], [], [], []
    at = defaultdict(set)
    for pl in placements:
        cj = prob.courses[pl.course_id].joint if pl.course_id in prob.courses else ""
        if cj:
            at[(cj, pl.index)].add((pl.day, pl.start))
    for (tag, idx), times in at.items():
        if len(times) > 1:
            bad_joint.append(f"วิชาเรียนรวม {tag.split(':', 1)[-1]} ช่วงที่ {idx + 1} ถูกจัดไว้ {len(times)} เวลา ทั้งที่ต้องเรียนพร้อมกันทุกกลุ่ม")
    days_of = defaultdict(set)
    for pl in placements:
        c = prob.courses.get(pl.course_id)
        if c is not None:
            days_of[c.teacher_id].add(pl.day)
            if c.advisor_only:
                g = prob.groups.get(c.group_id)
                if g is not None and c.teacher_id not in g.advisors:
                    bad_adv.append(f"วิชา {c.subject} ({g.name}) สอนโดย {prob.teachers[c.teacher_id].name} ซึ่งไม่ใช่ครูที่ปรึกษา")
    unavoidable_min = []
    for t in prob.teachers.values():
        if t.min_per_week and t_week.get(t.id, 0) < t.min_per_week:
            # even if this teacher taught EVERY period of every subject they may teach, the minimum would not be reached: the data makes it
            # impossible for any timetable, so it is told but not counted as a violation the timetable could have avoided
            reachable = sum(c.periods for c in prob.courses.values() if c.teacher_id == t.id or t.id in (c.candidates or ()))
            line = f"ครู {t.name} สอน {t_week.get(t.id, 0)} คาบ/สัปดาห์ น้อยกว่าขั้นต่ำ {t.min_per_week}"
            if reachable < t.min_per_week:
                unavoidable_min.append(f"{line} (เลี่ยงไม่ได้: วิชาที่ครูสอนได้รวมกันมีแค่ {reachable} คาบ)")
            else:
                bad_min.append(line)
        if t.every_day and len(days_of.get(t.id, ())) < cfg.days:
            bad_every.append(f"ครู {t.name} สอน {len(days_of.get(t.id, ()))}/{cfg.days} วัน ต้องสอนทุกวัน")
    bad_days, bad_student = [], []
    if prob.source_format == "sections":
        seen_day = defaultdict(set)
        for pl in placements:
            if (pl.course_id, pl.day) in seen_day and not cfg.split_same_day:
                bad_days.append(f"{pl.course_id} มีสองช่วงในวัน{DAY_SHORT[pl.day]}")
            seen_day[(pl.course_id, pl.day)].add(pl.index)
        taken = defaultdict(set)
        for pl in placements:
            taken[pl.course_id].update(pl.slots())
        for st, cids in prob.clashes:
            hit = [f"{lab(d, p)}" for (d, p), n in Counter(x for cid in cids for x in taken.get(cid, ())).items() if n > 1]
            if hit:
                bad_student.append(f"นักศึกษา {st} เรียนซ้อนคาบ {', '.join(hit[:3])}")
    checks = [
        chk("teacher", "ครูไม่สอนซ้อนคาบ", teacher_clash),
        chk("group", "กลุ่มเรียนไม่เรียนซ้อนคาบ", group_clash),
        chk("room", "ห้องไม่ถูกใช้ซ้อนคาบ", room_clash),
        room_fit,
        chk("unavailable", "ไม่จัดในเวลาที่ครู/ห้อง/กลุ่มเรียนไม่ว่าง และตรงตามที่ล็อกไว้", bad_unavail),
        chk("max_day", "ครูสอนไม่เกินเพดานต่อวัน/สัปดาห์", over_day),
        chk("group_day", f"กลุ่มเรียนไม่เกิน {cfg.group_max_per_day} คาบต่อวัน", over_group) if cfg.group_max_per_day else None,
        chk("practice_day", "วิชาปฏิบัติต่อวันของกลุ่มเรียนไม่เกินที่กำหนด", over_practice) if cfg.practice_cap else None,
        chk("eligible", "ครูสอนเฉพาะวิชาที่มีสิทธิ์สอน", bad_teach) if any(c.candidates for c in prob.courses.values()) else None,
        {**chk("min_hours", "ครูสอนไม่น้อยกว่าขั้นต่ำชั่วโมงที่กำหนด" + (f" (ยกเว้น {len(unavoidable_min)} คนที่ข้อมูลทำให้เป็นไปไม่ได้)" if unavoidable_min else ""),
               bad_min), "unavoidable": unavoidable_min[:50]} if any(t.min_per_week for t in prob.teachers.values()) else None,
        chk("every_day", "ครูที่ต้องสอนทุกวันมีคาบสอนครบทุกวัน", bad_every) if any(t.every_day for t in prob.teachers.values()) else None,
        chk("advisor", "วิชาที่ต้องสอนโดยครูที่ปรึกษาเป็นไปตามนั้น", bad_adv) if any(c.advisor_only for c in prob.courses.values()) else None,
        chk("joint", "วิชาเรียนรวมเรียนพร้อมกันทุกกลุ่ม", bad_joint) if any(c.joint for c in prob.courses.values()) else None,
        chk("block", "คาบติดกันไม่ข้ามพัก/ไม่เกินวัน", bad_block),
        chk("days", "ตอนเรียนที่มีหลายช่วงอยู่คนละวัน", bad_days) if prob.source_format == "sections" else None,
        chk("student", "นักศึกษาที่ลงข้ามกลุ่มไม่เรียนซ้อนคาบ", bad_student) if prob.clashes else None,
        chk("coverage", "วางครบทุกคาบของทุกวิชา" + (" (รวมรายการที่ข้ามตอนอ่านไฟล์)" if prob.skipped else ""),
            missing + bad_ref + [f"ข้ามตอนอ่านไฟล์: {x}" for x in prob.skipped]),
    ]
    checks = [c for c in checks if c]  # optional checks are None when they do not apply
    hard = sum(c["count"] for c in checks if c["key"] != "coverage")
    return {
        "ok": all(c["ok"] for c in checks),
        "conflicts": hard,
        "unplaced_courses": len(missing),
        "checks": checks,
    }
