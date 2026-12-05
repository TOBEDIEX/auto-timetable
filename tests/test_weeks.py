"""Changes for one calendar week: the base timetable is never touched, every change obeys the hard rules, stale and persisted correctly."""
import glob
import os
import tempfile
import time

os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())

from fastapi.testclient import TestClient

from app import conditions, editing, loader, official, weeks
from app.agent import run_agent
from app.main import S, _doc_of, _restore, app
from tests.test_room_kinds import _files

JD = os.path.join(os.path.dirname(__file__), "fixtures", "judges_ds")


def _solved(files=None, seconds=6):
    prob, _ = loader.auto_load(files or _files())
    return prob, run_agent(prob, "cpsat", 1, seconds).placements


def _key(placements):
    return sorted((p.course_id, p.index, p.day, p.start, p.room_id) for p in placements)


def test_monday_of_any_day_in_the_week_and_bad_dates_are_refused():
    assert weeks.monday_of("2026-12-02") == "2026-11-30" == weeks.monday_of("2026-11-30") == weeks.monday_of("2026-12-06")
    for bad in ("", "x", "2026-13-01", "1850-01-01"):
        try:
            weeks.monday_of(bad)
        except weeks.WeekError:
            continue
        raise AssertionError(bad)


def test_a_move_changes_only_that_week_copy_and_never_the_base():
    prob, base = _solved()
    snapshot = _key(base)
    pl = base[0]
    day, start, room = editing.options_for(prob, base, pl)[0]
    it = weeks.clean_item(prob, {"kind": "move", "week": "2026-12-02", "course_id": pl.course_id, "index": pl.index, "day": day, "start": start})
    eff, rep = weeks.effective(prob, base, [it])
    assert rep[0]["ok"] and _key(base) == snapshot
    moved = editing.find_unit(eff, pl.course_id, pl.index)
    assert (moved.day, moved.start) == (day, start) and len(eff) == len(base)


def test_a_clash_is_refused_with_reasons_and_nothing_is_stored():
    prob, base = _solved()
    a = base[0]
    other = next(p for p in base if p is not a and prob.courses[p.course_id].group_id == prob.courses[a.course_id].group_id and (p.day, p.start) != (a.day, a.start))
    it = weeks.clean_item(prob, {"kind": "move", "week": "2026-12-02", "course_id": a.course_id, "index": a.index, "day": other.day, "start": other.start})
    try:
        weeks.add_change(prob, base, [], it)
    except weeks.WeekError as e:
        assert str(e)
    else:
        raise AssertionError("moving onto the group's own other class must be refused")


def test_swap_works_where_two_single_moves_cannot_and_keeps_every_rule():
    prob, base = _solved(official.sample_files(groups=4), 8)
    from app.verify import verify
    pairs = [(a, b) for i, a in enumerate(base) for b in base[i + 1:] if a.length == b.length and (a.day, a.start) != (b.day, b.start)
             and prob.courses[a.course_id].group_id == prob.courses[b.course_id].group_id and not prob.courses[a.course_id].joint and not prob.courses[b.course_id].joint]
    assert pairs
    done = 0
    for a, b in pairs[:40]:
        new, errs = editing.swap(prob, base, a.course_id, a.index, b.course_id, b.index)
        if errs:
            continue
        done += 1
        na, nb = editing.find_unit(new, a.course_id, a.index), editing.find_unit(new, b.course_id, b.index)
        assert (na.day, na.start) == (b.day, b.start) and (nb.day, nb.start) == (a.day, a.start)
        assert verify(prob, new)["conflicts"] == 0
    assert done, "at least one pair of same-length blocks of one group should be swappable"
    a, b = pairs[0]
    new, errs = editing.swap(prob, base, a.course_id, a.index, a.course_id, a.index)
    assert errs and new is base                                   # a block with itself


