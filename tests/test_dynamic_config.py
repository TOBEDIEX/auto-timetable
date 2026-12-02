"""Nothing about the grid is fixed in the code: break periods, the per-day cap of a class, the longest block and a teacher's
daily cap come from the files when they say so (file column > settings table > the document's default). Complete data
passes with no notice at all; a contradiction or an impossible value is said exactly once."""
import csv
import io
import os
import sys
import tempfile

os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import archives, filecheck, loader, official  # noqa: E402
from app.agent import run_agent  # noqa: E402
from app.main import _fix_groups, app  # noqa: E402
from test_joint_paper import paper_files  # noqa: E402


def _rows(data):
    return list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))


def _csv(rows):
    b = io.StringIO()
    csv.writer(b, lineterminator="\n").writerows(rows)
    return b.getvalue().encode("utf-8")


def _with(files, name, fn=None, add=None):
    """The official sample with one file changed (fn(rows) -> rows) or one file added."""
    d = dict(files)
    if fn:
        d[name] = _csv(fn(_rows(d[name])))
    if add:
        d[add[0]] = add[1]
    return list(d.items())


def _load(files):
    prob, issues = loader.auto_load(files)
    return prob, issues


def _counted(issues):
    return [(g["kind"], g["examples"][0]) for g in _fix_groups(issues)["groups"]]


def _settings(*pairs):
    return ("config.csv", _csv([["key", "value"], *pairs]))


BASE = official.sample_files()


# ---------------------------------------------------------------- a clean pass
def _fixture():
    return archives.expand([("x.rar", open(os.path.join(os.path.dirname(__file__), "fixtures", "official_dataset.rar"), "rb").read())])[0]


@pytest.mark.parametrize("which", ["sample", "fixture", "paper"])
def test_complete_files_pass_clean_through_the_real_route(which):
    files = {"sample": official.sample_files, "fixture": _fixture, "paper": paper_files}[which]()
    c = TestClient(app)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    r = c.post("/api/auto/import", files=[("files", (n, d, "text/csv")) for n, d in files], data={"start": "false"}).json()
    assert r["fixes"]["total"] == 0 and r["clean"] is True and r["gate"]["tier"] == "ok" and not r["stopped"] and not r["needs_ack"]
    kinds = {i["kind"] for i in r["fixes"]["info"]}
    assert {"grid", "break", "group_cap", "block"} <= kinds      # what was read / defaulted is shown, not hidden
    assert c.get("/api/prep").json()["clean"] is True


def test_the_advisor_column_may_hold_teacher_ids():
    prob, issues = _load(BASE)
    assert all(g.advisors == ["T01"] for g in prob.groups.values())
    assert not any("จับคู่ไม่ได้" in i.message for i in issues)


def test_a_repeated_identical_row_is_not_a_repair_but_a_different_one_is():
    same = _with(BASE, "room.csv", lambda r: r + [r[1]])
    assert _counted(_load(same)[1]) == []
    diff = _with(BASE, "room.csv", lambda r: r + [[r[1][0], "ห้องอื่น"]])
    assert [k for k, _ in _counted(_load(diff)[1])] == ["dup_id"]


# ---------------------------------------------------------------- the three values come from the files
def test_documented_defaults_when_the_files_say_nothing():
    prob, issues = _load(BASE)
    assert (prob.config.break_after, prob.config.group_max_per_day, prob.config.max_block) == ([5], 10, 5)
    assert _counted(issues) == []


def test_settings_table_overrides_all_three_and_reaches_the_solver_and_the_verifier():
    files = _with(BASE, "", add=_settings(["คาบพัก", "6"], ["เพดานคาบต่อวัน", "8"], ["คาบติดกันสูงสุด", "3"]))
    prob, issues = _load(files)
    assert (prob.config.break_after, prob.config.group_max_per_day, prob.config.max_block) == ([6], 8, 3)
    assert _counted(issues) == []                                              # an explicit setting is never a "notice"
    assert all(c.block <= 3 for c in prob.courses.values()) and any(c.block == 3 for c in prob.courses.values())
    r = run_agent(prob, "cpsat", 3, 10, deterministic=True)
    assert r.verification["ok"]
    assert not any(pl for pl in r.placements for i in range(pl.length) if pl.start + i == 5)      # period 6 is the break now
    assert all(pl.length <= 3 for pl in r.placements)
    per = {}
    for pl in r.placements:
        k = (prob.courses[pl.course_id].group_id, pl.day)
        per[k] = per.get(k, 0) + pl.length
    assert max(per.values()) <= 8
    assert next(x for x in r.verification["checks"] if x["key"] == "group_day")["label"].startswith("กลุ่มเรียนไม่เกิน 8")


def test_the_settings_file_is_a_known_file_not_an_unknown_one():
    name, data = _settings(["คาบพัก", "5"])
    e = filecheck.check_files([(name, data)])[0]
    assert e["status"] == "ok" and "ตั้งค่า" in e["kind"]


