import os, sys, tempfile, time
os.environ["TT_DATA_DIR"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from fastapi.testclient import TestClient
from app import assistant
from app.main import app
from app.sample import sample_files
from app.loader import load_files


def prob():
    p, _ = load_files(sample_files("small"))
    return p


def test_rule_based_parse_and_validation():
    p = prob()
    r = assistant.propose(p, "ครูสมศรี ไม่ว่างวันศุกร์\nครูวิชัย สอนไม่เกิน 4 คาบ\nเพิ่มน้ำหนักคาบว่างครู 10")
    kinds = [a["action"] for a in r["actions"]]
    assert kinds == ["teacher_unavailable", "teacher_max_per_day", "set_weight"], r
    assert not r["rejected"]
    # nonsense is rejected, not applied
    r2 = assistant.propose(p, "ครูผีสาง ไม่ว่างวันจันทร์")
    assert not r2["actions"] and r2["rejected"]


def test_apply_changes_problem_and_revalidates():
    p = prob()
    w = {"group_gaps": 7}
    tid = next(iter(p.teachers))
    before = len(p.teachers[tid].unavailable)
    done = assistant.apply_actions(p, w, [
        {"action": "teacher_unavailable", "teacher": tid, "slots": "ศ"},
        {"action": "set_weight", "key": "group_gaps", "value": 15},
        {"action": "teacher_max_per_day", "teacher": tid, "value": 999},   # out of range -> ignored
        {"action": "drop_database"},                                        # unknown -> ignored
    ])
    assert len(done) == 2 and w["group_gaps"] == 15
    assert len(p.teachers[tid].unavailable) >= before


def test_llm_output_is_validated_not_trusted(monkeypatch):
    p = prob()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setattr(assistant, "llm_available", lambda: True)   # the default is OFF; this test is about what happens when it is on
    monkeypatch.setattr(assistant, "call_llm", lambda *a, **k: '[{"action":"teacher_unavailable","teacher":"NOPE","slots":"จ"},'
                        '{"action":"set_weight","key":"spread","value":3},{"action":"rm_rf"}]')
    r = assistant.propose(p, "อะไรก็ได้")
    assert r["mode"] == "llm" and [a["action"] for a in r["actions"]] == ["set_weight"] and len(r["rejected"]) == 2


def test_llm_failure_falls_back_to_rules(monkeypatch):
    p = prob()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    def boom(*a, **k): raise RuntimeError("network down")
    monkeypatch.setattr(assistant, "llm_available", lambda: True)
    monkeypatch.setattr(assistant, "call_llm", boom)
    r = assistant.propose(p, "เพิ่มน้ำหนักคาบว่างครู 10")
    assert r["actions"] and r["mode"].startswith("rule")


def login(c):
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200


def test_mapping_endpoint_roundtrip():
    c = TestClient(app); login(c)
    files = [("files", ("teachers.csv", b"id,name\nT1,a\n", "text/csv")), ("files", ("rooms.csv", b"id,capacity\nR1,40\n", "text/csv")),
             ("files", ("groups.csv", b"id,size\nG1,30\n", "text/csv")),
             ("files", ("courses.csv", "code,subj,cls,lecturer,hrs\nC1,x,G1,T1,3\n".encode(), "text/csv"))]
    r = c.post("/api/import", files=files).json()
    assert r["unmapped"] and not r["can_commit"]
    m = {"courses": {"id": "code", "subject": "subj", "group_id": "cls", "teacher_id": "lecturer", "periods": "hrs"}}
    r = c.post("/api/import/mapping", json={"mapping": m}).json()
    assert not r["unmapped"] and r["errors"] == 0 and r["can_commit"], r["issues"]
    assert c.post("/api/import/commit").status_code == 200


def test_assistant_endpoints_and_explain():
    c = TestClient(app); login(c)
    c.get("/api/sample/small"); c.post("/api/import/commit")
    jid = c.post("/api/generate", json={"method": "compare", "seed": 1, "time_limit": 3}).json()["job_id"]
    for _ in range(60):
        if c.get(f"/api/jobs/{jid}").json()["status"] != "running": break
        time.sleep(0.5)
    tid = c.get("/api/problem").json()["data"]["teachers"][0]["name"]
    pr = c.post("/api/assistant/propose", json={"text": f"{tid} ไม่ว่างวันศุกร์"}).json()
    assert pr["actions"], pr
    ap = c.post("/api/assistant/apply", json={"actions": pr["actions"]}).json()
    assert ap["applied"]
    ex = c.get("/api/assistant/explain").json()
    assert "วางได้" in ex["text"]