def test_swap_of_different_lengths_and_cancel_of_a_joint_class():
    prob, base = _solved(official.sample_files(groups=4), 8)
    long_ = next((p for p in base if p.length > 1), None)
    short = next((p for p in base if p.length == 1), None)
    if long_ and short:
        _, errs = editing.swap(prob, base, long_.course_id, long_.index, short.course_id, short.index)
        assert errs and "ยาวไม่เท่ากัน" in errs[0]
    files = [(os.path.basename(f), open(f, "rb").read()) for f in sorted(glob.glob(JD + "/*.csv"))]
    prob, _ = loader.auto_load(files)
    conditions.default_conditions(prob, [])
    base = run_agent(prob, "cpsat", 1, 20).placements
    pl = next(p for p in base if prob.courses[p.course_id].joint)
    mates = [p for p in base if p.index == pl.index and prob.courses[p.course_id].joint == prob.courses[pl.course_id].joint]
    assert len(mates) == 2
    it = weeks.clean_item(prob, {"kind": "cancel", "week": "2026-12-02", "course_id": pl.course_id, "index": pl.index})
    eff, rep = weeks.effective(prob, base, [it])
    assert rep[0]["ok"] and len(eff) == len(base) - 2             # both groups' halves of the joint class go together
    _, errs = editing.swap(prob, base, pl.course_id, pl.index, base[0].course_id, base[0].index)
    assert errs and "เรียนรวม" in errs[0]


def _login(c):
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200


def _wait(c, job_id):
    for _ in range(120):
        j = c.get(f"/api/jobs/{job_id}").json()
        if j["status"] != "running":
            return j
        time.sleep(0.5)
    raise AssertionError("job did not finish")


def _setup():
    c = TestClient(app)
    _login(c)
    assert c.post("/api/auto/import", files=[("files", (n, d)) for n, d in _files()], data={"start": "false"}).status_code == 200
    assert _wait(c, c.post("/api/generate", json={"method": "cpsat", "seed": 1, "time_limit": 6}).json()["job_id"])["status"] == "done"
    return c


def test_api_a_week_is_separate_from_the_base_and_other_weeks_and_survives_a_reload():
    c = _setup()
    base = c.get("/api/timetable?view=group").json()
    gid = base["id"]
    cell = next(x for row in base["cells"] for x in row if x)
    opts = c.get(f"/api/week/options?week=2026-12-02&course_id={cell['course_id']}&index={cell['index']}").json()["slots"]
    day, start, _room = opts[0]
    r = c.post("/api/week/change", json={"kind": "move", "week": "2026-12-02", "course_id": cell["course_id"], "index": cell["index"], "day": day, "start": start, "note": "ประชุม"})
    assert r.json()["ok"], r.text
    wk = c.get(f"/api/week/timetable?week=2026-12-03&view=group&id={gid}").json()     # a different day of the same week: same Monday
    assert wk["week"] == "2026-11-30" and any(x and x.get("changed") for row in wk["cells"] for x in row) and wk["changes"][0]["applied"]
    assert wk["removed"]
    assert c.get(f"/api/week/timetable?week=2026-12-09&view=group&id={gid}").json()["changes"] == []     # next week: untouched
    assert c.get(f"/api/timetable?view=group&id={gid}").json()["cells"] == base["cells"]                 # the base too
    assert c.get("/api/weeks").json()["weeks"][0]["changes"] == 1
    doc = _doc_of(S)                                                                                      # saved and restored with the college
    S.week_items, S.week_run = [], None
    _restore(S, doc)
    assert len(S.week_items) == 1 and S.week_run == S.current


