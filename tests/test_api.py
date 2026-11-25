import io, os, sys, tempfile, time
os.environ["TT_DATA_DIR"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from fastapi.testclient import TestClient
from app.main import app

def login(c, u="admin", p="admin1234"):
    r = c.post("/api/login", json={"username": u, "password": p}); assert r.status_code == 200, r.text

def test_flow():
    c = TestClient(app)
    assert c.get("/api/me").status_code == 401
    assert c.post("/api/login", json={"username": "admin", "password": "x"}).status_code == 401
    login(c)
    r = c.get("/api/sample/small?errors=true").json()
    assert r["errors"] >= 2 and not r["can_commit"]
    assert c.post("/api/import/commit").status_code == 400
    r = c.get("/api/sample/small").json()
    assert r["can_commit"], r["issues"]
    assert c.post("/api/import/commit").status_code == 200
    jid = c.post("/api/generate", json={"method": "compare", "seed": 1, "time_limit": 4}).json()["job_id"]
    for _ in range(80):
        j = c.get(f"/api/jobs/{jid}").json()
        if j["status"] != "running": break
        time.sleep(0.5)
    assert j["status"] == "done", j
    rep = c.get("/api/report").json()
    assert rep["verification"]["ok"] and rep["verification"]["conflicts"] == 0
    assert {x["method"] for x in rep["comparison"]} == {"greedy", "ga", "cpsat"}
    g = c.get("/api/timetable?view=group").json(); assert len(g["cells"]) == 5
    for fmt in ("csv", "xlsx"):
        assert c.get(f"/api/export/{fmt}").status_code == 200
    pdf = c.get("/api/export/pdf?view=group"); assert pdf.content[:4] == b"%PDF"
    sid = c.get("/api/problem").json()["data"]["students"][0]["id"]
    assert c.get(f"/api/student/{sid}").status_code == 200
    # roles
    t = TestClient(app); login(t, "teacher", "teacher1234")
    assert t.get("/api/timetable").status_code == 200
    assert t.post("/api/generate", json={}).status_code == 403


def test_manual_edit_move_and_undo():
    c = TestClient(app); login(c)
    c.get("/api/sample/small"); c.post("/api/import/commit")
    jid = c.post("/api/generate", json={"method": "cpsat", "seed": 1, "time_limit": 4}).json()["job_id"]
    for _ in range(60):
        if c.get(f"/api/jobs/{jid}").json()["status"] != "running": break
        time.sleep(0.5)
    g = c.get("/api/timetable?view=group").json()
    cell = next(x for row in g["cells"] for x in row if x)
    opt = c.get(f"/api/edit/options?course_id={cell['course_id']}&index={cell['index']}").json()
    assert opt["slots"], "a valid move should exist in a small timetable"
    d, s, _ = opt["slots"][0]
    r = c.post("/api/edit/move", json={"course_id": cell["course_id"], "index": cell["index"], "day": d, "start": s}).json()
    assert r["ok"] and r["conflicts"] == 0
    # an illegal move is refused with reasons and changes nothing
    bad = c.post("/api/edit/move", json={"course_id": cell["course_id"], "index": cell["index"], "day": 0, "start": 99}).json()
    assert not bad["ok"] and bad["errors"]
    assert c.post("/api/edit/undo").json()["ok"]
    assert c.get("/api/report").json()["verification"]["conflicts"] == 0
    t = TestClient(app); login(t, "teacher", "teacher1234")
    assert t.post("/api/edit/move", json={}).status_code == 403
