"""Synthetic datasets (small / medium / large) for practice and stress tests."""
from __future__ import annotations

import csv
import io
import random

SIZES = {
    #        groups teachers rooms labs
    "small": (6, 9, 4, 2),
    "medium": (20, 32, 14, 6),
    "large": (60, 95, 34, 22),
    "huge": (150, 240, 80, 58),
}

GENERAL = [("คณิตศาสตร์ประยุกต์", 3), ("ภาษาอังกฤษเพื่ออาชีพ", 3), ("ภาษาไทยเพื่อการสื่อสาร", 2),
           ("วิทยาศาสตร์เพื่อพัฒนาทักษะชีวิต", 2), ("พลศึกษา", 1), ("กิจกรรมองค์การวิชาชีพ", 1),
           ("เศรษฐกิจพอเพียง", 1), ("การบริหารธุรกิจเบื้องต้น", 2)]
LAB = [("การเขียนโปรแกรมคอมพิวเตอร์", 4, 2), ("ระบบฐานข้อมูล", 4, 2), ("เครือข่ายคอมพิวเตอร์", 3, 3),
       ("ปัญญาประดิษฐ์เบื้องต้น", 4, 2), ("การพัฒนาเว็บ", 4, 2), ("ความปลอดภัยไซเบอร์", 3, 3),
       ("วิทยาการข้อมูล", 3, 3), ("การออกแบบ UX/UI", 2, 2)]
TH_FIRST = ["สมศรี", "วิชัย", "มานะ", "นภา", "ชัย", "อรุณ", "ปราณี", "สุรชัย", "กมล", "ธนา", "พิมพ์", "รัตนา",
            "ประเสริฐ", "จินตนา", "สมหมาย", "วรรณา", "อนันต์", "ศิริ", "เกียรติ", "ลัดดา"]


def _csv(headers, rows) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(headers)
    w.writerows(rows)
    return ("﻿" + buf.getvalue()).encode("utf-8")


def sample_files(size: str = "small", seed: int = 7, with_errors: bool = False) -> list[tuple[str, bytes]]:
    n_g, n_t, n_r, n_l = SIZES[size]
    rng = random.Random(seed)
    days, periods = 5, 8
    total = days * periods

    teachers = []
    for i in range(n_t):
        name = f"ครู{TH_FIRST[i % len(TH_FIRST)]}{'' if i < len(TH_FIRST) else ' ' + str(i // len(TH_FIRST) + 1)}"
        un = []
        if rng.random() < 0.25:
            un.append(f"{rng.choice(['จ', 'อ', 'พ', 'พฤ', 'ศ'])}")  # whole day off
        if rng.random() < 0.3:
            for _ in range(rng.randint(1, 3)):
                un.append(f"{rng.choice(['จ', 'อ', 'พ', 'พฤ', 'ศ'])}.{rng.randint(1, 8)}")
        teachers.append([f"T{i + 1:03d}", name, rng.choice([5, 6, 6, 6, 7]), ";".join(un)])

    rooms = []
    for i in range(n_r):
        rooms.append([f"R{i + 1:02d}", f"ห้อง {200 + i + 1}", rng.choice([36, 40, 40, 45]), "ทั่วไป"])
    for i in range(n_l):
        rooms.append([f"L{i + 1:02d}", f"LAB{i + 1}", rng.choice([36, 40]), "แล็บ"])

    groups = []
    for i in range(n_g):
        lvl = 1 + (i % 2)
        groups.append([f"G{i + 1:02d}", f"ปวส.{lvl}/{i // 2 + 1}", rng.randint(18, 34)])

    # teacher pools: ~60% general-teachers, ~40% lab-teachers
    n_lab_t = max(2, int(n_t * 0.45))
    lab_pool = list(range(n_lab_t))
    gen_pool = list(range(n_lab_t, n_t))
    load = [0] * n_t
    cap = [min(int(total * 0.55), int(t[2]) * days) for t in teachers]

    def pick(pool):
        ok = [i for i in pool if load[i] < cap[i]]
        return min(ok or pool, key=lambda i: (load[i] / cap[i], rng.random()))

    courses = []
    cid = 1
    for g in groups:
        gen = rng.sample(GENERAL, 5)
        lab = rng.sample(LAB, 3)
        for subj, per in gen:
            ti = pick(gen_pool)
            load[ti] += per
            courses.append([f"C{cid:03d}", subj, g[0], teachers[ti][0], per, "ทั่วไป", 1])
            cid += 1
        for subj, per, blk in lab:
            ti = pick(lab_pool)
            load[ti] += per
            courses.append([f"C{cid:03d}", subj, g[0], teachers[ti][0], per, "แล็บ", blk])
            cid += 1

    students = []
    sid = 1
    for g in groups:
        for _ in range(min(int(g[2]), 6)):  # a few per group is enough for the lookup demo
            students.append([f"67{sid:05d}", f"นักเรียน {sid}", g[0]])
            sid += 1

    if with_errors:
        courses.append(["C001", "วิชาซ้ำ", groups[0][0], teachers[0][0], 2, "ทั่วไป", 1])
        courses.append([f"C{cid:03d}", "วิชากลุ่มผี", "G99", teachers[0][0], 2, "ทั่วไป", 1])

    return [
        ("teachers.csv", _csv(["id", "name", "max_per_day", "unavailable"], teachers)),
        ("rooms.csv", _csv(["id", "name", "capacity", "type"], rooms)),
        ("groups.csv", _csv(["id", "name", "size"], groups)),
        ("courses.csv", _csv(["id", "subject", "group_id", "teacher_id", "periods", "room_type", "block"], courses)),
        ("students.csv", _csv(["id", "name", "group_id"], students)),
    ]
