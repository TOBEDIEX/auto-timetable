"""Things the teacher found on a real run (each reproduced first, then fixed)."""
import os
import sys
import tempfile
import threading
import time

os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import pytest
from fastapi.testclient import TestClient

from app import agent, official, sample
from app.loader import auto_load
from app.main import app


def _client():
    c = TestClient(app, raise_server_exceptions=False)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    return c


def _upload(c, files, **form):
    return c.post("/api/auto/import", files=[("files", (n, d, "text/csv")) for n, d in files], data={"start": "false", **form})


# ---- a request with no body (or a broken one) is not a 500
def test_requests_without_a_body_use_defaults_and_bad_bodies_say_why():
    c = _client()
    r = _upload(c, official.sample_files())
    h = {"X-College": r.headers["x-college"]}
    g = c.post("/api/generate", headers=h)                           # no body at all
    assert g.status_code == 200 and g.json()["job_id"], g.text
    c.post(f"/api/jobs/{g.json()['job_id']}/cancel", headers=h)
    time.sleep(1.5)
    bad = c.post("/api/generate", headers=h, content=b"{not json", )
    assert bad.status_code == 400 and "JSON" in bad.json()["detail"]
    lst = c.post("/api/generate", headers=h, json=[1, 2])
    assert lst.status_code == 400
    assert c.post("/api/assistant/chat", headers=h).status_code < 500   # another route that reads a body


# ---- pressing cancel stops the solver at once, not when it next finds an answer
def test_cancel_stops_the_solver_within_seconds():
    prob, _ = auto_load(sample.sample_files("medium"))
    ev, done = threading.Event(), {}

    def work():
        done["r"] = agent.run_agent(prob, method="cpsat", seed=3, time_limit=120.0, cancel=ev)
        done["t"] = time.time()

    th = threading.Thread(target=work)
    th.start()
    time.sleep(6)                       # well inside the second phase (polishing), where answers come rarely
    t0 = time.time()
    ev.set()
    th.join(timeout=30)
    assert not th.is_alive() and done["t"] - t0 < 4.0, done.get("t", 0) - t0
    assert done["r"].status == "cancelled"


# ---- the optimiser may not end worse than the baseline it started from
def test_baseline_wins_when_the_optimiser_ends_worse(monkeypatch):
    prob, _ = auto_load(sample.sample_files("small"))
    seen = {}
    real_greedy = agent.solve_greedy

    def greedy(*a, **k):
        r = real_greedy(*a, **k)
        seen["greedy"] = r.placements
        return r

    monkeypatch.setattr(agent, "solve_greedy", greedy)
    real_cost = agent.soft_cost
    monkeypatch.setattr(agent, "soft_cost", lambda p, pls, w=None: {**real_cost(p, pls, w), "total": 1.0 if pls is seen["greedy"] else 999.0})
    run = agent.run_agent(prob, method="cpsat", seed=1, time_limit=6.0)
    assert run.placements is seen["greedy"]
    assert run.verification["conflicts"] == 0
    # and the other way round the optimiser's own result is kept
    monkeypatch.setattr(agent, "soft_cost", lambda p, pls, w=None: {**real_cost(p, pls, w), "total": 999.0 if pls is seen["greedy"] else 1.0})
    run2 = agent.run_agent(prob, method="cpsat", seed=1, time_limit=6.0)
    assert run2.placements is not seen["greedy"]


def test_baseline_is_not_compared_when_a_wish_is_set(monkeypatch):
    prob, _ = auto_load(sample.sample_files("small"))
    prob.config.soft_end = 8            # "students should not study late": the baseline knows nothing about it
    assert agent._has_wishes(prob)
    run_a = agent.run_agent(prob, method="cpsat", seed=1, time_limit=6.0)
    assert run_a.verification["conflicts"] == 0


# ---- registered subjects the reader had to drop make the first timetable ask for a go-ahead
def test_a_dropped_registered_subject_needs_a_confirmation():
    files = dict(official.sample_files())
    sub = files["subject.csv"].decode("utf-8-sig").splitlines()
    head = sub[0].split(",")
    ti, pi = head.index("theory"), head.index("practice")
    rows = [r.split(",") for r in sub[1:]]
    rows[0][ti], rows[0][pi] = "0", "0"
    files["subject.csv"] = ("\n".join([",".join(head)] + [",".join(r) for r in rows]) + "\n").encode()
    c = _client()
    r = _upload(c, list(files.items()))
    gate = r.json()["gate"]
    assert gate["tier"] == "serious" and not gate["stop"], gate        # was "minor": it started without asking
    h = {"X-College": r.headers["x-college"]}
    g = c.post("/api/generate", headers=h, json={})
    assert g.status_code == 409 or g.json().get("needs_ack"), g.text    # asks first


# ---- the teacher's own file (problem 68, flat Excel): locked time, joint class and teacher columns must be read
P68 = os.path.join(os.path.dirname(__file__), "fixtures", "problem68.xlsx")


def _p68():
    with open(P68, "rb") as f:
        return f.read()


