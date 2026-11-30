"""The file check says it when two periods of a day overlap in time, or a day/period is listed twice (and the first row counts)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from app import filecheck, loader

D = os.path.join(os.path.dirname(os.path.dirname(__file__)), "docs", "demo-data", "paper_set")


def _files(**changes):
    out = {f: open(os.path.join(D, f), "rb").read() for f in sorted(os.listdir(D))}
    for name, fn in changes.items():
        out[name + ".csv"] = fn(out[name + ".csv"].decode()).encode()
    return list(out.items())


def _codes(files):
    prob, _ = loader.auto_load(files)
    return {f.get("code"): f for f in filecheck.crosscheck(files, prob)}, prob


def test_clean_set_has_no_timeslot_finding():
    codes, _ = _codes(_files())
    assert "timeslot_overlap" not in codes and "timeslot_dup" not in codes


def test_overlapping_period_times_are_named_with_the_day_and_period():
    codes, _ = _codes(_files(timeslot=lambda t: t.replace("2,Mon,2,09:00,10:00", "2,Mon,2,08:30,10:00")))
    f = codes["timeslot_overlap"]
    assert "Mon คาบ 1" in f["message"] and "ซ้อนกับคาบ 2" in f["message"] and f["tier"] == "minor"


def test_duplicate_period_keeps_the_first_row():
    codes, prob = _codes(_files(timeslot=lambda t: t + "61,Mon,1,08:00,09:00\n"))
    assert "timeslot_dup" in codes
    assert prob.config.timeslot_ids["0,0"] == "1"     # not "61": the first row counts, as the message says
