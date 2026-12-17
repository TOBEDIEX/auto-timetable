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


def test_a_cancel_is_owed_until_made_up_in_another_week_and_the_makeup_keeps_every_rule():
    from app.verify import verify
    prob, base = _solved()
    pl = base[0]
    cancel = weeks.clean_item(prob, {"kind": "cancel", "week": "2026-12-02", "course_id": pl.course_id, "index": pl.index, "note": "ครูลา"})
    items = [cancel]
    owed = weeks.owed(prob, base, items)
    assert [o["id"] for o in owed] == [cancel["id"]] and owed[0]["length"] == pl.length and owed[0]["note"] == "ครูลา"
    slots = weeks.makeup_options(prob, base, items, "2026-12-09", cancel["id"])
    assert slots and slots[0][3] is None, "a cancelled block should fit naturally somewhere in a week that has its usual timetable"
    day, start, _room, _why = slots[0]
    mk = weeks.clean_item(prob, {"kind": "makeup", "week": "2026-12-10", "of": cancel["id"], "day": day, "start": start}, base, items)
    assert mk["week"] == "2026-12-07" and mk["index"] >= weeks.MAKEUP_BASE and mk["length"] == pl.length
    weeks.add_change(prob, base, items, mk)
    items.append(mk)
    assert weeks.owed(prob, base, items) == []
    later, rep = weeks.effective(prob, base, [x for x in items if x["week"] == "2026-12-07"])
    assert rep[0]["ok"] and len(later) == len(base) + 1 and verify(prob, later)["conflicts"] == 0
    extra = editing.find_unit(later, pl.course_id, mk["index"])
    assert (extra.day, extra.start, extra.length) == (day, start, pl.length)
    first, _ = weeks.effective(prob, base, [x for x in items if x["week"] == "2026-11-30"])
    assert len(first) == len(base) - 1                                # the cancelled week really has one block less
    assert "ชดเชย" in weeks.describe(prob, mk)
    try:
        weeks.clean_item(prob, {"kind": "makeup", "week": "2026-12-10", "of": cancel["id"], "day": day, "start": start}, base, items)
    except weeks.WeekError as e:
        assert "ชดเชยไว้แล้ว" in str(e)
    else:
        raise AssertionError("one cancel is made up once")


def test_a_makeup_in_the_same_week_may_use_the_freed_slot_and_a_clash_or_bad_reference_is_refused():
    prob, base = _solved()
    pl = base[0]
    cancel = weeks.clean_item(prob, {"kind": "cancel", "week": "2026-12-02", "course_id": pl.course_id, "index": pl.index})
    items = [cancel]
    slots = weeks.makeup_options(prob, base, items, "2026-12-02", cancel["id"])
    assert [pl.day, pl.start] in [s[:2] for s in slots]              # its own place is free again in the week it was cancelled
    g = prob.courses[pl.course_id].group_id
    busy = next(p for p in base if p is not pl and prob.courses[p.course_id].group_id == g)
    assert [busy.day, busy.start] not in [s[:2] for s in slots]
    bad = weeks.clean_item(prob, {"kind": "makeup", "week": "2026-12-02", "of": cancel["id"], "day": busy.day, "start": busy.start}, base, items)
    try:
        weeks.add_change(prob, base, items, bad)
    except weeks.WeekError as e:
        assert str(e)
    else:
        raise AssertionError("a make-up onto the group's own other class must be refused")
    for body in ({"kind": "makeup", "week": "2026-12-02", "of": "nope", "day": 0, "start": 0},
                 {"kind": "cancel", "week": "2026-12-02", "course_id": pl.course_id, "index": weeks.MAKEUP_BASE}):
        try:
            weeks.clean_item(prob, body, base, items)
        except weeks.WeekError:
            continue
        raise AssertionError(body)