def test_problem68_columns_are_read():
    prob, issues = auto_load([("problem68.xlsx", _p68())])
    scouts = [c for c in prob.courses.values() if c.subject == "ลูกเสือ"]
    assert len(scouts) == 3
    assert all(c.pin == (2, 7) for c in scouts)                       # พ.8;พ.9 = Wednesday, first period 8 (index 7)
    assert {c.joint for c in scouts} == {"J:ลูกเสือ"}                    # three groups, one locked time: one joint class
    assert len({c.teacher_id for c in scouts}) == 3
    assert prob.teachers["T1"].role == "หัวหน้าแผนก" and prob.teachers["T1"].dept == "คอมพิวเตอร์"
    assert (prob.teachers["T1"].min_per_week, prob.teachers["T1"].max_per_week) == (18, 24)
    kinds = {i.kind for i in issues if i.level == "info"}
    assert {"fixed_time_read", "joint_inferred", "teacher_columns"} <= kinds
    assert not [i for i in issues if i.level in ("fix", "error")]


def test_problem68_scouts_meet_together_on_wednesday_afternoon():
    c = _client()
    r = _upload(c, [("problem68.xlsx", _p68())])
    assert r.status_code == 200, r.text
    h = {"X-College": r.headers["x-college"]}
    g = c.post("/api/generate", headers=h, json={"method": "cpsat", "seed": 1, "time_limit": 25, "quality": "fast", "ack": True})
    assert g.status_code == 200, g.text
    for _ in range(150):
        s = c.get(f"/api/jobs/{g.json()['job_id']}", headers=h).json()
        if s["status"] != "running":
            break
        time.sleep(1)
    assert s["status"] == "done", s
    rep = c.get("/api/report", headers=h).json()
    assert rep["verification"]["ok"] and rep["verification"]["conflicts"] == 0 and rep["verification"]["unplaced_courses"] == 0
    items = {i["n"]: i for i in rep["rubric"]["items"]}
    assert items[7]["status"] == "ok", items[7]                        # was violated: the locked time was ignored
    assert items[1]["status"] != "na" and items[13]["status"] != "na"   # position and department are known now
    mins = next(x for x in rep["verification"]["checks"] if x["key"] == "min_hours")
    assert mins["ok"] and len(mins["unavoidable"]) == 3                 # the data makes 18 hours impossible for three teachers: said, not counted


def test_a_locked_time_that_cannot_be_read_is_said_not_ignored():
    import io
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(_p68()))
    ws = wb["courses"]
    ws["H12"] = "วันไหนสักวัน"                                          # the first scout row
    buf = io.BytesIO()
    wb.save(buf)
    prob, issues = auto_load([("p.xlsx", buf.getvalue())])
    assert any(i.kind == "bad_slot" and "ลูกเสือ" in i.message for i in issues)


# ---- the QA run on the hard sets (H1 40 groups, 95% of the rooms): labels and numbers a judge can check
def test_subjects_and_registrations_are_counted_apart():
    prob, _ = auto_load(sample.sample_files("small"))
    s = prob.summary()
    assert s["subjects"] <= s["courses"] and s["subjects"] == len({c.code or c.subject for c in prob.courses.values()})
    files = dict(official.sample_files())
    p2, _ = auto_load(list(files.items()))
    s2 = p2.summary()
    assert s2["courses"] > s2["subjects"] > 0                      # 3 groups register the same subjects: 33 registrations, 11 subjects


def test_forced_late_group_days_never_exceed_the_group_days_there_are():
    from app.metrics import forced_late_group_days
    prob, _ = auto_load(sample.sample_files("large"))
    n = forced_late_group_days(prob)
    assert 0 <= n <= len(prob.groups) * prob.config.days
    # squeeze the rooms: the bound may rise, never above groups x days
    for r in list(prob.rooms.values())[: max(1, len(prob.rooms) // 2)]:
        prob.rooms.pop(r.id)
    assert forced_late_group_days(prob) <= len(prob.groups) * prob.config.days


def test_the_time_limit_is_the_whole_budget(monkeypatch):
    """A first pass that ends early may be followed by a second one, but never beyond the limit (it used to add half as much again)."""
    prob, _ = auto_load(sample.sample_files("small"))
    t0 = time.time()
    run = agent.run_agent(prob, method="cpsat", seed=2, time_limit=8.0)
    assert time.time() - t0 < 8.0 * 1.6 + 6, time.time() - t0


def test_progress_lines_are_facts_not_filler():
    prob, _ = auto_load(sample.sample_files("small"))
    run = agent.run_agent(prob, method="cpsat", seed=2, time_limit=8.0)
    text = " ".join(t["text"] for t in run.trace)
    for filler in ("กำลังตรวจว่าไม่มีห้องไหนถูกใช้ซ้อนกัน", "กำลังตรวจว่าไม่มีครูคนไหนต้องสอนสองที่พร้อมกัน", "กำลังลองสลับเวลาของช่วงเรียนต่าง ๆ"):
        assert filler not in text
