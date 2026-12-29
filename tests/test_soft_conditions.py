"""Wishes ("ถ้าเป็นไปได้"): honoured when possible, never at the price of an unplaced class, and a regenerate that keeps the old
timetable (stable) must still move blocks for them."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app import conditions  # noqa: E402
from app.agent import run_agent  # noqa: E402
from app.loader import auto_load  # noqa: E402
from test_joint_paper import paper_files  # noqa: E402


@pytest.fixture
def prob():
    return auto_load(paper_files())[0]


def _hits(prob, run, tid):
    t = prob.teachers[tid]
    return sum(1 for p in run.placements if prob.courses[p.course_id].teacher_id == tid
               for i in range(p.length) if (p.day, p.start + i) in t.avoid)


def _apply(prob, action):
    recs, skipped = conditions.apply_conditions(prob, [action], [])
    assert recs, skipped
    return recs[0]


def test_avoid_validates_and_reverts(prob):
    a, err = conditions.validate(prob, {"action": "teacher_avoid", "teacher": "ครูวิไล", "days": ["อังคาร"], "from": 1, "to": 4})
    assert a and a["soft"] and "ถ้าเป็นไปได้" in a["text"], err
    rec = _apply(prob, a)
    assert len(prob.teachers["T03"].avoid) == 4
    conditions.revert_condition(prob, rec)
    assert not prob.teachers["T03"].avoid


def test_the_inconvenient_times_column_is_a_wish_not_a_closed_time(prob):
    t = prob.teachers["T02"]            # เวลาไม่สะดวก จ.1-4;ศ.6-9 in the file
    assert len(t.avoid) == 8 and not t.unavailable
    # asking for the same times again adds nothing (they are already wished)
    recs, skipped = conditions.apply_conditions(prob, [{"action": "teacher_avoid", "teacher": "T02", "days": ["จันทร์"], "from": 1, "to": 4}], [])
    assert not recs and skipped


def test_avoid_survives_a_save_and_load(prob):
    _apply(prob, {"action": "teacher_avoid", "teacher": "T03", "days": ["อังคาร"], "from": 1, "to": 4})
    from app.model import Problem
    assert Problem.from_dict(prob.to_dict()).teachers["T03"].avoid == prob.teachers["T03"].avoid


def test_wish_moves_blocks_through_the_stable_path_and_places_everything(prob):
    first = run_agent(prob, "cpsat", 7, 8, deterministic=True)
    # ask to avoid exactly the times where T03 teaches now: a wish that needs real moves
    mine = [(p.day, p.start + i) for p in first.placements if prob.courses[p.course_id].teacher_id == "T03" for i in range(p.length)]
    assert mine
    prob.teachers["T03"].avoid |= set(mine[: len(mine) // 2])
    before = _hits(prob, first, "T03")
    assert before > 0
    second = run_agent(prob, "cpsat", 7, 10, deterministic=True, keep=list(first.placements))
    assert second.verification["ok"] and second.metrics["placed_periods"] == first.metrics["placed_periods"] == 102
    assert _hits(prob, second, "T03") < before            # stable path moved blocks for the wish
    moved = sum(1 for p in second.placements if (p.course_id, p.index, p.day, p.start) not in {(q.course_id, q.index, q.day, q.start) for q in first.placements})
    assert 0 < moved < 40                                  # ...but only some of them (the rest stayed)


def test_wish_never_beats_a_hard_rule(prob):
    """Avoiding EVERY slot of a teacher is only a wish: everything is still placed and verified."""
    every = {(d, p) for d in range(prob.config.days) for p in range(prob.config.periods) if not prob.config.is_break(p)}
    prob.teachers["T05"].avoid |= every
    r = run_agent(prob, "cpsat", 7, 8, deterministic=True)
    assert r.verification["ok"] and r.metrics["placed_periods"] == 102
    assert not any("avoid" in str(c.get("id", c.get("key", ""))) for c in r.verification["checks"])   # soft results are not hard checks


def test_no_wish_no_new_terms(prob):
    """With no wish set the model gets no extra variables or terms (small/medium/fixture hashes were identical before and after)."""
    from app.solvers import cpsat
    from app.solvers.common import build_options
    units = prob.units()
    base = cpsat._build(prob, units, build_options(prob, units), cpsat.DEFAULT_WEIGHTS, True)
    n0 = len(base.penalties)
    prob.teachers["T02"].avoid |= {(1, 1), (1, 2), (2, 1)}
    assert len(cpsat._build(prob, units, build_options(prob, units), cpsat.DEFAULT_WEIGHTS, True).penalties) > n0


# ---------------------------------------------------------------- soft_end ("ไม่เกิน 17:00 ถ้าเป็นไปได้")
def _fixture_problem():
    from app import archives
    path = os.path.join(os.path.dirname(__file__), "fixtures", "official_dataset.rar")
    prob = auto_load(archives.expand([("x.rar", open(path, "rb").read())])[0])[0]
    for c in prob.courses.values():   # these tests are about late classes: keep the 4-period blocks their numbers were measured with
        c.block = min(c.block, 4)
    return prob


def _late_days(prob, run, end=9):
    return len({(prob.courses[p.course_id].group_id, p.day) for p in run.placements if p.start + p.length > end})


def test_soft_end_validates_reverts_and_roundtrips(prob):
    a, err = conditions.validate(prob, {"action": "soft_end", "time": "17.00 น."})
    assert a and a["period"] == 10 and a["soft"], err
    rec = _apply(prob, a)
    assert prob.config.soft_end == 9
    from app.model import Problem
    assert Problem.from_dict(prob.to_dict()).config.soft_end == 9
    conditions.revert_condition(prob, rec)
    assert prob.config.soft_end is None
    assert conditions.validate(prob, {"action": "soft_end", "time": "ตอนเย็น"})[0] is None


def test_soft_end_gathers_the_unavoidable_late_classes_into_the_fewest_days_also_when_stable():
    prob = _fixture_problem()
    first = run_agent(prob, "cpsat", 7, 8, deterministic=True)
    assert _late_days(prob, first) == 3                       # nothing asked yet: the late tails are spread over 3 days (a 5-period subject is 3+2, never 4+1)
    _apply(prob, {"action": "soft_end", "time": "17:00"})
    direct = run_agent(prob, "cpsat", 7, 8, deterministic=True)
    stable = run_agent(prob, "cpsat", 7, 10, deterministic=True, keep=list(first.placements))
    for r in (direct, stable):
        assert r.verification["ok"] and r.metrics["placed_periods"] == 42
        assert _late_days(prob, r) == 2                       # the proven minimum with 3+2 sessions (rubric #9 says "ขั้นต่ำที่เลี่ยงไม่ได้")


# ---------------------------------------------------------------- assignment-level wishes (even hours, one teacher per subject)
def _loads(prob, run):
    from collections import defaultdict
    load = defaultdict(int)
    for p in run.placements:
        load[prob.courses[p.course_id].teacher_id] += p.length
    return load


def _multi_teacher_subjects(prob):
    from collections import defaultdict
    by = defaultdict(set)
    for c in prob.courses.values():
        by[c.code or c.subject].add(c.teacher_id)
    return {k for k, v in by.items() if len(v) > 1}


def test_even_hours_wish_evens_the_department_but_the_head_cap_still_wins(prob):
    first = run_agent(prob, "cpsat", 7, 8, deterministic=True)
    dept = ("T01", "T02", "T03")
    spread = lambda r: max(_loads(prob, r)[t] for t in dept) - min(_loads(prob, r)[t] for t in dept)
    a, err = conditions.validate(prob, {"action": "teachers_even", "who": {"dept": "คอมพิวเตอร์"}})
    assert a and a["soft"] and a["teachers"] == list(dept), err
    _apply(prob, a)
    second = run_agent(prob, "cpsat", 7, 8, deterministic=True, keep=list(first.placements))
    assert second.verification["ok"] and second.metrics["placed_periods"] == 102
    assert spread(second) <= spread(first)
    assert spread(second) <= 6                              # 84 periods among three: 24 (head cap) + 30 + 30 is the best possible
    assert _loads(prob, second)["T01"] <= 24                # the head's maximum (a rule) is never given up for a wish


def test_one_teacher_per_subject_wish_reduces_split_subjects_without_breaking_rules(prob):
    first = run_agent(prob, "cpsat", 7, 8, deterministic=True)
    before = _multi_teacher_subjects(prob)
    a, err = conditions.validate(prob, {"action": "subject_same_teacher"})
    assert a and a["soft"], err
    _apply(prob, a)
    second = run_agent(prob, "cpsat", 7, 8, deterministic=True, keep=list(first.placements))
    after = _multi_teacher_subjects(prob)
    assert second.verification["ok"] and second.metrics["placed_periods"] == 102
    assert len(after) < len(before)
    assert "S11" in after                                   # joint scouts need different teachers: a hard rule beats the wish
    assert _loads(prob, second)["T01"] <= 24


def test_soft_kinds_do_not_flag_wrong_when_nothing_to_do(prob):
    assert conditions.validate(prob, {"action": "teachers_even", "teacher": "T01"})[0] is None      # one teacher is nothing to even out
    one = _fixture_problem()
    assert conditions.validate(one, {"action": "subject_same_teacher"})[0] is None                  # one group: no subject is split


# ---------------------------------------------------------------- the chat layer (rules parser = offline reader and second opinion)
def _rules(prob, text):
    from app import rules_th
    acts, need, _sk = rules_th.parse_ex(prob, text)
    return acts, need


def test_sheet_sentences_become_wishes_not_rules(prob):
    a, _ = _rules(prob, "ถ้าเป็นไปได้ นักเรียนไม่ควรเรียนเกิน 17.00 น.")
    assert [(x["action"], x["time"]) for x in a] == [("soft_end", "17:00")]
    a, _ = _rules(prob, "ถ้าเป็นไปได้ ครูเมธาต้องการเวลาว่าง วันจันทร์ 08.00-12.00 น. และวันศุกร์ 13.00-16.00 น.")
    assert [x["action"] for x in a] == ["teacher_avoid", "teacher_avoid"] and {x["teacher"] for x in a} == {"T02"}
    a, _ = _rules(prob, "ถ้าเป็นไปได้ ครูประจำ ควรเฉลี่ยจำนวนชั่วโมงสอนให้ใกล้เคียงกัน")
    assert a == [{"action": "teachers_even", "who": {"role": "ครูประจำ"}}]
    a, _ = _rules(prob, "ถ้าเป็นไปได้ ในการเรียนแต่ละวิชา ควรเป็นผู้สอนคนเดียวกัน")
    assert [x["action"] for x in a] == ["subject_same_teacher"]


def test_strict_wording_stays_strict(prob):
    a, _ = _rules(prob, "ครูเมธาไม่ว่างวันจันทร์ 08.00-12.00 น.")
    assert [x["action"] for x in a] == ["teacher_unavailable"]
    a, _ = _rules(prob, "ปิดคาบหลัง 17:00 ทุกกลุ่ม")
    assert [x["action"] for x in a] == ["block_time"]


def test_wish_sentences_reach_the_data_through_the_chat_path_and_never_ask_a_hard_warning(prob):
    from app import assistant
    ok, rej = assistant._validate_all(prob, _rules(prob, "ถ้าเป็นไปได้ ครูเมธาต้องการเวลาว่าง วันจันทร์ 08.00-12.00 น.")[0])
    assert ok and not rej and all(x["soft"] for x in ok)
    assistant._feasibility_warn(prob, ok)
    assert not any(x.get("warn") for x in ok)              # a wish can never be declared impossible
    # a strict action chosen for wish wording is flagged and points at the wish wording
    hard = [{"action": "teacher_unavailable", "teacher": "ครูเมธา", "days": ["จันทร์"], "from": 1, "to": 4}]
    ok2, rej2 = assistant._validate_all(prob, hard)
    kept = assistant._semantic_guard(prob, ok2, rej2, "ถ้าเป็นไปได้ ครูเมธาต้องการเวลาว่าง")
    assert kept and "ถ้าเป็นไปได้" in kept[0]["warn"] and "ความต้องการ" in kept[0]["warn"]
    soft_kept = assistant._semantic_guard(prob, ok, [], "ถ้าเป็นไปได้ ครูเมธาต้องการเวลาว่าง")
    assert not any(x.get("warn") for x in soft_kept)       # the wish kind matches the wish wording: no warning


def test_wish_through_the_api_apply_then_stable_regenerate():
    """The route the page uses: confirm the condition, then regenerate with stable=true. Blocks move for the wish,
    most stay, nothing becomes a hard failure and no wish shows up among the hard checks."""
    import tempfile
    import time
    os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())
    from fastapi.testclient import TestClient

    from app.main import S, app

    def wait(c, jid):
        for _ in range(120):
            j = c.get(f"/api/jobs/{jid}").json()
            if j["status"] != "running":
                return j
            time.sleep(0.5)
        raise AssertionError("job did not finish")

    c = TestClient(app)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    assert wait(c, c.get("/api/auto/sample/small").json()["job_id"])["status"] == "done"
    run = S.current_run()
    # the teacher with the most periods asks to avoid the first two periods of every day: real blocks sit there now
    load = {}
    for pl in run.placements:
        load[S.problem.courses[pl.course_id].teacher_id] = load.get(S.problem.courses[pl.course_id].teacher_id, 0) + pl.length
    tid = max(load, key=load.get)
    def hits():
        t = S.problem.teachers[tid]
        return sum(1 for pl in S.current_run().placements if S.problem.courses[pl.course_id].teacher_id == tid for i in range(pl.length) if (pl.day, pl.start + i) in t.avoid)
    act = {"action": "teacher_avoid", "teacher": tid, "days": ["ทุกวัน"], "from": 1, "to": 3}
    ap = c.post("/api/assistant/apply", json={"actions": [act]}).json()
    assert len(ap["applied"]) == 1 and "ถ้าเป็นไปได้" in ap["applied"][0]
    before = hits()
    assert before > 0, "the test needs a block in the avoided times"
    j = wait(c, c.post("/api/generate", json={"method": "cpsat", "seed": 42, "time_limit": 8, "quality": "normal", "stable": True}).json()["job_id"])
    assert j["status"] == "done" and j["changes"]["moved"] > 0                       # the old timetable was NOT simply kept
    assert j["changes"]["moved"] <= 0.5 * j["changes"]["total"]
    assert hits() < before
    rep = c.get("/api/report").json()
    assert rep["verification"]["conflicts"] == 0 and rep["verification"]["ok"]
    assert not any("avoid" in x["key"] or "wish" in x["key"] for x in rep["verification"]["checks"])
    item14 = next(i for i in rep["rubric"]["items"] if i["n"] == 14)
    assert "ครู" in item14["detail"]


def test_a_room_kind_written_loosely_snaps_to_the_kind_the_data_has(prob):
    a, _ = conditions.validate(prob, {"action": "subject_type", "subject": "วิชาการเขียนโปรแกรมคอมพิวเตอร์", "room_type": "คอมพิวเตอร์"})
    assert a["room_type"] == "ห้องคอมพิวเตอร์" and "ยังไม่มีห้องชนิดนี้" not in a["text"]
    a, _ = conditions.validate(prob, {"action": "subject_type", "subject": "วิชาภาษาไทย", "room_type": "ห้องแล็บเคมี"})
    assert a["room_type"] == "ห้องแล็บเคมี" and "ยังไม่มีห้องชนิดนี้" in a["text"]     # a really new kind stays new (and says so)


def test_a_wish_forces_cp_sat_like_a_joint_class():
    prob = _fixture_problem()           # no joint class here: the wish alone is the reason
    prob.config.soft_end = 9
    r = run_agent(prob, "greedy", 7, 4, deterministic=True)
    assert r.method == "cpsat" and any("ถ้าเป็นไปได้" in x["text"] for x in r.trace)


def test_clock_words_are_read_not_guessed(prob):
    cfg = prob.config
    assert conditions._period_at_or_after(cfg, "5 โมงเย็น") == 9 and conditions._period_at_or_after(cfg, "17.00 น.") == 9
    assert conditions._period_at_or_after(cfg, "5") is None or conditions._period_at_or_after(cfg, "5") >= 5   # never period 0 for a stray digit


def test_a_slow_machine_does_not_leave_the_choice_of_teachers_half_made(prob, monkeypatch):
    """The first try is cut off at once, as on a busy computer: the choice goes on instead of loading one teacher with more than fits."""
    from ortools.sat.python import cp_model
    from app.assign import assign_teachers
    a, _ = conditions.validate(prob, {"action": "subject_same_teacher"})
    run_agent(prob, "cpsat", 7, 8, deterministic=True)
    _apply(prob, a)
    real, calls = cp_model.CpSolver.solve, []

    def slow(self, model, *args):
        calls.append(self.parameters.max_time_in_seconds)
        if len(calls) == 1:
            self.parameters.max_time_in_seconds = 1e-6
        return real(self, model, *args)
    monkeypatch.setattr(cp_model.CpSolver, "solve", slow)
    st = assign_teachers(prob, seed=7, time_limit=3, deterministic=True)
    assert len(calls) == 2 and not st["overloaded"], (calls, st)
