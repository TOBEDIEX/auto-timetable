"""The whole demo with nobody clicking: upload -> clean pass -> timetable -> the competition's wishes typed in Thai -> confirm ->
regenerate keeping the old timetable -> every export. Anything that would need a person to answer is a failure here."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
sys.path.insert(0, os.path.dirname(__file__))
import pytest  # noqa: E402

import demo_e2e  # noqa: E402


@pytest.mark.parametrize("name", ["sample", "fixture", "paper"])
def test_the_demo_runs_without_a_person(name):
    demo_e2e.secs = 6
    assert demo_e2e.run(name) == []


def test_a_wish_for_no_late_classes_still_wins_from_any_starting_timetable():
    """Merging the unavoidable late tails into one day costs a few moved blocks; the wish must outweigh that for every start."""
    from app import archives, conditions
    from app.agent import run_agent
    from app.loader import auto_load
    path = os.path.join(os.path.dirname(__file__), "fixtures", "official_dataset.rar")
    fx = archives.expand([("x.rar", open(path, "rb").read())])[0]
    for seed in (1, 2, 5, 9):
        prob = auto_load(fx)[0]
        for c in prob.courses.values():   # the wish is about late classes, not about the block policy: keep the 4-period blocks this expectation was measured with
            c.block = min(c.block, 4)
        first = run_agent(prob, "cpsat", seed, 6, quick=True)
        conditions.apply_conditions(prob, [{"action": "soft_end", "time": "17:00"}], [])
        late = lambda r: len({(prob.courses[p.course_id].group_id, p.day) for p in r.placements if p.start + p.length > 9})
        after = run_agent(prob, "cpsat", 42, 8, keep=list(first.placements))
        assert after.verification["ok"] and late(after) <= late(first) and late(after) == 2, (seed, late(first), late(after))


def test_the_advisor_rule_can_be_typed_without_an_llm():
    from test_joint_paper import paper_files
    from app import rules_th
    from app.loader import auto_load
    prob = auto_load(paper_files())[0]
    acts, _need, _sk = rules_th.parse_ex(prob, "วิชาลูกเสือ ครูผู้สอนต้องเป็นครูที่ปรึกษาของห้องนั้นเท่านั้น")
    assert [a["action"] for a in acts] == ["subject_advisor_only"]
