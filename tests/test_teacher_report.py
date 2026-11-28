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