def test_a_break_column_in_timeslot_csv_wins_over_the_default_and_a_disagreeing_settings_table_is_said():
    def mark(rows):
        h = rows[0] + ["ประเภท"]
        return [h] + [r + ["พัก" if r[2] == "6" else ""] for r in rows[1:]]
    only_col = _with(BASE, "timeslot.csv", mark)
    prob, issues = _load(only_col)
    assert prob.config.break_after == [6] and _counted(issues) == []
    both = _with(only_col, "", add=_settings(["คาบพัก", "5"]))
    prob, issues = _load(both)
    assert prob.config.break_after == [6]                                      # the file's own column is the more specific one
    c = _counted(issues)
    assert [k for k, _ in c] == ["setting_conflict"] and "timeslot.csv" in c[0][1] and "config.csv" in c[0][1]


def test_subject_block_column_and_teacher_daily_cap_column():
    def blocks(rows):
        h = rows[0] + ["คาบติดกัน"]
        return [h] + [r + ["2" if i == 0 else ""] for i, r in enumerate(rows[1:])]
    prob, issues = _load(_with(BASE, "subject.csv", blocks))
    first = _rows(dict(BASE)["subject.csv"])[1][0]
    assert all(c.block == 2 for c in prob.courses.values() if c.code == first) and _counted(issues) == []

    def cap(rows):
        h = rows[0] + ["ชั่วโมงสูงสุดต่อวัน"]
        return [h] + [r + ["2" if i == 0 else ""] for i, r in enumerate(rows[1:])]
    prob, issues = _load(_with(BASE, "teacher.csv", cap))
    tid = _rows(dict(BASE)["teacher.csv"])[1][0]
    assert prob.teachers[tid].max_per_day == 2 and _counted(issues) == []
    r = run_agent(prob, "cpsat", 3, 8, deterministic=True)
    load = {}
    for pl in r.placements:
        if prob.courses[pl.course_id].teacher_id == tid:
            load[pl.day] = load.get(pl.day, 0) + pl.length
    assert r.verification["ok"] and all(v <= 2 for v in load.values())


# ---------------------------------------------------------------- impossible or contradicting values: said once, with the fallback
@pytest.mark.parametrize("pairs,kind,fallback", [
    ([["เพดานคาบต่อวัน", "0"]], "setting_invalid", ("group_max_per_day", 10)),
    ([["เพดานคาบต่อวัน", "abc"]], "setting_invalid", ("group_max_per_day", 10)),
    ([["คาบพัก", "99"]], "setting_invalid", ("break_after", [5])),
    ([["คาบติดกันสูงสุด", "-2"]], "setting_invalid", ("max_block", 5)),
])
def test_an_invalid_setting_is_said_exactly_once_and_falls_back(pairs, kind, fallback):
    prob, issues = _load(_with(BASE, "", add=_settings(*pairs)))
    c = _counted(issues)
    assert [k for k, _ in c] == [kind], c
    assert getattr(prob.config, fallback[0]) == fallback[1]


def test_a_block_longer_than_any_unbroken_run_is_shortened_and_said():
    prob, issues = _load(_with(BASE, "", add=_settings(["คาบติดกันสูงสุด", "9"])))
    assert prob.config.max_block == 7                                           # periods 6-12 are the longest run of this grid
    assert [k for k, _ in _counted(issues)] == ["setting_invalid"]


def test_no_cap_can_be_said_in_words():
    prob, issues = _load(_with(BASE, "", add=_settings(["เพดานคาบต่อวัน", "ไม่จำกัด"])))
    assert prob.config.group_max_per_day is None and _counted(issues) == []


def test_the_documented_break_is_checked_against_the_times_of_the_file():
    def shift(rows):   # every period one hour later: period 5 is now 13:00-14:00, not the lunch hour
        def plus(t):
            h, m = t.split(":")
            return f"{int(h) + 1:02d}:{m}"
        return [rows[0]] + [r[:3] + [plus(r[3]), plus(r[4])] for r in rows[1:]]
    prob, issues = _load(_with(BASE, "timeslot.csv", shift))
    c = _counted(issues)
    assert [k for k, _ in c] == ["break_contradiction"] and "13:00" in c[0][1] and "12:00" in c[0][1]
    assert prob.config.break_after == [5]                                      # nothing is silently moved; it is only said
    ok = _with(_with(BASE, "timeslot.csv", shift), "", add=_settings(["คาบพัก", "4"]))   # say where the break is, and the notice is gone
    assert _counted(_load(ok)[1]) == []


def test_values_survive_a_save_and_load_of_the_state():
    from app.model import Problem
    prob, _ = _load(_with(BASE, "", add=_settings(["เพดานคาบต่อวัน", "7"], ["คาบติดกันสูงสุด", "3"])))
    back = Problem.from_dict(prob.to_dict())
    assert (back.config.group_max_per_day, back.config.max_block) == (7, 3)


def test_late_period_is_derived_from_the_times_not_from_an_index():
    from app.model import Config
    from app.solvers.common import late_from
    assert late_from(Config()) == 8                                             # 08:00 start, 60 min: 16:00 is the 9th period
    assert late_from(Config(start="07:00")) == 9
    assert late_from(Config(start="08:00", minutes=50)) == 10                   # 08:00 + 9 x 50 min = 15:30; the 11th period starts 16:20
    assert late_from(Config(days=5, periods=6)) == 6                            # nothing starts at 16:00: nothing is late
