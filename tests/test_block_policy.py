"""A subject is never cut so that one period stands alone (4+1 -> 3+2), and a day with a 5-period afternoon teaches a 5-period subject in ONE piece."""
import csv
import io
import os
import sys
import tempfile

os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from app import loader
from app.model import piece_lengths


def test_no_lone_period_when_a_block_can_be_shared():
    assert piece_lengths(5, 4) == [3, 2] and piece_lengths(4, 3) == [2, 2] and piece_lengths(6, 5) == [3, 3] and piece_lengths(9, 4) == [4, 3, 2]
    assert piece_lengths(5, 5) == [5] and piece_lengths(4, 4) == [4] and piece_lengths(2, 4) == [2] and piece_lengths(1, 4) == [1]   # nothing to share
    assert piece_lengths(3, 2) == [2, 1]                                                                                              # blocks of 2 cannot avoid it
    assert all(sum(piece_lengths(n, b)) == n for n in range(1, 25) for b in range(1, 8))


def _csv(header, rows):
    b = io.StringIO()
    csv.writer(b).writerows([header] + rows)
    return b.getvalue().encode("utf-8")


def _files(periods_per_day, n_long):
    """10 (or 8) periods a day with the break after the 5th: a 5-period afternoon (or a 3-period one)."""
    subj = [(f"S{i}", f"วิชา {i}", 1, 4) for i in range(n_long)]
    ts = [[k, d, p, f"{7 + p:02d}:00", f"{8 + p:02d}:00"] for k, (d, p) in enumerate(((d, p) for d in ["Mon", "Tue", "Wed", "Thu", "Fri"] for p in range(1, periods_per_day + 1)), 1)]
    return [("subject.csv", _csv(["subject_id", "subject_name", "theory", "practice", "credit"], [[s[0], s[1], s[2], s[3], 3] for s in subj])),
            ("teacher.csv", _csv(["teacher_id", "teacher_name"], [["T1", "ครู 1"]])),
            ("room.csv", _csv(["room_id", "room_name"], [["R1", "ห้อง 1"]])),
            ("student_group.csv", _csv(["group_id", "group_name", "student_count"], [["G1", "กลุ่ม 1", 25]])),
            ("teach.csv", _csv(["teacher_id", "subject_id"], [["T1", s[0]] for s in subj])),
            ("timeslot.csv", _csv(["timeslot_id", "day", "period", "start", "end"], ts)),
            ("register.csv", _csv(["group_id", "subject_id"], [["G1", s[0]] for s in subj]))]


def test_a_five_period_afternoon_keeps_a_five_period_subject_whole():
    prob = loader.auto_load(_files(10, 3))[0]
    assert prob.config.max_block == 5
    assert all(c.block == 5 and piece_lengths(c.periods, c.block) == [5] for c in prob.courses.values())


def test_a_class_holds_only_as_many_long_sessions_as_there_are_days_with_a_long_run():
    prob = loader.auto_load(_files(10, 7))[0]   # 7 five-period subjects, but only 5 afternoons (one 5-period run a day)
    whole = [c for c in prob.courses.values() if piece_lengths(c.periods, c.block) == [5]]
    cut = [c for c in prob.courses.values() if piece_lengths(c.periods, c.block) == [3, 2]]
    assert len(whole) == 5 and len(cut) == 2


def test_a_four_period_morning_and_short_afternoon_keeps_the_old_default():
    prob = loader.auto_load(_files(8, 2))[0]   # runs of 4 and 3: nothing longer than 4 exists
    assert prob.config.max_block == 4 and all(piece_lengths(c.periods, c.block) == [3, 2] for c in prob.courses.values())
