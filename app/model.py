"""Data model for the timetabling problem.

Time is a grid of (day, period) slots. Lunch is modelled as `break_after`:
a multi-period block may not straddle a break.
"""
from __future__ import annotations

from dataclasses import dataclass, field

DAY_NAMES = ["จันทร์", "อังคาร", "พุธ", "พฤหัสบดี", "ศุกร์", "เสาร์", "อาทิตย์"]
DAY_SHORT = ["จ.", "อ.", "พ.", "พฤ.", "ศ.", "ส.", "อา."]

DEFAULT_TIMES = ["08:00", "09:00", "10:00", "11:00", "13:00", "14:00", "15:00", "16:00"]


@dataclass
class Config:
    days: int = 5
    periods: int = 8
    break_after: list[int] = field(default_factory=lambda: [4])  # lunch after period 4 (1-based)
    period_times: list[str] = field(default_factory=lambda: list(DEFAULT_TIMES))

    def period_label(self, p: int) -> str:
        t = self.period_times[p] if p < len(self.period_times) else ""
        return f"คาบ {p + 1}" + (f" {t}" if t else "")

    def can_start_block(self, start: int, length: int) -> bool:
        """0-based start; block must fit in the day and must not cross a break."""
        if start < 0 or start + length > self.periods:
            return False
        for b in self.break_after:  # break after 1-based period b => between index b-1 and b
            if start < b <= start + length - 1:
                return False
        return True


@dataclass
class Teacher:
    id: str
    name: str
    max_per_day: int = 6
    unavailable: set = field(default_factory=set)  # {(day, period)}
    row: int = 0


@dataclass
class Room:
    id: str
    name: str
    capacity: int
    type: str = "ทั่วไป"
    row: int = 0


@dataclass
class Group:
    id: str
    name: str
    size: int
    row: int = 0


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


@dataclass
class Problem:
    config: Config = field(default_factory=Config)
    teachers: dict = field(default_factory=dict)
    rooms: dict = field(default_factory=dict)
    groups: dict = field(default_factory=dict)
    courses: dict = field(default_factory=dict)
    students: dict = field(default_factory=dict)

    def units(self) -> list[Unit]:
        out: list[Unit] = []
        for c in self.courses.values():
            block = max(1, c.block)
            n_full, rest = divmod(c.periods, block)
            lengths = [block] * n_full + ([rest] if rest else [])
            for i, ln in enumerate(lengths):
                out.append(Unit(len(out), c.id, i, ln))
        return out

    def compatible_rooms(self, course: Course) -> list[Room]:
        g = self.groups.get(course.group_id)
        size = g.size if g else 0
        return [r for r in self.rooms.values() if r.type == course.room_type and r.capacity >= size]

    def summary(self) -> dict:
        return {
            "teachers": len(self.teachers),
            "rooms": len(self.rooms),
            "groups": len(self.groups),
            "courses": len(self.courses),
            "students": len(self.students),
            "periods_total": sum(c.periods for c in self.courses.values()),
            "days": self.config.days,
            "periods_per_day": self.config.periods,
        }

    # -- (de)serialisation -------------------------------------------------
    def to_dict(self) -> dict:
        def tj(t: Teacher):
            return {"id": t.id, "name": t.name, "max_per_day": t.max_per_day,
                    "unavailable": sorted([list(x) for x in t.unavailable])}
        return {
            "config": {"days": self.config.days, "periods": self.config.periods,
                       "break_after": self.config.break_after, "period_times": self.config.period_times},
            "teachers": [tj(t) for t in self.teachers.values()],
            "rooms": [{"id": r.id, "name": r.name, "capacity": r.capacity, "type": r.type} for r in self.rooms.values()],
            "groups": [{"id": g.id, "name": g.name, "size": g.size} for g in self.groups.values()],
            "courses": [{"id": c.id, "subject": c.subject, "group_id": c.group_id, "teacher_id": c.teacher_id,
                         "periods": c.periods, "room_type": c.room_type, "block": c.block} for c in self.courses.values()],
            "students": [{"id": s.id, "name": s.name, "group_id": s.group_id} for s in self.students.values()],
        }