def test_a_makeup_must_read_like_a_real_day_never_a_gap_or_a_lone_late_class():
    """Team rule: a block is never split, and a make-up may not leave a group studying 09-11 and again at 16:00."""
    from app.solvers.common import late_from
    prob, base = _solved()
    pl = base[0]
    cfg = prob.config
    cancel = weeks.clean_item(prob, {"kind": "cancel", "week": "2026-12-02", "course_id": pl.course_id, "index": pl.index})
    items = [cancel]
    slots = weeks.makeup_options(prob, base, items, "2026-12-09", cancel["id"])
    natural = [s for s in slots if s[3] is None]
    odd = [s for s in slots if s[3] is not None]
    assert natural and odd, "a full grid has both kinds of free slot"
    assert slots == natural + odd                                       # natural ones are offered first
    g = prob.courses[pl.course_id].group_id
    for d, s, _r, _w in natural:                                        # every natural slot touches the group's day or opens a morning/afternoon
        own = {q for p in base if p.day == d and prob.courses[p.course_id].group_id == g for q in range(p.start, p.start + p.length)}
        ranks = {cfg.rank(q) for q in own | set(range(s, s + pl.length))}
        assert (max(ranks) - min(ranks) + 1 - len(ranks)) <= (max({cfg.rank(q) for q in own}) - min({cfg.rank(q) for q in own}) + 1 - len(own) if own else 0)
    d, s, _r, why = odd[0]
    bad = weeks.clean_item(prob, {"kind": "makeup", "week": "2026-12-09", "of": cancel["id"], "day": d, "start": s}, base, items)
    try:
        weeks.add_change(prob, base, items, bad)
    except weeks.WeekError as e:
        assert str(e) == why
    else:
        raise AssertionError("an unnatural make-up must be refused")
    assert weeks.unnatural(prob, [], [pl.course_id], 0, 0, 1) is None   # a free day: starting the morning is fine
    mid = next(p for p in range(1, late_from(cfg)) if not cfg.is_break(p) and not cfg.is_break(p - 1))
    assert "คาบแรก" in weeks.unnatural(prob, [], [pl.course_id], 0, mid, 1)   # a lone class in the middle of an empty day is not


def _gaps(prob, placements, g, d):
    own = {q for p in placements if p.day == d and prob.courses[p.course_id].group_id == g for q in range(p.start, p.start + p.length)}
    r = {prob.config.rank(q) for q in own}
    return (max(r) - min(r) + 1 - len(r)) if r else 0


def test_a_move_or_swap_that_leaves_a_gap_anywhere_is_refused_and_natural_moves_are_offered_first():
    """Team rule for every hand edit of a week: no new idle gap on the day it lands NOR on the day it leaves, no lone late class."""
    prob, base = _solved(official.sample_files(groups=4), 8)
    tried_move = tried_swap = 0
    for pl in base:
        opts = weeks.move_options(prob, base, pl)
        assert opts == [o for o in opts if o[3] is None] + [o for o in opts if o[3] is not None]
        g = prob.courses[pl.course_id].group_id
        for d, s, _room, why in opts:
            new, errs = editing.move(prob, base, pl.course_id, pl.index, d, s)
            assert not errs
            worse = any(_gaps(prob, new, g, x) > _gaps(prob, base, g, x) for x in {pl.day, d})
            assert (why is not None) >= worse, (pl, d, s)            # a move that adds a gap on either day is always flagged
            if why and tried_move < 5:
                tried_move += 1
                it = weeks.clean_item(prob, {"kind": "move", "week": "2026-12-02", "course_id": pl.course_id, "index": pl.index, "day": d, "start": s})
                try:
                    weeks.add_change(prob, base, [], it)
                except weeks.WeekError as e:
                    assert str(e) == why
                else:
                    raise AssertionError("an unnatural move must be refused")
    assert tried_move, "a full grid has places that would leave a gap"
    for i, a in enumerate(base):                                         # swaps go through the same rule
        for b in base[i + 1:]:
            new, errs = editing.swap(prob, base, a.course_id, a.index, b.course_id, b.index)
            if errs:
                continue
            why = weeks.unnatural_change(prob, base, new)
            it = weeks.clean_item(prob, {"kind": "swap", "week": "2026-12-02", "course_id": a.course_id, "index": a.index, "course_id2": b.course_id, "index2": b.index})
            try:
                weeks.add_change(prob, base, [], it)
                assert why is None
            except weeks.WeekError as e:
                assert str(e) == why
                tried_swap += 1
            if tried_swap >= 3:
                break
        if tried_swap >= 3:
            break