def test_api_refuses_a_clash_stale_changes_are_ignored_and_only_admin_may_write():
    c = _setup()
    base = c.get("/api/timetable?view=group").json()
    row = [x for r_ in base["cells"] for x in r_ if x]
    a = row[0]
    clash = next(x for x in row if x["course_id"] != a["course_id"])
    day = next(d for d, r_ in enumerate(base["cells"]) for x in r_ if x is clash)
    r = c.post("/api/week/change", json={"kind": "move", "week": "2026-12-02", "course_id": a["course_id"], "index": a["index"], "day": day, "start": clash["start"]})
    assert r.status_code == 200 and r.json()["ok"] is False and r.json()["errors"]
    assert c.get("/api/weeks").json()["weeks"] == []                                                        # nothing was stored
    r = c.post("/api/week/change", json={"kind": "cancel", "week": "2026-12-02", "course_id": a["course_id"], "index": a["index"]})
    cid = r.json()["id"]
    assert _wait(c, c.post("/api/generate", json={"method": "cpsat", "seed": 2, "time_limit": 4}).json()["job_id"])["status"] == "done"
    w = c.get("/api/weeks").json()
    assert w["weeks"] == [] and w["stale"] == 1                                                              # the new timetable is not the one it was made on
    anon = TestClient(app)
    assert anon.post("/api/week/change", json={"kind": "cancel"}).status_code in (401, 403)
    assert anon.delete(f"/api/week/change/{cid}").status_code in (401, 403)
    assert c.post("/api/week/change", json={"kind": "bogus", "week": "2026-12-02"}).json()["ok"] is False
    assert c.get("/api/week/timetable?week=nope&view=group").status_code == 422
    assert c.delete("/api/week/change/doesnotexist").status_code == 404


def test_a_change_that_no_longer_fits_is_listed_with_reasons_and_skipped_not_forced():
    prob, base = _solved(official.sample_files(groups=4), 8)
    a = base[0]
    g = prob.courses[a.course_id].group_id
    c = next(p for p in base if p is not a and prob.courses[p.course_id].group_id == g and p.length == a.length and (p.day, p.start) != (a.day, a.start))
    day, start, _r = editing.options_for(prob, base, a)[0]
    first = weeks.clean_item(prob, {"kind": "move", "week": "2026-12-02", "course_id": a.course_id, "index": a.index, "day": day, "start": start})
    second = weeks.clean_item(prob, {"kind": "move", "week": "2026-12-02", "course_id": c.course_id, "index": c.index, "day": day, "start": start})
    eff, rep = weeks.effective(prob, base, [first, second])
    assert [x["ok"] for x in rep] == [True, False] and rep[1]["errors"]
    moved = editing.find_unit(eff, c.course_id, c.index)
    assert (moved.day, moved.start) == (c.day, c.start)           # the second one stayed where the base has it


def test_api_export_of_one_week_has_that_weeks_changes_dates_and_never_output_csv():
    c = _setup()
    base = c.get("/api/timetable?view=group").json()
    cell = next(x for row in base["cells"] for x in row if x)
    r = c.post("/api/week/change", json={"kind": "cancel", "week": "2026-12-02", "course_id": cell["course_id"], "index": cell["index"]})
    assert r.json()["ok"], r.text
    whole = c.get("/api/export/csv")
    week = c.get("/api/export/csv?week=2026-12-03")                      # any day of the week
    other = c.get("/api/export/csv?week=2026-12-09")                     # a week nobody touched
    assert week.status_code == 200 and "week-2026-11-30" in week.headers["content-disposition"]
    assert len(week.text.splitlines()) < len(whole.text.splitlines()) and other.text == whole.text   # the cancelled class is gone from that week only
    pdf = c.get("/api/export/pdf?view=group&week=2026-12-02")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF" and "week-2026-11-30" in pdf.headers["content-disposition"]
    x = c.get("/api/export/xlsx?style=form&view=group&week=2026-12-02")
    assert x.status_code == 200 and x.content[:2] == b"PK"
    assert c.get("/api/export/official?week=2026-12-02").status_code == 400      # the judges' file is the main timetable only
    assert c.get("/api/export/official").status_code == 200
    assert c.get("/api/export/csv?week=nope").status_code == 422
    assert weeks.week_dates("2026-11-30") == ("30/11/2569", "4/12/2569")
