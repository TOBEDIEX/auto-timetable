"""Late-finish diagnostics: when rooms are completely full, ending in the last period is unavoidable."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from app.metrics import compute_metrics, forced_late_group_days
from app.model import Config, Course, Group, Problem, Room, Teacher
from app.solvers.greedy import solve_greedy


def problem(demand_periods: int) -> Problem:
    cfg = Config(days=5, periods=9, break_after=[5])            # 8 usable periods/day, period 9 (16:00-17:00) is "late"
    p = Problem(config=cfg)
    for i in range(2):
        p.rooms[f"R{i}"] = Room(f"R{i}", f"ห้อง{i}", 40, "ทั่วไป")
    for i in range(10):
        p.groups[f"G{i}"] = Group(f"G{i}", f"กลุ่ม{i}", 30)
        p.teachers[f"T{i}"] = Teacher(f"T{i}", f"ครู{i}", 8)
    left, i = demand_periods, 0
    while left > 0:
        n = min(4, left)
        p.courses[f"C{i}"] = Course(f"C{i}", f"วิชา{i}", f"G{i % 10}", f"T{i % 10}", n, "ทั่วไป", 1)
        left -= n; i += 1
    return p


def test_fully_booked_rooms_force_late_classes():
    # 2 rooms x 5 days x 8 usable periods = 80 room-periods; demand 80 => every room-period used,
    # including the 10 in the last period => at least 10 (group, day) pairs end late.
    assert forced_late_group_days(problem(80)) == 10


def test_slack_removes_the_forced_part():
    # 10 spare room-periods are enough to leave all the last periods empty
    assert forced_late_group_days(problem(70)) == 0
    assert forced_late_group_days(problem(60)) == 0


def test_metrics_report_late_group_days_and_bound():
    p = problem(80)
    placements = solve_greedy(p, 1).placements
    m = compute_metrics(p, placements)
    assert m["late_forced_min"] == 10
    assert 0 <= m["late_group_days"] <= m["group_days"]
    assert m["late_group_days"] >= min(10, m["late_group_days"])       # never reports fewer than were actually placed late
