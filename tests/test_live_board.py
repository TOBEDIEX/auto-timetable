"""The live board on the generate page shows the solver's REAL answer of the moment: every snapshot is a timetable the solver
really held (no group or teacher in two places at once), the first comes fast, and the last is exactly the saved result."""
import glob
import os
import tempfile
import time

os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())

from fastapi.testclient import TestClient

from app import conditions, loader
from app.agent import run_agent

JD = os.path.join(os.path.dirname(__file__), "fixtures", "judges_ds")


def _real():
    files = [(os.path.basename(f), open(f, "rb").read()) for f in sorted(glob.glob(JD + "/*.csv"))]
    prob, _ = loader.auto_load(files)
    conditions.default_conditions(prob, [])
    return prob


def _clashes(prob, board) -> int:
    seen, bad = {}, 0
    shared = prob.joint_followers()
    for (cid, _i), (d, s, ln) in board.items():
        c = prob.courses[cid]
        for p in range(s, s + ln):
            for key in (("g", c.group_id, d, p),) + ((("t", c.teacher_id, d, p),) if cid not in shared else ()):
                if key in seen and not (prob.courses[seen[key]].joint and prob.courses[seen[key]].joint == c.joint):
                    bad += 1
                seen[key] = cid
    return bad


def test_every_snapshot_is_a_real_timetable_the_first_comes_fast_and_the_last_is_the_result():
    prob = _real()
    snaps, t0 = [], time.time()
    run = run_agent(prob, "cpsat", 1, 15, live=lambda stage, board: snaps.append((time.time() - t0, stage, board)))
    assert snaps, "the page gets something to draw"
    assert snaps[0][1] == "first" and snaps[0][0] < 3.0          # the quick first timetable, within a few seconds
    assert snaps[-1][1] == "final"
    assert {k: (p.day, p.start, p.length) for p in run.placements for k in [(p.course_id, p.index)]} == snaps[-1][2]
    for _t, stage, board in snaps:
        assert _clashes(prob, board) == 0, stage
    assert any(st in ("place", "polish") for _t, st, _b in snaps)   # the solver's own answers on the way, not only the ends


def test_api_live_sends_the_board_only_when_it_changed():
    from tests.test_weeks import _login, _wait
    from app.main import app
    c = TestClient(app)
    _login(c)
    jd = [(os.path.basename(f), open(f, "rb").read()) for f in sorted(glob.glob(JD + "/*.csv"))]
    assert c.post("/api/auto/import", files=[("files", (n, d)) for n, d in jd], data={"start": "false"}).status_code == 200
    job = c.post("/api/generate", json={"method": "cpsat", "seed": 1, "time_limit": 8}).json()["job_id"]
    seen, seq = [], 0
    while True:
        L = c.get(f"/api/jobs/{job}/live", params={"seq": seq}).json()
        if L["changed"]:
            assert L["seq"] > seq and L["blocks"] and len(L["groups"]) and L["placed"] == sum(b[3] for b in L["blocks"])
            assert all(0 <= b[0] < len(L["groups"]) and 0 <= b[1] < len(L["days"]) and 0 <= b[4] < len(L["subjects"]) for b in L["blocks"])
            seen.append(L["stage"])
            seq = L["seq"]
        elif seq:
            assert L["seq"] == seq          # nothing new: nothing re-sent
        if L["status"] != "running":
            break
        time.sleep(0.2)
    assert _wait(c, job)["status"] == "done"
    assert seen and seen[-1] == "final"
