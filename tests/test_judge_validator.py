"""The in-site copy of the judges' validator must reach the same verdicts as the real one (https://aitimetablevalidatorbytarn.vercel.app/).

Reference verdicts were taken from the real validator on the same files:
  judges_out_validator_pass.csv     -> 18 pass, 0 fail, 2 "ตรวจไม่ได้" (Hard 9, Hard 10)
  judges_out_submitted_6col.csv     -> the file that was actually submitted: fails Hard 1, 2, 3, 5, 6 (and Special 3, practice on Monday)
"""
import glob
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app import judge_validator as jv  # noqa: E402

FIX = os.path.join(os.path.dirname(__file__), "fixtures")
FILES = [(os.path.basename(f), open(f, "rb").read()) for f in sorted(glob.glob(os.path.join(FIX, "judges_ds", "*.csv")))]
FRI_PM = {("FRI", p) for p in range(6, 13)}


def special_set():
    """The four lottery rows of that round, in the output file's spelling."""
    return [{"kind": "teacher", "label": "T05 ห้ามสอนศุกร์ตั้งแต่ 13.00 น.", "teacher": "T05", "slots": {("FRI", p) for p in range(6, 13)}},
            {"kind": "room", "label": "ห้ามใช้ห้อง R422", "room": "R422", "slots": {(d, p) for d in ("MON", "TUE", "WED", "THU", "FRI") for p in range(1, 13)}},
            {"kind": "practice", "label": "วิชาปฏิบัติ 1-4 วันจันทร์ไม่เกิน 1 วิชาต่อกลุ่ม", "limit": 1, "days": {"MON"}, "hours": (1, 4)},
            {"kind": "teacher", "label": "TX06 ห้ามสอนพฤหัสคาบ 1-2", "teacher": "TX06", "slots": {("THU", 1), ("THU", 2)}}]


def verdicts(name, specials=None):
    r = jv.check(FILES, open(os.path.join(FIX, name), "rb").read(), specials)
    return {i["n"]: i["status"] for i in r["items"]}, r


def test_file_the_real_validator_passes_passes_here_too():
    st, r = verdicts("judges_out_validator_pass.csv", special_set())
    assert [n for n, s in st.items() if s == "violate"] == [], r["items"]
    assert sum(1 for s in st.values() if s == "ok") == 18 and sum(1 for s in st.values() if s == "na") == 2
    assert not r["errors"]


def test_file_that_was_submitted_fails_the_same_rows_as_the_real_validator():
    st, r = verdicts("judges_out_submitted_6col.csv", special_set())
    bad = {i["text"].split()[0] + " " + i["text"].split()[1] for i in r["items"] if i["status"] == "violate"}
    assert {"Hard 1", "Hard 2", "Hard 3", "Hard 5", "Hard 6"} <= bad, bad
    assert any("Special" in i["text"] and "วิชาปฏิบัติ" in i["text"] and i["status"] == "violate" for i in r["items"])
    assert any(e[0] == "HOURS_EXCESS" for e in r["errors"])


def test_hard_9_and_10_are_never_counted_as_passed_without_data():
    st, r = verdicts("judges_out_validator_pass.csv")
    texts = {i["n"]: i for i in r["items"]}
    assert all(i["status"] == "na" for i in r["items"] if i["text"].startswith(("Hard 9", "Hard 10")))
    assert not any(i["status"] == "ok" and i["text"].startswith("Hard 10") for i in texts.values())


def test_seven_column_output_is_a_format_failure_and_nothing_else_is_claimed():
    out = open(os.path.join(FIX, "judges_out_validator_pass.csv"), "rb").read().decode().splitlines()
    wrong = "\n".join(l + (",TS" if i else ",timeslot_id") for i, l in enumerate(out)).encode()
    r = jv.check(FILES, wrong)
    st = {i["n"]: i["status"] for i in r["items"]}
    assert st[1] == "violate" and all(s == "na" for n, s in st.items() if n >= 3), st


