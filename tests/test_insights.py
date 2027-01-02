"""The dashboard page: every number is counted again here from the placements, and a hand-made week proves each rule."""
import os
import tempfile
import time

os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())

from fastapi.testclient import TestClient

from app import insights
from app.main import S, app
from app.model import Config, Course, Group, Placement, Problem, Room, Teacher


def _week(placed, teacher=None, rooms=None, courses=None):
    """One group, periods 08:00-17:00 with lunch at 12:00. `placed` = [(day, start, length)]."""
    cfg = Config(days=5, periods=10, break_after=[5])
    total = sum(n for _d, _s, n in placed)
    cs = courses or [Course(id="c1", subject="คณิต", code="M1", group_id="g", teacher_id="t", periods=total, room_type="lecture")]
    prob = Problem(config=cfg, teachers={"t": teacher or Teacher(id="t", name="ครูเอ")}, rooms={r.id: r for r in rooms or [Room(id="r", name="ห้อง 1", type="lecture", capacity=40)]},
                   groups={"g": Group(id="g", name="ปวส.1", size=30)}, courses={c.id: c for c in cs})
    return prob, [Placement(course_id="c1", index=i, day=d, start=s, length=n, room_id="r") for i, (d, s, n) in enumerate(placed)]


def test_each_cause_is_found_and_a_clean_day_is_clean():
    prob, pls = _week([(0, 0, 2), (1, 0, 1), (1, 3, 1), (2, 5, 5), (3, 2, 2), (3, 5, 2)])
    brk = prob.config.break_set()
    assert brk == {4}, brk
    d = insights.analyse(prob, pls, {"checks": []})
    g = d["groups"][0]
    assert [len(x["gaps"]) for x in g["days"]] == [0, 2, 0, 0, 0]   # Thursday's hole is the lunch break: not a gap
    assert [x["run"] for x in g["days"]] == [2, 1, 5, 2, 0]         # and lunch ends a run
    soft = {s["key"]: s["days"] for s in d["health"]["soft"]}
    assert soft == {"gap": 1, "run": 1, "late": 1}
    assert (d["health"]["clean"], d["health"]["total"], d["health"]["pct"]) == (2, 4, 50)
    assert not d["health"]["must"]


def test_teacher_over_the_limit_is_a_must_fix_even_with_a_perfect_week():
    prob, pls = _week([(0, 0, 4), (1, 0, 4)], teacher=Teacher(id="t", name="ครูเอ", max_per_week=6))
    d = insights.analyse(prob, pls, {"checks": []})
    t = d["teachers"]["rows"][0]
    assert (t["level"], t["wanted"], t["capacity"]) == ("over", 8, 6)
    assert d["health"]["pct"] == 100 and d["health"]["level"] == "bad" and d["health"]["must"][0]["key"] == "overload"
    assert d["bottleneck"]["teachers"][0]["level"] == "short"


def test_missing_periods_and_failed_checks_are_must_fix():
    prob, pls = _week([(0, 0, 2)])
    prob.courses["c1"].periods = 5
    d = insights.analyse(prob, pls, {"checks": [{"key": "room", "label": "ห้องซ้อน", "ok": False, "count": 1, "details": ["x"]}, {"key": "cap", "label": "จุ", "ok": False, "na": True, "count": 0, "details": []}]})
    assert [m["key"] for m in d["health"]["must"]] == ["missing", "check"]
    assert d["health"]["must"][0]["count"] == 3


def test_bottleneck_looks_at_the_size_a_class_needs():
    """Two rooms look like plenty, but only one of them holds 30 people."""
    small, big = Room(id="r", name="ใหญ่", type="lab", capacity=40), Room(id="s", name="เล็ก", type="lab", capacity=10)
    cs = [Course(id=f"c{i}", subject="แล็บ", code="L", group_id="g", teacher_id="t", periods=10, room_type="lab") for i in range(1, 7)]
    prob, _ = _week([(0, 0, 1)], rooms=[small, big], courses=cs)
    k = insights.analyse(prob, None)["bottleneck"]["rooms"][0]
    assert (k["need"], k["open"], k["short"], k["fit_rooms"], k["size"], k["level"]) == (60, 45, 15, 1, 30, "short")
    assert k["add"] == 1


def _login(name, pw):
    c = TestClient(app)
    assert c.post("/api/login", json={"username": name, "password": pw}).status_code == 200
    return c


def test_endpoint_matches_the_timetable_on_show():
    c = _login("admin", "admin1234")
    c.get("/api/sample/small")
    c.post("/api/import/commit")
    d = c.get("/api/insights").json()
    assert d["has_run"] is False and "rooms" not in d and d["teachers"]["rows"] and d["bottleneck"]["rooms"]   # data alone answers two of the five
    jid = c.post("/api/generate", json={"method": "cpsat", "seed": 1, "time_limit": 4}).json()["job_id"]
    for _ in range(60):
        if c.get(f"/api/jobs/{jid}").json()["status"] != "running":
            break
        time.sleep(0.5)
    d, m = c.get("/api/insights").json(), c.get("/api/report").json()["metrics"]
    pls, prob = S.current_run().placements, S.problem
    assert d["has_run"] and sum(len(x["on"]) for g in d["groups"] for x in g["days"]) == m["placed_periods"]
    assert sum(g["gaps"] for g in d["groups"]) == m["idle_periods"]
    assert d["health"]["total"] == m["group_days"] and sum(g["late_days"] for g in d["groups"]) == m["late_group_days"]
    for r in d["rooms"]:
        mine = {s for p in pls if p.room_id == r["id"] for s in p.slots()}
        assert r["used"] == len(mine) == sum(x["used"] for x in r["days"]) and r["used"] <= r["open"]
    assert len(d["rooms"]) == len(prob.rooms)
    assert _login("teacher", "teacher1234").get("/api/insights").status_code == 200
    assert TestClient(app).get("/api/insights").status_code == 401


def test_every_script_and_style_of_the_page_carries_a_version():
    import re
    html = TestClient(app).get("/").text
    found = re.findall(r'/static/[\w.-]+\.(?:css|js)[^"]*"', html)
    assert len(found) >= 8 and all("?v=" in x for x in found), found
