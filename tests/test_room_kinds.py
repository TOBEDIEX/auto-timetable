"""The newer competition files: room.csv has room_type, student_group.csv has no student_count, timeslot.csv uses P01 / is_lunch,
subject.csv has theory_hours / practice_hours. A subject with no room type of its own is matched by NAME to the kinds of room."""
import collections

from app import loader
from app.agent import run_agent

TH, CN, LAB = "ห้องเรียนทฤษฎี", "ห้องเรียนภาษาจีน", "ห้องปฏิบัติการคอมพิวเตอร์"


def _files():
    def csv(*rows):
        return ("\n".join(",".join(r) for r in rows) + "\n").encode("utf-8")
    ts = [["timeslot_id", "day", "day_name", "period", "start_time", "end_time", "is_lunch", "teaching_allowed", "note"]]
    for d in ("MON", "TUE", "WED", "THU", "FRI"):
        for p in range(1, 13):
            lunch = p == 5
            ts.append([f"{d}_P{p:02d}", d, d, f"P{p:02d}", f"{7 + p}:00", f"{8 + p}:00", "1" if lunch else "0", "0" if lunch else "1", "พักกลางวัน" if lunch else ""])
    return [
        ("room.csv", csv(["room_id", "room_name", "room_type"], ["R1", "ห้อง 1", TH], ["R2", "ห้อง 2", TH], ["R3", "ห้อง 3", CN], ["R4", "ห้อง 4", LAB])),
        ("student_group.csv", csv(["group_id", "group_code", "group_name", "advisor_name"], ["G1", "1", "สทส.1", "นายสมชาย ใจดี"])),
        ("teacher.csv", csv(["teacher_id", "teacher_name", "department"], ["T1", "นายสมชาย ใจดี", "เทคโนโลยีสารสนเทศ"], ["T2", "ครูมาลี", "ครูต่างแผนก"], ["T3", "ครูหลี่", "ครูต่างแผนก"])),
        ("subject.csv", csv(["subject_id", "subject_name", "theory_hours", "practice_hours", "credit"],
                            ["S1", "การสนทนาภาษาจีนสำหรับการทำงาน", "0", "2", "1"], ["S2", "การพัฒนาซอฟต์แวร์เชิงวัตถุ", "1", "4", "3"],
                            ["S3", "กฎหมายแรงงาน", "1", "0", "1"], ["S4", "คณิตศาสตร์คอมพิวเตอร์", "1", "2", "2"])),
        ("teach.csv", csv(["teacher_id", "subject_id"], ["T3", "S1"], ["T1", "S2"], ["T2", "S3"], ["T1", "S4"])),
        ("timeslot.csv", csv(*ts)),
        ("register.csv", csv(["group_id", "subject_id", "theory_hours", "practice_hours", "credit"],
                             ["G1", "S1", "0", "2", "1"], ["G1", "S2", "1", "4", "3"], ["G1", "S3", "1", "0", "1"], ["G1", "S4", "1", "2", "2"])),
    ]


def test_new_format_is_read_as_the_official_set():
    prob, _ = loader.auto_load(_files())
    assert prob.source_format == "official"
    assert (prob.config.days, prob.config.periods) == (5, 12)
    assert prob.config.break_after == [5]          # is_lunch / teaching_allowed, period written "P05"
    assert sum(c.periods for c in prob.courses.values()) == 2 + 5 + 1 + 3
    assert prob.groups["G1"].advisors == ["T1"]    # "advisor_name" with a title in front


def test_subject_room_kinds_follow_the_subject_name():
    prob, _ = loader.auto_load(_files())
    kind = {c.code: c.room_type for c in prob.courses.values()}
    assert kind == {"S1": CN, "S2": LAB, "S3": TH, "S4": LAB}


def test_timetable_uses_matching_rooms_and_keeps_subjects_whole():
    prob, _ = loader.auto_load(_files())
    run = run_agent(prob, "cpsat", 1, 8)
    assert not run.unplaced and run.verification["conflicts"] == 0
    for pl in run.placements:
        assert prob.rooms[pl.room_id].type == prob.courses[pl.course_id].room_type
    pieces = collections.Counter(pl.course_id for pl in run.placements)
    assert max(pieces.values()) == 1               # nothing is split when it can be kept whole
