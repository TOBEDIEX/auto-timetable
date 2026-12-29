"""What the user is told before a file goes to the judges, and which method really made the timetable."""
import os
import sys
import tempfile
import time
from urllib.parse import quote

os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from fastapi.testclient import TestClient

from app import agent, loader, official
from app.main import app
from app.solvers.greedy import solve_greedy


def test_the_preview_does_not_call_a_file_complete_when_a_row_was_left_out():
    files = [(n, d.rstrip() + b"\nNOGROUP,30000-1101\n" if n == "register.csv" else d) for n, d in official.sample_files()]
    c = TestClient(app)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    r = c.post("/api/auto/import", files=[("files", (n, d, "text/csv")) for n, d in files], data={"start": "false"},
               headers={"X-College-New": quote("วิทยาลัยข้ามแถว")})
    h = {"X-College": r.headers["x-college"]}
    job = c.post("/api/generate", json={"ack": True, "method": "greedy"}, headers=h).json()["job_id"]
    for _ in range(120):
        if c.get(f"/api/jobs/{job}", headers=h).json()["status"] != "running":
            break
        time.sleep(0.25)
    pv = c.get("/api/export/official/preview", headers=h).json()
    bad = [x for x in pv["checks"] if not x["ok"]]
    assert not pv["all_ok"] and any("ข้าม 1 แถว" in x["detail"] for x in bad)


def test_the_comparison_says_which_timetable_is_used_and_when_the_optimiser_only_returned_greedy(monkeypatch):
    prob, _ = loader.auto_load(official.sample_files())

    def out_of_time(p, seed, *a, **k):
        r = solve_greedy(p, seed, None)
        r.method, r.status = "cpsat", "FALLBACK_HINT"
        return r

    monkeypatch.setattr(agent, "solve_cpsat", out_of_time)
    run = agent.run_agent(prob, "cpsat", 1, 5)
    by = {c["method"]: c for c in run.comparison}
    assert by["cpsat"]["fallback"] and not by["greedy"]["fallback"]
    assert sum(c["used"] for c in run.comparison) == 1
