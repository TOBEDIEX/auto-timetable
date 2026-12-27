"""The stop-when-nothing-gets-better rule for the tidying-up phase."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from app.solvers.stall import Stall


def test_nothing_is_stopped_before_there_is_an_answer():
    assert not Stall(None).due(0, 1000)


def test_stops_only_after_a_long_quiet_that_is_also_a_large_share_of_the_search():
    s = Stall(None, quiet=15, share=0.5)
    s.last = 5.0
    assert not s.due(0, 19)          # 14 s quiet
    assert s.due(0, 21)              # 16 s quiet, more than half of 21
    s.last = 40.0
    assert not s.due(0, 60)          # 20 s quiet, but less than half of 60
    assert s.due(0, 81)


def test_a_cap_applies_once_there_is_an_answer():
    s = Stall(None, quiet=3, share=0, cap=5)
    s.last = 4.9
    assert s.due(0, 5) and not s.due(0, 4.95)


def test_can_be_switched_off(monkeypatch):
    monkeypatch.setenv("TT_STALL", "0")
    assert not Stall(None).enabled
