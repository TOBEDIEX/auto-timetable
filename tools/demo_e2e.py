"""One full demo run through the real API, no clicking: upload -> clean pass -> timetable -> competition conditions typed in Thai
(offline reader, no LLM needed) -> confirm -> regenerate keeping the old timetable -> rubric -> every export.
Prints a line per stage and a list of anything that was NOT automatic (a question, a refusal, a warning, a stop).

    python tools/demo_e2e.py [sample|fixture|paper|all] [seconds]
"""
import io
import os
import sys
import tempfile
import time
import zipfile

os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())
os.environ.pop("TT_LLM_API_KEY", None)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tests"))
from fastapi.testclient import TestClient

from app import archives, official
from app.main import S, app
from test_joint_paper import paper_files

HERE = os.path.dirname(os.path.abspath(__file__))
which = sys.argv[1] if len(sys.argv) > 1 and __name__ == "__main__" else "all"
secs = float(sys.argv[2]) if len(sys.argv) > 2 and __name__ == "__main__" else 12
SETS = {"sample": official.sample_files,
        "fixture": lambda: archives.expand([("x.rar", open(os.path.join(HERE, "..", "tests", "fixtures", "official_dataset.rar"), "rb").read())])[0],
        "paper": paper_files}
SENTENCES = {"sample": ["ถ้าเป็นไปได้ นักเรียนไม่ควรเรียนเกิน 17.00 น.", "ถ้าเป็นไปได้ ครูคนที่ 2 ต้องการเวลาว่าง วันจันทร์ 08.00-12.00 น."],
             "fixture": ["ถ้าเป็นไปได้ นักเรียนไม่ควรเรียนเกิน 17.00 น."],
             "paper": ["ถ้าเป็นไปได้ นักเรียนไม่ควรเรียนเกิน 17.00 น.", "ถ้าเป็นไปได้ ครูเมธาต้องการเวลาว่าง วันจันทร์ 08.00-12.00 น. และวันศุกร์ 13.00-16.00 น.",
                       "ถ้าเป็นไปได้ ครูประจำ ควรเฉลี่ยจำนวนชั่วโมงสอนให้ใกล้เคียงกัน", "ถ้าเป็นไปได้ ในการเรียนแต่ละวิชา ควรเป็นผู้สอนคนเดียวกัน",
                       "ครูแผนกคอมพิวเตอร์ทุกคนต้องมีชั่วโมงสอนทุกวัน", "วิชาลูกเสือ ครูผู้สอนต้องเป็นครูที่ปรึกษาของห้องนั้นเท่านั้น"]}


def wait(c, jid):   # noqa
    t0 = time.time()
    while time.time() - t0 < 300:
        j = c.get(f"/api/jobs/{jid}").json()
        if j["status"] != "running":
            return j
        time.sleep(0.4)
    raise SystemExit("job never finished")


def run(name):
    manual = []
    c = TestClient(app)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    files = SETS[name]()
    t0 = time.time()
    r = c.post("/api/auto/import", files=[("files", (n, d, "text/csv")) for n, d in files], data={"start": "true", "quality": "fast"})
    up = r.json()
    print(f"[{name}] 1 upload      : {r.status_code} clean={up.get('clean')} fixes={up['fixes']['total']} gate={up['gate']['tier']} job={'started' if up.get('job_id') else 'none'} ({time.time() - t0:.1f}s)")
    if not up.get("clean"):
        manual.append("upload was not clean: " + str([g['kind'] for g in up['fixes']['groups']]))
    if up.get("needs_ack") or up.get("stopped"):
        manual.append(f"upload needs a person (ack={up.get('needs_ack')} stopped={up.get('stopped')})")
        return manual
    j = wait(c, up["job_id"])
    rep = c.get("/api/report").json()
    v = rep["verification"]
    print(f"[{name}] 2 timetable   : {j['status']} placed={rep['metrics']['placed_periods']}/{rep['metrics'].get('demand_periods', '?')} conflicts={v['conflicts']} ok={v['ok']}")
    if not v["ok"]:
        manual.append("first timetable failed the independent verifier")
    for text in SENTENCES[name]:
        chat = c.post("/api/assistant/chat", json={"messages": [{"role": "user", "content": text}]}).json()
        acts = chat.get("actions") or []
        warn = [a["warn"] for a in acts if a.get("warn")]
        print(f"[{name}] 3 chat        : '{text[:44]}…' -> {chat['type']} {[a['action'] for a in acts]} warn={len(warn)}")
        if chat["type"] != "propose" or not acts:
            manual.append(f"chat did not propose for: {text}")
            continue
        if warn:
            manual.append(f"chat warned on: {text} -> {warn[0][:80]}")
        a = c.post("/api/assistant/apply", json={"actions": [x for x in acts if not x.get("warn")] or acts}).json()
        if not a.get("applied") and not all("มีอยู่แล้ว" in s for s in a.get("skipped") or ["x"]):   # "already there" is fine: the file said it first
            manual.append(f"apply did nothing for: {text} {a.get('skipped')}")
    g = c.post("/api/generate", json={"method": "cpsat", "seed": 42, "time_limit": secs, "quality": "normal", "stable": True})
    if g.status_code != 200:
        manual.append(f"regenerate refused {g.status_code}: {g.json()['detail'][:80]}")
        return manual
    j2 = wait(c, g.json()["job_id"])
    rep = c.get("/api/report").json()
    v = rep["verification"]
    rb = rep["rubric"]["summary"]
    print(f"[{name}] 4 regenerate  : {j2['status']} moved={j2['changes']['moved']}/{j2['changes']['total']} conflicts={v['conflicts']} ok={v['ok']} rubric ok={rb.get('ok')}/{rb.get('total')} violate={[(i['n'], i['status']) for i in rep['rubric']['items'] if i['status'] == 'violate']}")
    if not v["ok"]:
        manual.append("regenerated timetable failed the verifier")
    for fmt in ("csv", "xlsx", "official", "pdf"):
        e = c.get(f"/api/export/{fmt}")
        print(f"[{name}] 5 export {fmt:8}: {e.status_code} {len(e.content):,} bytes")
        if e.status_code != 200 or not e.content:
            manual.append(f"export {fmt} failed")
    return manual


if __name__ == "__main__":
    todo = list(SETS) if which == "all" else [which]
    bad = {}
    for n in todo:
        bad[n] = run(n)
    print("\n== NOT automatic ==")
    for n, m in bad.items():
        print(n, "->", "nothing, fully automatic" if not m else "")
        for x in m:
            print("   -", x)