def test_a_joint_class_written_twice_is_hours_excess_and_clashes():
    lines = open(os.path.join(FIX, "judges_out_validator_pass.csv"), "rb").read().decode().splitlines()
    g, rest = [l for l in lines[1:] if l.startswith("G02,")], lines[1:]
    twin = [l.replace("G02,", "G03,", 1) for l in g]    # the second group of the pair also gets the class
    r = jv.check(FILES, ("\n".join([lines[0]] + rest + twin) + "\n").encode())
    codes = {e[0] for e in r["errors"]}
    assert {"HOURS_EXCESS", "TEACHER_COLLISION", "ROOM_COLLISION", "GROUP_COLLISION"} <= codes, codes


def test_pair_groups_reads_sections_two_at_a_time():
    assert jv.pair_groups({"A": "สทส.1/1", "B": "สทส.1/2", "C": "สทส.2/1", "D": "สทส.2/2", "E": "อื่นๆ"}) == [("A", "B"), ("C", "D")]


def test_specials_come_from_the_conditions_the_administrator_gave():
    from app import conditions, loader
    prob, _ = loader.auto_load(FILES)
    conds = []
    for a in [{"action": "room_unavailable", "room": "R422", "slots": "จ;อ;พ;พฤ;ศ"},
              {"action": "teacher_unavailable", "teacher": "TX06", "days": ["พฤหัสบดี"], "from": 1, "to": 2},
              {"action": "group_practice_limit", "day": "จันทร์", "limit": 1}]:
        clean, err = conditions.validate(prob, a)
        assert clean, err
        conditions.apply_conditions(prob, [clean], conds)
    sp = jv.specials_from_conditions(prob, conds)
    assert {s["kind"] for s in sp} == {"room", "teacher", "practice"}
    assert next(s for s in sp if s["kind"] == "teacher")["slots"] == {("THU", 1), ("THU", 2)}


def _rows(*rows):
    return [dict(zip(jv.HEADER, r)) for r in rows]


def test_forbid_pin_and_teacher_max_are_checked_on_the_output():
    O = _rows(("G01", "MON", "2", "S1", "T1", "R1"), ("G01", "MON", "3", "S1", "T1", "R1"), ("G01", "TUE", "1", "S2", "T1", "R1"))
    assert jv._forbid_hits({"items": [{"subject": "S1", "groups": {"G01"}, "slots": {("MON", 3)}}]}, O)
    assert not jv._forbid_hits({"items": [{"subject": "S1", "groups": {"G01"}, "slots": {("FRI", 3)}}]}, O)
    assert not jv._forbid_hits({"items": [{"subject": "S1", "groups": {"G09"}, "slots": {("MON", 3)}}]}, O)   # another group's S1
    assert not jv._pin_hits({"items": [{"subject": "S2", "groups": {"G01"}, "slot": ("TUE", 1)}]}, O)
    assert jv._pin_hits({"items": [{"subject": "S2", "groups": {"G01"}, "slot": ("FRI", 1)}]}, O)
    assert jv._tmax_hits({"teacher": "T1", "per": "day", "value": 1}, O)          # two periods on Monday
    assert not jv._tmax_hits({"teacher": "T1", "per": "day", "value": 2}, O)
    assert jv._tmax_hits({"teacher": "T1", "per": "week", "value": 2}, O) and not jv._tmax_hits({"teacher": "T1", "per": "week", "value": 3}, O)


def test_more_kinds_of_special_come_from_conditions():
    from app import conditions, loader
    prob, _ = loader.auto_load(FILES)
    g1 = next(c for c in prob.courses.values() if c.group_id == "G01")
    conds = []
    for a in [{"action": "subject_forbid", "subject": g1.subject, "group": "G01", "slots": "ศ"},
              {"action": "subject_pin", "subject": g1.subject, "group": "G01", "day": "อังคาร", "period": 1},
              {"action": "teacher_max_per_day", "teacher": "T04", "value": 3},
              {"action": "group_unavailable", "group": "G01", "slots": "พ"}]:
        clean, err = conditions.validate(prob, a)
        assert clean, err
        conditions.apply_conditions(prob, [clean], conds)
    kinds = [s["kind"] for s in jv.specials_from_conditions(prob, conds)]
    assert {"forbid", "pin", "tmax", "group"} <= set(kinds), kinds
    assert next(s for s in jv.specials_from_conditions(prob, conds) if s["kind"] == "pin")["items"][0]["slot"] == ("TUE", 1)
