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


# ---- the four kinds of sentence the organisers may add on the day, typed with the ids written in the files
def _chat(prob, text):
    from app import assistant
    return assistant.chat(prob, [{"role": "user", "content": text}], None)


def test_sentences_with_file_ids_are_understood():
    prob, _ = loader.auto_load(_files())
    a = _chat(prob, "ครู T3 ไม่สามารถสอนในวันศุกร์คาบ 13:00 เป็นต้นไป")["actions"]
    assert a and a[0]["action"] == "teacher_unavailable" and a[0]["teacher"] == "T3" and a[0]["slots"] == "ศ.6-12"
    a = _chat(prob, "ห้อง R2 ไม่สามารถใช้งานได้ตลอดเทอม")["actions"]
    assert a and a[0]["action"] == "room_unavailable" and a[0]["room"] == "R2" and len(a[0]["slots"].split(";")) == 5
    a = _chat(prob, "ครู T3 ไม่สามารถสอนวันพฤหัสบดี คาบ 1-2")["actions"]
    assert a and a[0]["teacher"] == "T3" and a[0]["slots"] == "พฤ.1-2"
    a = _chat(prob, "ครูสมชาย ไม่ว่างวันจันทร์")["actions"]   # a name written without its title
    assert a and a[0]["teacher"] == "T1"


def test_practice_limit_per_day_is_a_rule_the_solver_keeps():
    prob, _ = loader.auto_load(_files())
    acts = _chat(prob, "แต่ละกลุ่มเรียนมีคาบปฏิบัติได้ไม่เกิน 1 รายวิชาต่อวัน เฉพาะวันจันทร์ ทุกกลุ่มเรียน")["actions"]
    assert acts and acts[0]["action"] == "group_practice_limit" and acts[0]["day_idx"] == [0] and acts[0]["limit"] == 1
    from app import assistant
    recs, _sk = assistant.apply_conditions(prob, acts, [])
    assert recs and prob.config.practice_cap == {0: 1}
    run = run_agent(prob, "cpsat", 1, 8)
    assert not run.unplaced
    assert next(c for c in run.verification["checks"] if c["key"] == "practice_day")["ok"]
    mon = {prob.courses[pl.course_id].code for pl in run.placements if pl.day == 0 and (prob.courses[pl.course_id].practice or 0) > 0}
    assert len(mon) <= 1
    from app import conditions
    conditions.revert_condition(prob, recs[0])    # undo puts the original data back
    assert prob.config.practice_cap == {}
    assert loader.Problem.from_dict(prob.to_dict()).config.practice_cap == {}


def test_file_check_reads_the_new_hour_columns_too():
    """The check page used to look only for `theory` / `practice`: with theory_hours / practice_hours it said every subject had 0 periods and stopped the run."""
    from app import filecheck
    files = _files()
    prob, _ = loader.auto_load(files)
    bad = [f for f in filecheck.crosscheck(files, prob) if f.get("code") == "subject_zero_hours"]
    assert not bad, bad


def test_import_tells_which_file_to_fix_for_the_scout_subject_and_departments():
    from app import filecheck
    files = _files()
    # a scout subject in group G1 whose advisor (T1) is not allowed to teach it, and no field in room.csv
    files = [(n, b + ("S9,กิจกรรมลูกเสือวิสามัญ,0,2,0\n".encode() if n == "subject.csv" else b"G1,S9,0,2,0\n" if n == "register.csv" else b"T2,S9\n" if n == "teach.csv" else b"")) for n, b in files]
    prob, _ = loader.auto_load(files)
    codes = {f.get("code"): f for f in filecheck.crosscheck(files, prob)}
    assert "scout_no_field" in codes and "room.csv" == codes["scout_no_field"]["file"]
    assert "scout_advisor_cannot_teach" in codes and "teach.csv" == codes["scout_advisor_cannot_teach"]["file"]
    info = [f for f in filecheck.crosscheck(files, prob) if "แผนกครู" in f["message"]]
    assert info and "ถือเป็นแผนกคอมพิวเตอร์: เทคโนโลยีสารสนเทศ" in info[0]["message"]


def test_computer_department_is_matched_by_what_it_is_called():
    from app.model import is_computer_dept
    assert all(is_computer_dept(x) for x in ("คอมพิวเตอร์ธุรกิจ", "เทคโนโลยีสารสนเทศ", "IT"))
    assert not any(is_computer_dept(x) for x in ("ครูต่างแผนก", "ช่างยนต์", ""))
    prob, _ = loader.auto_load(_files())
    a = _chat(prob, "ครูแผนกคอมพิวเตอร์ต้องสอนทุกวัน")["actions"]
    assert a and a[0]["action"] == "teacher_every_day" and a[0]["teachers"] == ["T1"]