def test_unnatural_change_reads_the_three_facts_of_a_day():
    from app.solvers.common import late_from
    from app.model import Placement
    prob, base = _solved()
    cfg = prob.config
    cid = base[0].course_id
    one = lambda d, s, n=1, i=0: Placement(cid, 900 + i, d, s, n, "")
    starts = [p for p in range(late_from(cfg)) if not cfg.is_break(p)]
    a, b = starts[0], starts[1]
    far = next(p for p in starts if p > b + 1 and not any(cfg.is_break(q) for q in range(b + 1, p)))
    assert weeks.unnatural_change(prob, [], [one(0, a)]) is None                                   # a free day opened in the morning
    assert "คาบแรก" in weeks.unnatural_change(prob, [], [one(0, b)])                              # a lone class mid-morning
    assert weeks.unnatural_change(prob, [one(0, a)], [one(0, a), one(0, b, i=1)]) is None          # right after the last class
    assert "ว่างคั่น" in weeks.unnatural_change(prob, [one(0, a)], [one(0, a), one(0, far, i=1)])   # 09-10 then again later
    assert "ว่างคั่น" in weeks.unnatural_change(prob, [one(0, a), one(0, b, i=1), one(0, b + 1, i=2)], [one(0, a), one(0, b + 1, i=2)])  # a hole left behind
    if late_from(cfg) < cfg.periods and not cfg.is_break(late_from(cfg)) and not cfg.is_break(late_from(cfg) - 1):
        L = late_from(cfg)
        assert "16:00" in weeks.unnatural_change(prob, [one(0, L - 1)], [one(0, L - 1), one(0, L, i=1)])


_JD_CACHE = {}


def _judges():
    """The college's real data set (judges_ds), solved once for the substitute tests."""
    if not _JD_CACHE:
        files = [(os.path.basename(f), open(f, "rb").read()) for f in sorted(glob.glob(JD + "/*.csv"))]
        prob, _ = loader.auto_load(files)
        conditions.default_conditions(prob, [])
        _JD_CACHE["v"] = (prob, run_agent(prob, "cpsat", 1, 20).placements)
    return _JD_CACHE["v"]


def _sub(prob, pl, tid, **kw):
    return weeks.clean_item(prob, {"kind": "substitute", "week": "2026-12-02", "course_id": pl.course_id, "index": pl.index, "teacher_id": tid, **kw})


def _refused(fn, word):
    try:
        fn()
    except weeks.WeekError as e:
        assert word in str(e), (word, str(e))
    else:
        raise AssertionError(word)


def test_a_substitute_takes_the_same_place_teach_csv_first_and_anyone_else_only_when_confirmed():
    from app.verify import verify
    prob, base = _judges()
    before_courses = set(prob.courses)
    pl = next(p for p in base if not prob.courses[p.course_id].joint)
    c = prob.courses[pl.course_id]
    opts = weeks.substitute_options(prob, base, [], "2026-12-02", pl.course_id, pl.index)
    cands = opts["candidates"]
    assert {o["teacher_id"] for o in cands} == set(prob.teachers) - {c.teacher_id}     # every other teacher, nobody twice
    assert cands == sorted(cands, key=lambda o: (not o["ok"], not o["rights"], not o["same_dept"], o["day_load"], o["week_load"], o["name"]))
    assert all(o["why"] for o in cands if not o["ok"]) and any(o["ok"] for o in cands)
    assert all(o["rights"] == (o["teacher_id"] in weeks.eligible_teachers(prob, c.id)) for o in cands)
    free = next(o for o in cands if o["ok"])
    if not free["rights"]:   # the real data gives every subject one teacher: anyone else needs the admin to say so
        _refused(lambda: _sub(prob, pl, free["teacher_id"]), "teach.csv")
    it = _sub(prob, pl, free["teacher_id"], confirm_outside=True)
    assert it.get("outside", False) == (not free["rights"])
    weeks.add_change(prob, base, [], it)
    eff, rep = weeks.effective(prob, base, [it])
    wp = weeks.week_problem(prob, [it])
    assert rep[0]["ok"] and len(eff) == len(base) and set(prob.courses) == before_courses      # the main problem never sees the copy
    got = next(p for p in eff if p.course_id == weeks.sub_id(pl.course_id, free["teacher_id"]))
    assert (got.day, got.start, got.length, got.room_id, got.index) == (pl.day, pl.start, pl.length, pl.room_id, pl.index)
    assert wp.courses[got.course_id].teacher_id == free["teacher_id"] and wp.courses[got.course_id].group_id == c.group_id
    assert wp.courses[got.course_id].code == (c.code or c.id)
    assert _key([p for p in eff if p is not got]) == _key([p for p in base if p is not pl])   # nothing else moved
    assert verify(wp, eff)["conflicts"] == 0
    assert "สอนแทน" in weeks.describe(prob, it)
    _refused(lambda: _sub(prob, pl, c.teacher_id), "คนเดิม")
    _refused(lambda: weeks.clean_item(prob, {"kind": "substitute", "week": "2026-12-02", "course_id": got.course_id, "index": got.index,
                                             "teacher_id": free["teacher_id"]}), "สอนแทนแล้ว")
    _refused(lambda: weeks.add_change(prob, base, [it], _sub(prob, pl, free["teacher_id"], confirm_outside=True)), "สอนแทนแล้ว")
    busy = next((o for o in cands if not o["ok"]), None)
    if busy:   # a teacher who is teaching / away then is refused with exactly the reasons the list showed
        try:
            weeks.add_change(prob, base, [], _sub(prob, pl, busy["teacher_id"], confirm_outside=True))
        except weeks.WeekError as e:
            assert str(e).split("; ") == busy["why"]
        else:
            raise AssertionError("a busy teacher cannot substitute")


