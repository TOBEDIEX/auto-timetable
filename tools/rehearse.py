"""Lucky-Challenge rehearsal: apply special conditions one at a time to a finished timetable, re-solve, and measure.

    python tools/rehearse.py [small|medium|large] [seconds-per-run]  > report.md

Each case starts from the SAME base timetable. A case passes the hard rules when the independent verifier reports 0 conflicts.
Whether every period could still be placed depends on the data (e.g. closing the only lab for a week), so that is reported
separately instead of being counted as a failure.
"""
import os
import statistics
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import conditions, filecheck, rules_th, sample
from app.agent import run_agent
from app.loader import auto_load
from app.model import Problem

size = sys.argv[1] if len(sys.argv) > 1 else "medium"
secs = float(sys.argv[2]) if len(sys.argv) > 2 else 20.0
key = lambda p: (p.course_id, p.index, p.day, p.start, p.room_id)

prob0 = auto_load(sample.sample_files(size))[0]
T = sorted(prob0.teachers.values(), key=lambda t: -sum(c.periods for c in prob0.courses.values() if c.teacher_id == t.id))
G = list(prob0.groups.values())
R = list(prob0.rooms.values())
subjects = sorted({c.subject for c in prob0.courses.values()})
rn = lambda r: r.name if r.name.startswith("ห้อง") else f"ห้อง {r.name}"
labs = [r for r in R if not r.name.startswith("ห้อง")] or R
c_pin = next(c for c in prob0.courses.values() if len([x for x in prob0.courses.values() if x.subject == c.subject and x.group_id == c.group_id]) == 1)
pin_group = prob0.groups[c_pin.group_id]

def _pin_slot():
    """A day/period where this course can really be locked (its teacher and group are free)."""
    for d in ("อังคาร", "พุธ", "พฤหัสบดี", "ศุกร์", "จันทร์"):
        for p in (2, 3, 7, 8, 1):
            if conditions.validate(prob0, {"action": "subject_pin", "course_ids": [c_pin.id], "day": d, "period": p})[0]:
                return d, p
    return "อังคาร", 2


PIN_DAY, PIN_PERIOD = _pin_slot()
CASES = [
    # --- 1) day / time
    ("วัน/เวลา", "ปิดวันศุกร์ทุกกลุ่ม"),
    ("วัน/เวลา", "ปิดวันพุธช่วงบ่ายทุกกลุ่ม"),
    ("วัน/เวลา", "ห้ามจัดเรียนหลัง 17:00 ทุกกลุ่ม"),
    ("วัน/เวลา", "ห้ามจัดเรียนหลัง 16:00 ทุกกลุ่ม"),
    ("วัน/เวลา", "ปิดวันจันทร์ช่วงเช้าทุกกลุ่ม"),
    ("วัน/เวลา", f"กลุ่ม {G[0].name} ไม่ว่างบ่ายวันพฤหัส"),
    ("วัน/เวลา", f"กลุ่ม {G[1].name} ไม่ว่างวันอังคาร"),
    ("วัน/เวลา", f"กลุ่ม {G[2].name} ไม่ว่างจันทร์ถึงพุธช่วงเช้า"),
    # --- 2) rooms
    ("ห้อง", f"{rn(labs[0])} ปิดวันพุธ"),
    ("ห้อง", f"{rn(labs[-1])} ปิดทั้งสัปดาห์"),
    ("ห้อง", f"{rn(R[0])} ใช้ไม่ได้วันจันทร์ช่วงเช้า"),
    ("ห้อง", f"{rn(R[1])} ปิดวันศุกร์"),
    ("ห้อง", f"{rn(R[2])} ปิดวันอังคารช่วงบ่าย"),
    ("ห้อง", f"{rn(R[0])} ปิดทั้งสัปดาห์"),
    # --- 3) subjects and teaching management
    ("วิชา", f"วิชา{subjects[0]} เหลือ 1 คาบ"),
    ("วิชา", f"ยกเลิกวิชา{subjects[1]}"),
    ("วิชา", f"วิชา{subjects[2]} ไม่จัดวันจันทร์"),
    ("วิชา", f"วิชา{subjects[3]} ไม่จัดช่วงบ่ายทุกวัน"),
    ("วิชา", f"วิชา{subjects[4 % len(subjects)]} เหลือ 2 คาบ"),
    ("วิชา", f"ล็อกวิชา{c_pin.subject}ของ {pin_group.name} ให้เรียน{PIN_DAY}คาบ {PIN_PERIOD}"),
    ("วิชา", f"วิชา{subjects[5 % len(subjects)]} ไม่จัดวันศุกร์ช่วงเช้า"),
    ("วิชา", f"ยกเลิกวิชา{subjects[6 % len(subjects)]}"),
    # --- 4) teachers
    ("ครู", f"{T[0].name}ลา ให้{T[1].name}สอนแทน"),
    ("ครู", f"{T[2].name}ไม่ว่างวันศุกร์"),
    ("ครู", f"{T[3].name}สอนไม่เกิน 2 คาบต่อวัน"),
    ("ครู", f"{T[4].name}สอนไม่เกิน 8 คาบต่อสัปดาห์"),
    ("ครู", f"{T[5].name}ไม่ว่างตอน 9 โมง ทุกวัน"),
    ("ครู", f"เปลี่ยน{T[6].name}เป็น{T[7].name}"),
    ("ครู", f"{T[8 % len(T)].name}ไม่ว่างบ่ายทุกวัน"),
    ("ครู", f"{T[0].name}ไม่ว่างวันจันทร์ถึงพุธ"),
]

