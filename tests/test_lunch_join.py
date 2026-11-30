"""A subject too long for the morning (5 or 6 periods with 4-period blocks) is taught on ONE day, the end of the morning plus the first
period after lunch, instead of 4 + 1 on two different days. The importer turns it on; the settings table can turn it off."""
import csv
import io
import os
import sys
import tempfile
from collections import defaultdict

os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from app import loader, official, rubric
from app.model import Problem
from app.solvers.common import is_lunch_straddle, lunch_bounds, lunch_pairs, soft_cost
from app.solvers.cpsat import solve_cpsat
from app.verify import verify


def _csv(header, rows):
    b = io.StringIO()
    w = csv.writer(b)
    w.writerow(header)
    w.writerows(rows)
    return b.getvalue().encode("utf-8")


def _files(extra_cfg=None):
    subj = [("S1", "ระบบปฏิบัติการเครือข่าย", 1, 4), ("S2", "คณิต", 2, 0), ("S3", "ภาษาไทย", 2, 0), ("S4", "โปรแกรม", 1, 3), ("S5", "เว็บ", 2, 4), ("S6", "อังกฤษ", 2, 0)]
    ts = []
    k = 0
    for d in ["Mon", "Tue", "Wed", "Thu", "Fri"]:
        for p in range(1, 13):
            k += 1
            ts.append([k, d, p, f"{7 + p:02d}:00", f"{8 + p:02d}:00"])
    files = [("subject.csv", _csv(["subject_id", "subject_name", "theory", "practice", "credit"], [[s[0], s[1], s[2], s[3], 3] for s in subj])),
             ("teacher.csv", _csv(["teacher_id", "teacher_name"], [[f"T{i}", f"ครู{i}"] for i in range(1, 5)])),
             ("room.csv", _csv(["room_id", "room_name"], [[f"R{i}", f"ห้อง {i}"] for i in range(1, 5)])),
             ("student_group.csv", _csv(["group_id", "group_name", "student_count"], [["G1", "กลุ่ม 1", 25], ["G2", "กลุ่ม 2", 25]])),
             ("teach.csv", _csv(["teacher_id", "subject_id"], [[f"T{1 + i % 4}", s[0]] for i, s in enumerate(subj)] + [[f"T{1 + (i + 1) % 4}", s[0]] for i, s in enumerate(subj)])),
             ("timeslot.csv", _csv(["timeslot_id", "day", "period", "start", "end"], ts)),
             ("register.csv", _csv(["group_id", "subject_id"], [[g, s[0]] for g in ("G1", "G2") for s in subj]))]
    if extra_cfg:
        files.append(("config.csv", _csv(["ตั้งค่า", "ค่า"], extra_cfg)))
    return files


def _solve(prob, seconds=8):
    r = solve_cpsat(prob, 3, seconds)
    return r, verify(prob, r.placements)


def _pieces(prob, r):
    by = defaultdict(list)
    for p in r.placements:
        by[p.course_id].append((p.day, p.start, p.length))
    return by


def test_importer_turns_it_on_and_lists_the_long_subjects():
    prob, issues = loader.auto_load(_files())
    assert prob.source_format == "official" and prob.config.lunch_join is True
    assert prob.config.sources["lunch"] == "นโยบายของระบบ"
    pairs = lunch_pairs(prob)
    assert {prob.courses[c].periods for c in pairs} == {5, 6} and lunch_bounds(prob.config) == [(3, 5)]
    assert any("คร่อมพักเที่ยง" in str(i) for i in issues)   # the block note tells the person what will happen


def test_five_and_six_period_subjects_sit_on_one_day_around_lunch():
    prob, _ = loader.auto_load(_files())
    pairs = lunch_pairs(prob)
    assert pairs
    r, v = _solve(prob)
    assert not r.unplaced and v["conflicts"] == 0 and v["unplaced_courses"] == 0
    by = _pieces(prob, r)
    for cid in pairs:
        assert len(by[cid]) == 2 and is_lunch_straddle(prob.config, by[cid]), (cid, by[cid])
    # the same subject never appears on two different days
    assert all(len({d for d, _s, _l in by[c]}) == 1 for c in pairs)
    item = next(x for x in rubric.evaluate(prob, r.placements, v, {}) if x["n"] == 11)
    assert item["status"] == "ok" and "คร่อมพักเที่ยง" in item["detail"]
    assert soft_cost(prob, r.placements)["apart"] == 0


def test_switched_off_the_old_behaviour_returns():
    prob, _ = loader.auto_load(_files([["คร่อมพักเที่ยง", "ไม่"]]))
    assert prob.config.lunch_join is False and prob.config.sources["lunch"].startswith("ไฟล์ตั้งค่า")
    assert lunch_pairs(prob) == set()
    r, v = _solve(prob, 5)
    assert not r.unplaced and v["conflicts"] == 0


def test_setting_survives_serialisation():
    prob, _ = loader.auto_load(_files())
    again = Problem.from_dict(prob.to_dict())
    assert again.config.lunch_join is True
    prob.config.lunch_join = False
    assert Problem.from_dict(prob.to_dict()).config.lunch_join is False
    assert Problem.from_dict({"config": {}}).config.lunch_join is False   # a state saved before this setting existed keeps its old behaviour


def test_a_pair_that_cannot_join_falls_back_to_two_days_not_to_unplaced_periods():
    # the teacher of the 5-period subject can only teach in period 1-4 of every day: the afternoon half has nowhere to go
    prob, _ = loader.auto_load(_files())
    for c in prob.courses.values():
        if c.code == "S1":
            for tid in (c.candidates or [c.teacher_id]):
                t = prob.teachers[tid]
                t.unavailable |= {(d, p) for d in range(5) for p in range(5, 12)}
    r, v = _solve(prob)
    placed = sum(p.length for p in r.placements)
    assert v["conflicts"] == 0 and placed == sum(c.periods for c in prob.courses.values())


def test_settings_api_round_trip():
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app, raise_server_exceptions=False)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    files = [("files", (n, d, "text/csv")) for n, d in official.sample_files()]
    r = c.post("/api/auto/import", files=files, data={"start": "false"}, headers={"X-College-New": "lunch-" + os.urandom(3).hex()})
    assert r.status_code == 200, r.text
    h = {"X-College": r.headers["x-college"]}
    get = lambda: c.get("/api/prep", headers=h).json()["settings"]
    assert get()["lunch"] is True
    assert c.put("/api/settings", headers=h, json={"lunch": "off"}).status_code == 200
    assert get()["lunch"] is False and "ไฟล์ตั้งค่า" in get()["sources"]["lunch"]
    assert c.put("/api/settings", headers=h, json={"lunch": "default"}).status_code == 200
    assert get()["lunch"] is True


def test_a_teacher_who_must_teach_every_day_keeps_the_two_pieces_apart():
    prob, _ = loader.auto_load(_files())
    before = lunch_pairs(prob)
    c = next(prob.courses[i] for i in sorted(before))
    for tid in {c.teacher_id, *(c.candidates or [])}:
        if tid in prob.teachers:
            prob.teachers[tid].every_day = True
    assert c.id not in lunch_pairs(prob)