def test_a_substitute_for_a_joint_class_takes_every_group_the_absent_teacher_had():
    from app.verify import verify
    prob, base = _judges()
    pl = next(p for p in base if prob.courses[p.course_id].joint and len(weeks._taken_over(prob, p.course_id)) > 1)
    c = prob.courses[pl.course_id]
    members = [m for m in editing._members(prob, base, pl) if prob.courses[m.course_id].teacher_id == c.teacher_id]
    free = next(o for o in weeks.substitute_options(prob, base, [], "2026-12-02", pl.course_id, pl.index)["candidates"] if o["ok"])
    it = _sub(prob, pl, free["teacher_id"], confirm_outside=True)
    eff, rep = weeks.effective(prob, base, [it])
    wp = weeks.week_problem(prob, [it])
    assert rep[0]["ok"]
    now = {(p.course_id, p.index): p for p in eff}
    for m in members:   # every group's half: same place, new teacher; the old teacher teaches none of them
        n = now[(weeks.sub_id(m.course_id, free["teacher_id"]), m.index)]
        assert (n.day, n.start, n.room_id) == (m.day, m.start, m.room_id)
        assert (m.course_id, m.index) not in now
    assert verify(wp, eff)["conflicts"] == 0


def test_api_substitute_shows_in_the_week_and_not_in_the_main_timetable():
    from app.main import _need_run
    c = TestClient(app)
    _login(c)
    jd = [(os.path.basename(f), open(f, "rb").read()) for f in sorted(glob.glob(JD + "/*.csv"))]
    assert c.post("/api/auto/import", files=[("files", (n, d)) for n, d in jd], data={"start": "false"}).status_code == 200
    assert _wait(c, c.post("/api/generate", json={"method": "cpsat", "seed": 1, "time_limit": 20}).json()["job_id"])["status"] == "done"
    prob, base = S.problem, list(_need_run().placements)
    h = {}
    pl = next(p for p in base if not prob.courses[p.course_id].joint)
    q = {"week": "2026-12-02", "course_id": pl.course_id, "index": pl.index}
    o = c.get("/api/week/substitute-options", params=q, headers=h)
    assert o.status_code == 200, o.text
    free = next(x for x in o.json()["candidates"] if x["ok"])
    r = c.post("/api/week/change", json={**q, "kind": "substitute", "teacher_id": free["teacher_id"], "confirm_outside": True}, headers=h)
    assert r.status_code == 200, r.text
    g = c.get("/api/week/timetable", params={"week": "2026-12-02", "view": "group", "id": prob.courses[pl.course_id].group_id}, headers=h).json()
    cell = g["cells"][pl.day][pl.start]
    assert cell["substitute"] and cell["changed"] and cell["sub_for"] == prob.teachers[prob.courses[pl.course_id].teacher_id].name
    assert not any(x["day"] == pl.day and x["start"] == pl.start for x in g["removed"])   # the group's class still happens
    t = c.get("/api/week/timetable", params={"week": "2026-12-02", "view": "teacher", "id": free["teacher_id"]}, headers=h).json()
    assert t["cells"][pl.day][pl.start]["substitute"]
    old = c.get("/api/week/timetable", params={"week": "2026-12-02", "view": "teacher", "id": prob.courses[pl.course_id].teacher_id}, headers=h).json()
    assert old["cells"][pl.day][pl.start] is None
    assert any(x["day"] == pl.day and x["start"] == pl.start for x in old["removed"])
    assert all(weeks.SUB not in p.course_id for p in _need_run().placements) and _key(_need_run().placements) == _key(base)
    assert all(weeks.SUB not in cid for cid in S.problem.courses)
    x = c.get("/api/export/csv", params={"week": "2026-12-02"}, headers=h)
    assert x.status_code == 200 and prob.teachers[free["teacher_id"]].name in x.text