t0 = time.time()
base = run_agent(prob0, "cpsat", 42, secs)
print(f"# ซ้อม Lucky Challenge: ชุด {size} ({len(prob0.units())} บล็อก, {len(prob0.groups)} กลุ่ม, {len(prob0.teachers)} ครู, {len(prob0.rooms)} ห้อง)\n")
print(f"ตารางตั้งต้น: วางครบ {base.metrics['placed_periods']}/{base.metrics['demand_periods']} คาบ, ชน {base.verification['conflicts']}, ใช้เวลา {base.seconds:.0f} วินาที. "
      f"แต่ละข้อเริ่มจากตารางตั้งต้นเดียวกัน จัดใหม่ด้วยเวลา {secs:.0f} วินาที\n")
print("| # | กลุ่ม | เงื่อนไข (พิมพ์) | แปลงได้ | Hard ผ่าน | วางครบ | ย้ายบล็อก | วินาที |")
print("|---|---|---|---|---|---|---|---|")
rows = []
for n, (grp, text) in enumerate(CASES, 1):
    prob = Problem.from_dict(prob0.to_dict())
    acts, need = rules_th.parse(prob, text)
    good, errs = [], []
    for a in acts:
        c, err = conditions.validate(prob, a)
        (good if c else errs).append(c or err)
    if not good:
        print(f"| {n} | {grp} | {text} | ไม่ ({need or (errs[0] if errs else 'อ่านไม่ออก')}) | - | - | - | - |", flush=True)
        rows.append((grp, False, None, None, None, None))
        continue
    recs, _ = conditions.apply_conditions(prob, good, [])
    a0 = time.time()
    r = run_agent(prob, "cpsat", 7, secs, keep=base.placements)
    dt = time.time() - a0
    old = {key(p) for p in base.placements}
    moved = sum(1 for p in r.placements if key(p) not in old)
    hard = r.verification["conflicts"] == 0
    full = r.metrics["placed_periods"] >= r.metrics["demand_periods"]
    rows.append((grp, True, hard, full, moved, dt))
    why = ""
    if not full:
        errs = [x["message"] for x in filecheck.feasibility(prob) if x["level"] == "error"]
        if errs:   # necessary conditions fail: no timetable could place everything
            why = " — พิสูจน์แล้วว่าจัดครบไม่ได้: " + errs[0]
        else:      # not proven impossible: try once more from scratch with a longer budget, to tell solver limits from data limits
            r2 = run_agent(prob, "cpsat", 11, max(60.0, 3 * secs))
            if r2.metrics["placed_periods"] >= r2.metrics["demand_periods"] and r2.verification["conflicts"] == 0:
                why = " — จัดไม่ครบในการรันนี้ แต่จัดครบได้เมื่อจัดใหม่ทั้งหมดด้วยเวลา 60 วินาที (ยังไม่ครบเพราะซ่อมเฉพาะจุดไม่พอ)"
            else:
                why = f" — จัดไม่ครบในการรันนี้ (จัดใหม่ทั้งหมด 60 วินาทีได้ {r2.metrics['placed_periods']}/{r2.metrics['demand_periods']}) ยังไม่ได้พิสูจน์ว่าเป็นไปไม่ได้"
    print(f"| {n} | {grp} | {text} | {len(good)} เงื่อนไข | {'✓' if hard else '✕ ' + str(r.verification['conflicts'])} | "
          f"{'✓' if full else str(r.metrics['placed_periods']) + '/' + str(r.metrics['demand_periods']) + why} | {moved}/{len(r.placements)} | {dt:.0f} |", flush=True)

ok = [x for x in rows if x[1]]
print(f"\n## สรุป\n")
print(f"- แปลงเงื่อนไขได้ {len(ok)}/{len(rows)} ข้อ (ตัวแปลงแบบกฎ ไม่ใช้ LLM)")
print(f"- Hard ผ่านทุกข้อที่แปลงได้: {sum(1 for x in ok if x[2])}/{len(ok)}")
print(f"- วางครบทุกคาบ: {sum(1 for x in ok if x[3])}/{len(ok)} (ที่ไม่ครบ เหตุผลอยู่ในตาราง: "พิสูจน์แล้วว่าจัดครบไม่ได้" หมายถึงเช็กเงื่อนไขขั้นต่ำแล้วไม่ผ่านจริง ส่วน "จัดไม่ครบในการรันนี้" ยังไม่ได้พิสูจน์ว่าเป็นไปไม่ได้)")
if ok:
    mv = [x[4] for x in ok]
    print(f"- บล็อกที่ย้าย: มัธยฐาน {statistics.median(mv)} สูงสุด {max(mv)} ของ {len(base.placements)}")
    print(f"- เวลาจัดใหม่: เฉลี่ย {statistics.mean(x[5] for x in ok):.0f} วินาที สูงสุด {max(x[5] for x in ok):.0f} วินาที (งบ {secs:.0f})")
print(f"- ใช้เวลาซ้อมทั้งหมด {(time.time() - t0) / 60:.1f} นาที")
