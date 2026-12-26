"""Data model for the timetabling problem.

Time is a grid of (day, period) slots. Lunch is a break period (`break_after`, default period 5,
12:00-13:00, shown as "พัก"): nothing can be scheduled in it, so no block can span it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

DAY_NAMES = ["จันทร์", "อังคาร", "พุธ", "พฤหัสบดี", "ศุกร์", "เสาร์", "อาทิตย์"]
DAY_SHORT = ["จ.", "อ.", "พ.", "พฤ.", "ศ.", "ส.", "อา."]

DEFAULT_TIMES = [f"{8 + i:02d}:00" for i in range(12)]  # 08:00 .. 19:00 -> last period ends 20:00


@dataclass
class Config:
    """Default grid: Mon-Fri, 12 one-hour periods 08:00-20:00 (the latest a college timetable runs).
    `break_after` lists the 1-based break periods (lunch)."""
    days: int = 5
    periods: int = 12
    break_after: list[int] = field(default_factory=lambda: [5])  # 1-based periods that are breaks ("พัก"): not schedulable
    start: str = "08:00"
    minutes: int = 60
    period_times: Optional[list] = None  # explicit start times override start/minutes
    group_max_per_day: Optional[int] = None  # a student group may have at most this many periods per day
    timeslot_ids: Optional[dict] = None  # "day,period" (0-based) -> timeslot id from the input file (for output.csv)
    day_labels: Optional[list] = None  # day names as written in the input file (e.g. Mon, Tue)
    blocked: set = field(default_factory=set)  # {(day, period)} nobody may use (closed day, cut periods)
    sources: dict = field(default_factory=dict)  # where each grid setting came from: break / cap / block -> "ค่าตามเอกสาร", "ไฟล์ตั้งค่า config.csv", ...
    max_block: Optional[int] = None  # longest run of consecutive periods one session may take (None = the importer's policy)
    soft_end: Optional[int] = None  # 0-based period: a class starting at or after it is avoided if possible (a wish, "ไม่เกิน 17:00")
    lunch_join: bool = False  # a subject longer than the morning is cut into the end of the morning + the start of the afternoon OF THE SAME DAY (preferred over two days)
    practice_cap: dict = field(default_factory=dict)  # {day: n}: on that day a group may have at most n practice subjects (a condition)
    practice_kind: Optional[tuple] = None  # (theory, practice) hours: only subjects of that kind count against practice_cap (None = every subject with practice hours)
    split_same_day: bool = False  # a subject may meet twice in one day (a morning part and an afternoon part); off = one run a day, as the score sheet reads

    def time_of(self, p: int) -> str:
        if self.period_times and p < len(self.period_times):
            return str(self.period_times[p])
        try:
            h, m = (int(x) for x in str(self.start).split(":")[:2])
        except ValueError:
            h, m = 8, 0
        t = h * 60 + m + p * int(self.minutes)
        return f"{(t // 60) % 24:02d}:{t % 60:02d}"

    def end_time(self) -> str:
        return self.time_of(self.periods)

    def period_label(self, p: int) -> str:
        return f"คาบ {p + 1} {self.time_of(p)}"

    @property
    def usable_periods(self) -> int:
        """Schedulable periods per day (breaks excluded)."""
        return self.periods - sum(1 for b in self.break_after if 1 <= b <= self.periods)

    @property
    def total_slots(self) -> int:
        return self.days * self.usable_periods

    def break_set(self) -> set:
        """0-based indexes of break periods."""
        return {b - 1 for b in self.break_after}

    def is_break(self, p: int) -> bool:
        return (p + 1) in self.break_after

    def rank(self, p: int) -> int:
        """Position among schedulable periods; consecutive classes have consecutive ranks
        even when a break sits between them (so lunch never counts as an idle gap)."""
        return p - sum(1 for b in self.break_after if b - 1 < p)

    def can_start_block(self, start: int, length: int) -> bool:
        """0-based start; the block must fit in the day and must not touch a break period."""
        if start < 0 or start + length > self.periods:
            return False
        br = self.break_set()
        return not any((start + i) in br for i in range(length))


@dataclass
class Teacher:
    id: str
    name: str
    max_per_day: int = 6
    unavailable: set = field(default_factory=set)  # {(day, period)}
    row: int = 0
    max_per_week: Optional[int] = None  # None = no weekly cap
    dept: str = ""
    role: str = ""  # e.g. "หัวหน้า": told by the admin (chat) or read from the file
    min_per_week: Optional[int] = None  # at least this many periods a week (a condition)
    every_day: bool = False  # must teach on every day (a condition)
    avoid: set = field(default_factory=set)  # {(day, period)} the teacher would rather not teach (soft: "ถ้าเป็นไปได้")
    even: bool = False  # in the group whose weekly hours should be close to each other (soft)
    qualification: str = ""  # shown on the personal timetable form (from an optional teacher.csv column)
    duty: str = ""  # special duties, same


@dataclass
class Room:
    id: str
    name: str
    capacity: int
    type: str = "ทั่วไป"
    row: int = 0
    unavailable: set = field(default_factory=set)  # {(day, period)} the room cannot be used
    dept: str = ""


@dataclass
class Group:
    id: str
    name: str
    size: int
    row: int = 0
    relax_to: Optional[int] = None  # set by auto-fix when no room is big enough: match rooms as if this many
    unavailable: set = field(default_factory=set)  # {(day, period)} the group cannot attend
    advisors: list = field(default_factory=list)  # teacher ids of the class advisor(s)
    advisor_text: str = ""  # the advisor names as written in the file

    @property
    def need(self) -> int:
        """Head-count used when matching rooms (== size unless auto-fix relaxed it)."""
        return self.relax_to if self.relax_to else self.size


@dataclass
class Course:
    id: str
    subject: str
    group_id: str
    teacher_id: str
    periods: int  # periods per week
    room_type: str = "ทั่วไป"
    block: int = 1  # consecutive periods per session
    row: int = 0
    code: str = ""  # catalogue code shown on the timetable (id may be a plan-row id)
    candidates: list = field(default_factory=list)  # eligible teacher ids when the teacher is left for the engine to choose
    auto_teacher: bool = False  # teacher_id was chosen by the engine, not given in the data
    pin: Optional[tuple] = None  # (day, start): a session of this course must start here (locked by the admin)
    forbid: set = field(default_factory=set)  # {(day, period)} this course must not use
    advisor_only: bool = False  # only an advisor of the group may teach it (a condition)
    joint: str = ""  # same tag = a joint class: these courses (one per group) meet at the same time, in one shared room
    same_teacher: bool = False  # the same subject of every group should have one teacher (soft)
    theory: Optional[int] = None  # theory / practice hours and credit as the subject table says (for the printed form); None = not given
    practice: Optional[int] = None
    credit: Optional[int] = None
    section: str = ""  # "sections" format: the section this course is one group of
    pieces: list = field(default_factory=list)  # block lengths the file states ("2+2"); empty = cut by `block`
    head: int = 0  # head-count the file states for this class (includes students from other groups); 0 = the group sizes
    block_free: bool = False  # the block length is the system's policy (the file did not state one), so the dense solver may cut sessions freely


@dataclass
class Student:
    id: str
    name: str
    group_id: str
    row: int = 0


@dataclass
class Unit:
    """One schedulable session: a block of `length` consecutive periods of a course."""
    uid: int
    course_id: str
    index: int
    length: int


@dataclass
class Placement:
    course_id: str
    index: int
    day: int
    start: int
    length: int
    room_id: str

    def slots(self):
        return [(self.day, self.start + i) for i in range(self.length)]


def piece_lengths(periods: int, block: int) -> list[int]:
    """The sessions a subject is taught in: whole blocks, and the rest. A rest of ONE period is never left alone (a one-period session beside
    a long block looks like a mistake and often lands on a different day): 4+1 becomes 3+2, 3+1 becomes 2+2, 6 with blocks of 5 becomes 3+3."""
    block = max(1, int(block or 1))
    n_full, rest = divmod(int(periods), block)
    out = [block] * n_full + ([rest] if rest else [])
    if rest == 1 and n_full >= 1 and block >= 3:
        total = block + 1
        a = (total + 1) // 2
        out = [block] * (n_full - 1) + [a, total - a]
    return out


_COMPUTER_DEPT = ("คอม", "สารสนเทศ", "ไอที", "ดิจิทัล")   # what a college may call the computer department


def counts_as_practice(cfg, c) -> bool:
    """Does subject c count against a day's practice limit? Any subject with practice hours, or - when the condition names a kind such as
    "ปฏิบัติ 1-4" - only subjects with exactly that theory and practice hours."""
    if (c.practice or 0) <= 0:
        return False
    k = getattr(cfg, "practice_kind", None)
    return k is None or (c.theory or 0, c.practice or 0) == tuple(k)


def is_computer_dept(name: str) -> bool:
    """"แผนกคอมพิวเตอร์" is written many ways in the files: คอมพิวเตอร์ธุรกิจ, เทคโนโลยีสารสนเทศ, IT ..."""
    n = str(name or "").lower()
    return any(w in n for w in _COMPUTER_DEPT) or re.search(r"(?<![a-z])it(?![a-z])", n) is not None


@dataclass
class Problem:
    config: Config = field(default_factory=Config)
    teachers: dict = field(default_factory=dict)
    rooms: dict = field(default_factory=dict)
    groups: dict = field(default_factory=dict)
    courses: dict = field(default_factory=dict)
    students: dict = field(default_factory=dict)
    weights_hint: dict = field(default_factory=dict)  # soft-rule weights found in the input file
    notes: list = field(default_factory=list)  # things the importer noticed but could not model
    source_format: str = ""  # "official" = the 7-CSV competition format (enables output.csv export)
    skipped: list = field(default_factory=list)  # input rows the importer could not use (reported as incomplete, never hidden)
    defaults_off: list = field(default_factory=list)  # default rules of the format that the administrator removed ("joint_common"): never put back
    clashes: list = field(default_factory=list)  # [[student id, [course ids]]]: courses one student takes across groups, never at the same time
    meta: dict = field(default_factory=dict)  # the printed form's header: college, term, year, dates, signatories (settings table or the admin's form)

    def units(self) -> list[Unit]:
        out: list[Unit] = []
        for c in self.courses.values():
            for i, ln in enumerate(c.pieces if c.pieces and sum(c.pieces) == c.periods else piece_lengths(c.periods, c.block)):
                out.append(Unit(len(out), c.id, i, ln))
        return out

    @staticmethod
    def joint_one_teacher(tag: str) -> bool:
        """"JS:" joint classes are taught by ONE teacher to all the groups together (the common subjects of groups that study them jointly);
        other joint classes bring a teacher per group."""
        return bool(tag) and tag.startswith("JS:")

    def joint_followers(self) -> set:
        """Courses that one teacher teaches TOGETHER with another group's course (same joint tag, same teacher): the teacher is in the room
        once, so only the first of them (by id) counts for the teacher's time, load and clashes. The others are the 'followers'."""
        first: dict = {}
        out = set()
        for cid in sorted(self.courses):
            c = self.courses[cid]
            if not c.joint or not c.teacher_id:
                continue
            k = (c.joint, c.teacher_id)
            if k in first:
                out.add(cid)
            else:
                first[k] = cid
        return out

    def student_courses(self, student_id: str) -> tuple[set, list]:
        """(every course the student attends, those taken on top of their own group's) - own group plus extra registrations."""
        s = self.students.get(student_id)
        mine = {c.id for c in self.courses.values() if s and c.group_id == s.group_id}
        own_sections = {self.courses[c].section for c in mine if self.courses[c].section}
        extra = sorted({c for st, cids in self.clashes if st == student_id for c in cids
                        if c in self.courses and self.courses[c].section not in own_sections})
        return mine | set(extra), extra

    def teacher_periods(self, teacher_id: str) -> int:
        """Periods this teacher has to teach in a week: a class taught to two groups together is one class."""
        skip = self.joint_followers()
        return sum(c.periods for c in self.courses.values() if c.teacher_id == teacher_id and c.id not in skip)

    def joint_size(self, course: Course) -> int:
        """Head-count of a course; a joint class needs a room for all of its groups together."""
        if course.head:
            return course.head
        if not course.joint:
            g = self.groups.get(course.group_id)
            return g.need if g else 0
        ids = {c.group_id for c in self.courses.values() if c.joint == course.joint and c.group_id in self.groups}
        return sum(self.groups[i].need for i in ids)

    def compatible_rooms(self, course: Course) -> list[Room]:
        size = self.joint_size(course)
        return [r for r in self.rooms.values() if r.type == course.room_type and r.capacity >= size]

    def summary(self) -> dict:
        return {
            "teachers": len(self.teachers),
            "rooms": len(self.rooms),
            "groups": len(self.groups),
            "courses": len(self.courses),   # registrations: one per (group, subject) row
            "subjects": len({c.code or c.subject for c in self.courses.values()}),   # distinct subjects
            "students": len(self.students),
            "head_count": sum(g.size for g in self.groups.values()),   # the students of all classes, whether or not a list of students was given
            "periods_total": sum(c.periods for c in self.courses.values()),
            "days": self.config.days,
            "periods_per_day": self.config.periods,
        }

    # -- (de)serialisation (exact round trip, used to persist state) --------
    def to_dict(self) -> dict:
        slots = lambda s: sorted([list(x) for x in s])
        return {
            "config": {"days": self.config.days, "periods": self.config.periods,
                       "break_after": self.config.break_after, "period_times": self.config.period_times,
                       "start": self.config.start, "minutes": self.config.minutes,
                       "group_max_per_day": self.config.group_max_per_day,
                       "timeslot_ids": self.config.timeslot_ids, "day_labels": self.config.day_labels,
                       "blocked": slots(self.config.blocked), "soft_end": self.config.soft_end,
                       "max_block": self.config.max_block, "sources": dict(self.config.sources),
                       "split_same_day": bool(self.config.split_same_day), "lunch_join": bool(self.config.lunch_join),
                       "practice_cap": {str(k): v for k, v in self.config.practice_cap.items()},
                       "practice_kind": list(self.config.practice_kind) if self.config.practice_kind else None},
            "source_format": self.source_format,
            "teachers": [{"id": t.id, "name": t.name, "max_per_day": t.max_per_day, "unavailable": slots(t.unavailable),
                          "max_per_week": t.max_per_week, "dept": t.dept, "role": t.role, "min_per_week": t.min_per_week,
                          "every_day": t.every_day, "avoid": slots(t.avoid), "even": t.even,
                          "qualification": t.qualification, "duty": t.duty} for t in self.teachers.values()],
            "rooms": [{"id": r.id, "name": r.name, "capacity": r.capacity, "type": r.type,
                       "unavailable": slots(r.unavailable), "dept": r.dept} for r in self.rooms.values()],
            "groups": [{"id": g.id, "name": g.name, "size": g.size, "relax_to": g.relax_to,
                        "unavailable": slots(g.unavailable), "advisors": list(g.advisors), "advisor_text": g.advisor_text} for g in self.groups.values()],
            "courses": [{"id": c.id, "subject": c.subject, "group_id": c.group_id, "teacher_id": c.teacher_id,
                         "periods": c.periods, "room_type": c.room_type, "block": c.block, "code": c.code,
                         "candidates": list(c.candidates), "auto_teacher": c.auto_teacher,
                         "pin": list(c.pin) if c.pin else None, "forbid": slots(c.forbid), "advisor_only": c.advisor_only, "joint": c.joint, "same_teacher": c.same_teacher,
                         "theory": c.theory, "practice": c.practice, "credit": c.credit, "block_free": c.block_free,
                         "section": c.section, "pieces": list(c.pieces), "head": c.head} for c in self.courses.values()],
            "clashes": self.clashes,
            "students": [{"id": s.id, "name": s.name, "group_id": s.group_id} for s in self.students.values()],
            "weights_hint": self.weights_hint, "notes": self.notes, "skipped": self.skipped, "meta": self.meta,
            "defaults_off": list(self.defaults_off),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "Problem":
        c = d.get("config", {})
        cfg = Config(days=c.get("days", 5), periods=c.get("periods", 12), break_after=list(c.get("break_after", [5])),
                     start=c.get("start", "08:00"), minutes=c.get("minutes", 60), period_times=c.get("period_times"),
                     group_max_per_day=c.get("group_max_per_day"), timeslot_ids=c.get("timeslot_ids"),
                     day_labels=c.get("day_labels"))
        sl = lambda xs: {tuple(x) for x in xs or []}
        cfg.blocked = sl(c.get("blocked"))
        cfg.soft_end = c.get("soft_end")
        cfg.max_block = c.get("max_block")
        cfg.split_same_day = bool(c.get("split_same_day", False))
        cfg.lunch_join = bool(c.get("lunch_join", False))
        cfg.practice_cap = {int(k): int(v) for k, v in (c.get("practice_cap") or {}).items()}
        cfg.practice_kind = tuple(int(x) for x in c["practice_kind"]) if c.get("practice_kind") else None
        cfg.sources = dict(c.get("sources") or {})
        p = cls(config=cfg)
        p.source_format = d.get("source_format", "")
        for t in d.get("teachers", []):
            p.teachers[t["id"]] = Teacher(t["id"], t["name"], t.get("max_per_day", 6), sl(t.get("unavailable")), 0,
                                          t.get("max_per_week"), t.get("dept", ""), t.get("role", ""), t.get("min_per_week"), bool(t.get("every_day")), sl(t.get("avoid")), bool(t.get("even")),
                                          t.get("qualification", ""), t.get("duty", ""))
        for r in d.get("rooms", []):
            p.rooms[r["id"]] = Room(r["id"], r["name"], r["capacity"], r.get("type", "ทั่วไป"), 0, sl(r.get("unavailable")), r.get("dept", ""))
        for g in d.get("groups", []):
            p.groups[g["id"]] = Group(g["id"], g["name"], g["size"], 0, g.get("relax_to"), sl(g.get("unavailable")),
                                      list(g.get("advisors", [])), g.get("advisor_text", ""))
        for x in d.get("courses", []):
            p.courses[x["id"]] = Course(x["id"], x["subject"], x["group_id"], x["teacher_id"], x["periods"],
                                        x.get("room_type", "ทั่วไป"), x.get("block", 1), 0, x.get("code", ""),
                                        list(x.get("candidates", [])), x.get("auto_teacher", False),
                                        tuple(x["pin"]) if x.get("pin") else None, sl(x.get("forbid")), bool(x.get("advisor_only")), x.get("joint", ""), bool(x.get("same_teacher")),
                                        x.get("theory"), x.get("practice"), x.get("credit"), x.get("section", ""), list(x.get("pieces") or []), int(x.get("head") or 0),
                                        bool(x.get("block_free")))
        for s in d.get("students", []):
            p.students[s["id"]] = Student(s["id"], s["name"], s["group_id"])
        p.weights_hint = dict(d.get("weights_hint", {}))
        p.meta = dict(d.get("meta", {}))
        p.defaults_off = list(d.get("defaults_off", []))
        p.notes = list(d.get("notes", []))
        p.skipped = list(d.get("skipped", []))
        p.clashes = [list(x) for x in d.get("clashes", [])]
        return p