def test_a_joint_class_is_made_up_as_one_for_every_group():
    files = [(os.path.basename(f), open(f, "rb").read()) for f in sorted(glob.glob(JD + "/*.csv"))]
    prob, _ = loader.auto_load(files)
    conditions.default_conditions(prob, [])
    base = run_agent(prob, "cpsat", 1, 20).placements
    pl = next(p for p in base if prob.courses[p.course_id].joint)
    cancel = weeks.clean_item(prob, {"kind": "cancel", "week": "2026-12-02", "course_id": pl.course_id, "index": pl.index})
    items = [cancel]
    assert " + " in weeks.owed(prob, base, items)[0]["groups"]
    day, start, _room, _why = weeks.makeup_options(prob, base, items, "2026-12-02", cancel["id"])[0]
    mk = weeks.clean_item(prob, {"kind": "makeup", "week": "2026-12-02", "of": cancel["id"], "day": day, "start": start}, base, items)
    eff, rep = weeks.effective(prob, base, items + [mk])
    assert all(x["ok"] for x in rep) and len(eff) == len(base)
    back = [p for p in eff if p.index == mk["index"]]
    assert len(back) == 2 and len({(p.day, p.start, p.room_id) for p in back}) == 1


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
    day, start, _room, why = opts[0]
    assert why is None                                                   # natural places are offered first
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


def test_api_owed_makeup_and_the_order_of_deleting():
    c = _setup()
    base = c.get("/api/timetable?view=group").json()
    cell = next(x for row in base["cells"] for x in row if x)
    cid = c.post("/api/week/change", json={"kind": "cancel", "week": "2026-12-02", "course_id": cell["course_id"], "index": cell["index"], "note": "ครูลา"}).json()["id"]
    owed = c.get("/api/week/owed").json()
    assert [o["id"] for o in owed["owed"]] == [cid] and owed["made_up"] == 0
    slots = c.get(f"/api/week/makeup-options?week=2026-12-09&of={cid}").json()["slots"]
    day, start, _room, why = slots[0]
    assert why is None
    r = c.post("/api/week/change", json={"kind": "makeup", "week": "2026-12-09", "of": cid, "day": day, "start": start})
    assert r.json()["ok"], r.text
    mid = r.json()["id"]
    assert c.get("/api/week/owed").json() == {"owed": [], "made_up": 1}
    wk = c.get(f"/api/week/timetable?week=2026-12-09&view=group&id={base['id']}").json()
    assert wk["cells"][day][start]["makeup"] and wk["cells"][day][start]["changed"]
    assert c.delete(f"/api/week/change/{cid}").status_code == 409                    # the make-up depends on it
    assert c.delete(f"/api/week/change/{mid}").status_code == 200
    assert [o["id"] for o in c.get("/api/week/owed").json()["owed"]] == [cid]       # owed again
    assert c.delete(f"/api/week/change/{cid}").status_code == 200
    assert c.get("/api/week/makeup-options?week=2026-12-09&of=gone").status_code == 422
    assert TestClient(app).get(f"/api/week/makeup-options?week=2026-12-09&of={cid}").status_code in (401, 403)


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
