"""Lenient one-step import: whatever is thrown in must end up schedulable, nothing blocks."""
import os, sys, tempfile, time
os.environ["TT_DATA_DIR"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from fastapi.testclient import TestClient
from app.agent import run_agent
from app.loader import auto_load
from app.main import app
from app.model import Config
from app.verify import verify

MESSY = ("รหัส,ชื่อวิชา,ครู,กลุ่ม,คาบ,ห้อง\n"
         "C1,คณิต,ครูA,ปวส.1/1,3,\n"
         "C1,คณิตซ้ำ,ครูA,ปวส.1/1,abc,\n"      # duplicate id + bad number
         "C2,โปรแกรม,ครูB,ปวส.1/1,4,แล็บ\n"     # lab requested but no room file at all
         ",ภาษา,,ปวส.1/2,2,\n")                # no id, no teacher


def test_default_grid_is_08_to_20_with_lunch_break():
    c = Config()
    assert c.periods == 12 and c.time_of(0) == "08:00" and c.end_time() == "20:00"
    assert c.is_break(4) and c.time_of(4) == "12:00"          # period 5 = 12:00-13:00 = พัก
    assert not c.can_start_block(3, 2)                        # a block cannot touch the break
    assert c.can_start_block(5, 4) and c.usable_periods == 11


def test_messy_input_is_repaired_and_scheduled():
    prob, issues = auto_load([("x.csv", MESSY.encode())])
    assert not [i for i in issues if i.level == "error"]
    assert any(i.level == "fix" for i in issues)
    assert len(prob.courses) == 4 and prob.rooms and prob.teachers
    run = run_agent(prob, "cpsat", 1, 5)
    assert run.verification["ok"] and run.metrics["placed_periods"] == run.metrics["demand_periods"]
    assert all(not prob.config.is_break(p.start + i) for p in run.placements for i in range(p.length))  # nothing in lunch


def test_no_room_file_still_schedules_everything():
    # regression: generated rooms were sized by #courses instead of #periods, leaving 30% unplaced
    teachers = ["สมศรี", "วิชัย", "มานะ", "นภา", "ชัย", "อรุณ"]
    rows = ["รหัส,ชื่อวิชา,ครู,กลุ่ม,คาบ,ห้อง"] + [
        f"31909-{1000 + i},วิชา{i},ครู{teachers[i % 6]},ปวส.{1 + i % 2}/{1 + i % 5},{2 + i % 3},{'แล็บ' if i % 4 == 0 else ''}"
        for i in range(40)]
    prob, _ = auto_load([("c.csv", "\n".join(rows).encode())])
    run = run_agent(prob, "cpsat", 1, 10)
    assert run.verification["ok"], [u["reasons"] for u in run.unplaced][:3]
    assert run.metrics["placed_periods"] == run.metrics["demand_periods"]


def test_overloaded_and_oversized_data_still_runs_and_reports():
    # one teacher with far more periods than the week has + a group larger than any room
    rows = ["id,subject,teacher,group,periods"] + [f"C{i},v{i},T,G{i % 3},12" for i in range(8)]   # 96 periods for one teacher
    rooms = "id,capacity\nR1,10\n"
    groups = "id,size\nG0,50\nG1,50\nG2,50\n"
    prob, issues = auto_load([("courses.csv", "\n".join(rows).encode()), ("rooms.csv", rooms.encode()), ("groups.csv", groups.encode())])
    kinds = {i.kind for i in issues}
    assert "capacity_relaxed" in kinds and "overload" in kinds
    run = run_agent(prob, "cpsat", 1, 5)
    checks = {c["key"]: c for c in run.verification["checks"]}
    assert all(checks[k]["ok"] for k in ("teacher", "group", "room"))      # no clashes
    # the groups are bigger than the only room: the lenient importer still places them, and the independent verifier
    # reports that honestly instead of passing (it checks the real head-count, not the relaxed one)
    assert not checks["room_fit"]["ok"] and any("ผ่อนให้" in d for d in checks["room_fit"]["details"])
    assert run.unplaced                                  # honest about what did not fit
    assert 0 < run.metrics["placed_periods"] < run.metrics["demand_periods"]


def test_garbage_file_gives_clear_422_not_a_crash():
    c = TestClient(app)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    r = c.post("/api/auto/import", files=[("files", ("junk.csv", b"hello\nworld\n", "text/csv"))])
    assert r.status_code in (200, 422)
    if r.status_code == 422:
        assert "รายวิชา" in r.json()["detail"]


def test_one_step_endpoint_imports_and_schedules():
    c = TestClient(app)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    r = c.post("/api/auto/import", files=[("files", ("courses.csv", MESSY.encode(), "text/csv"))])
    assert r.status_code == 200, r.text
    jid = r.json()["job_id"]
    assert r.json()["fixes"]["total"] > 0
    for _ in range(80):
        j = c.get(f"/api/jobs/{jid}").json()
        if j["status"] != "running": break
        time.sleep(0.5)
    assert j["status"] == "done", j
    ov = c.get("/api/overview").json()
    assert ov["loaded"] and ov["pct"] == 100 and ov["run"]["ok"]
    g = c.get("/api/timetable?view=group").json()
    assert len(g["periods"]) == 12 and g["breaks"] == [4] and g["times"][11] == "19:00-20:00"
    h = c.get("/api/heat").json()                     # occupancy grid behind the hero of the overview page
    assert h["periods"] == 12 and h["breaks"] == [4] and len(h["rooms"]) == 5 and len(h["rooms"][0]) == 12
    assert max(max(r) for r in h["rooms"]) <= h["rooms_total"] and all(h["rooms"][d][4] == 0 for d in range(5))   # nothing in the break
