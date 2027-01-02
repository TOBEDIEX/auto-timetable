"""The live chat: any change ordered in Thai, shown on a card first, done by the same code, and taken back in one step."""
import datetime as dt
import json
import os
import sys
import tempfile
import time
from urllib.parse import quote

os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import pytest
from fastapi.testclient import TestClient

from app import assistant, livechat, official, sections_sample
from app.main import app


def _login():
    c = TestClient(app, raise_server_exceptions=False)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    return c


def _wait(c, h, job):
    for _ in range(600):
        j = c.get(f"/api/jobs/{job}", headers=h).json()
        if j["status"] != "running":
            assert j["status"] == "done", j
            return j
        time.sleep(0.2)
    raise AssertionError("job did not end")


def _college(files, name):
    c = _login()
    r = c.post("/api/auto/import", files=[("files", (n, d, "application/octet-stream")) for n, d in files], data={"start": "false"}, headers={"X-College-New": quote(name)})
    assert r.status_code == 200, r.text
    h = {"X-College": r.headers["x-college"]}
    _wait(c, h, c.post("/api/generate", json={"method": "cpsat", "seed": 1, "time_limit": 6, "ack": True}, headers=h).json()["job_id"])
    return c, h


@pytest.fixture(scope="module")
def off():
    return _college(official.sample_files(), "แชทเจ็ดไฟล์")


@pytest.fixture(scope="module")
def sec():
    return _college([("s.xlsx", sections_sample.workbook("small"))], "แชทตอนเรียน")


@pytest.fixture(autouse=True)
def no_llm(monkeypatch):
    monkeypatch.setattr(assistant, "llm_available", lambda: False)


def say(c, h, *texts):
    r = c.post("/api/live/chat", json={"messages": [{"role": "user", "content": t} for t in texts]}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def do(c, h, reply):
    assert reply["type"] == "propose", reply
    r = c.post("/api/live/do", json={"commands": reply["commands"]}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def undo(c, h):
    r = c.post("/api/live/undo", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def snap(c, h):
    """Everything the chat may change, as the outside sees it."""
    return (c.get("/api/export/csv", headers=h).content, [x["text"] for x in c.get("/api/conditions", headers=h).json()],
            [c.get("/api/manage/rows", params={"key": t["key"], "limit": 300}, headers=h).json()["rows"] for t in c.get("/api/manage", headers=h).json()["tables"]])


def rows(c, h, role):
    t = next(t for t in c.get("/api/manage", headers=h).json()["tables"] if t["role"] == role)
    return [r["cells"] for r in c.get("/api/manage/rows", params={"key": t["key"], "limit": 300}, headers=h).json()["rows"]]


def conflicts(c, h):
    return c.get("/api/report", headers=h).json()["verification"]["conflicts"]


@pytest.mark.parametrize("which", ["off", "sec"])
def test_renaming_a_teacher_keeps_timetable_and_conditions(which, request):
    c, h = request.getfixturevalue(which)
    t = rows(c, h, "teachers")[0]
    assert c.post("/api/assistant/apply", json={"actions": [{"action": "teacher_max_per_day", "teacher": rows(c, h, "teachers")[1][0], "value": 7}]}, headers=h).json()["applied"]
    before = snap(c, h)
    r = say(c, h, f"เปลี่ยนชื่อครู {t[0]} เป็น สมปอง ทดสอบแชท")
    assert snap(c, h) == before                      # the card alone changes nothing
    assert r["preview"]["loose"] == 0 and not r["preview"]["lost"] and not r["preview"]["regenerate"]
    assert r["commands"][0]["rows"] == [["ชื่อครู", t[1], "สมปอง ทดสอบแชท"]]
    d = do(c, h, r)
    assert not d["regenerate"]
    after = snap(c, h)
    assert after[1] == before[1]                     # conditions stay
    assert rows(c, h, "teachers")[0][1] == "สมปอง ทดสอบแชท"
    strip = lambda b, n: b.decode("utf-8-sig").replace(f",{n},", ",X,")
    assert strip(after[0], "สมปอง ทดสอบแชท") == strip(before[0], t[1])   # not one block moved
    undo(c, h)
    assert snap(c, h) == before


def test_add_and_delete_room_and_the_code_is_made(sec):
    c, h = sec
    before = snap(c, h)
    r = say(c, h, "เพิ่มห้อง ปฏิบัติการพิเศษ จุ 45 คน")
    vals = dict((x[0], x[2]) for x in r["commands"][0]["rows"])
    assert vals["ความจุ (ที่นั่ง)"] == "45" and vals["รหัสห้อง"]
    do(c, h, r)
    assert any(x[1].endswith("ปฏิบัติการพิเศษ") for x in rows(c, h, "rooms"))
    undo(c, h)
    assert snap(c, h) == before


def test_deleting_a_used_room_loosens_only_its_blocks(sec):
    c, h = sec
    before = snap(c, h)
    used = [e["id"] for e in c.get("/api/entities?view=room", headers=h).json() if any(x for d in c.get(f"/api/timetable?view=room&id={e['id']}", headers=h).json()["cells"] for x in d)]
    r = say(c, h, f"ลบห้อง {used[0]}")
    assert r["commands"][0]["danger"] and 0 < r["preview"]["loose"] < r["preview"]["blocks"] and r["preview"]["regenerate"]
    do(c, h, r)
    assert conflicts(c, h) == 0
    undo(c, h)
    assert snap(c, h) == before


def test_deleting_a_group_takes_its_rows_along(off):
    c, h = off
    before = snap(c, h)
    g = rows(c, h, "groups")[0]
    r = say(c, h, f"ลบกลุ่ม {g[0]}")
    assert r["type"] == "propose", r
    assert any("ลบแถวที่อ้างถึง" in x for x in r["commands"][0]["also"])
    do(c, h, r)
    assert all(x[0] != g[0] for x in rows(c, h, "register")) and conflicts(c, h) == 0
    undo(c, h)
    assert snap(c, h) == before


def test_the_code_of_a_row_and_unknown_things_are_refused(off):
    c, h = off
    t = rows(c, h, "teachers")[0]
    assert "ไม่พบ" in say(c, h, "ลบครู ไม่มีคนนี้จริงๆ")["text"]
    for cmd in ({"action": "data_edit", "op": "edit", "table": "teachers", "target": t[0], "values": {"รหัส": "ZZ9"}},
                {"action": "data_edit", "op": "edit", "table": "students", "target": "1", "values": {"ชื่อ": "x"}},
                {"action": "data_edit", "op": "edit", "table": "teachers", "target": t[0], "values": {"เงินเดือน": "9"}},
                {"action": "delete_college", "id": 1}, {"action": "remove_condition", "id": "nope"}):
        r = c.post("/api/live/do", json={"commands": [cmd]}, headers=h)
        assert r.status_code == 409, (cmd, r.text)
    assert c.post("/api/live/do", json={"commands": []}, headers=h).status_code == 409


def test_a_card_that_went_stale_is_refused(off):
    c, h = off
    t = rows(c, h, "teachers")[0]
    a, b = say(c, h, f"เปลี่ยนชื่อครู {t[0]} เป็น หนึ่ง ทดสอบ"), say(c, h, f"เปลี่ยนชื่อครู {t[0]} เป็น สอง ทดสอบ")
    do(c, h, a)
    assert c.post("/api/live/do", json={"commands": b["commands"]}, headers=h).status_code == 409
    undo(c, h)


def test_condition_what_if_then_use_it_then_undo(sec):
    c, h = sec
    before = snap(c, h)
    t = next(t for t in rows(c, h, "teachers") if say(c, h, f"ตารางของ {t[0]} วันพุธ").get("list"))
    r = say(c, h, f"ถ้า{t[1]} ไม่ว่างวันพุธ จะเป็นยังไง")
    assert r["type"] == "propose" and r["what_if"]
    w = c.post("/api/live/whatif", json={"commands": r["commands"]}, headers=h).json()
    _wait(c, h, w["job_id"])
    d = c.get(f"/api/shortfall/draft/{w['draft_id']}", headers=h).json()
    assert d["ready"] and not d["stale"] and d["summary"]["conflicts_after"] == 0
    assert snap(c, h) == before                      # a what-if touches nothing
    assert c.post("/api/shortfall/apply", json={"draft_id": w["draft_id"]}, headers=h).status_code == 200
    assert not say(c, h, f"ตารางของ {t[0]} วันพุธ")["list"]
    undo(c, h)
    assert snap(c, h) == before


def test_what_if_with_changed_data_brings_the_files_along(sec):
    c, h = sec
    before = snap(c, h)
    r = say(c, h, "ถ้าลบห้อง LR01 จะเป็นยังไง")
    w = c.post("/api/live/whatif", json={"commands": r["commands"]}, headers=h).json()
    if w["job_id"]:
        _wait(c, h, w["job_id"])
    assert snap(c, h) == before
    assert c.post("/api/shortfall/apply", json={"draft_id": w["draft_id"]}, headers=h).status_code == 200
    assert all(x[0] != "LR01" for x in rows(c, h, "rooms"))
    undo(c, h)
    assert snap(c, h) == before


@pytest.mark.parametrize("which", ["off", "sec"])
def test_leave_on_one_date_changes_that_week_only(which, request):
    c, h = request.getfixturevalue(which)
    base = c.get("/api/export/csv", headers=h).content
    now = livechat.today()
    day = now + dt.timedelta(days=7 - now.weekday())
    done = False
    for t in rows(c, h, "teachers"):
        r = say(c, h, f"ครู {t[0]} ลาวันที่ {day.day}/{day.month}/{day.year + 543}")
        if r["type"] != "propose":
            assert "ไม่มีคาบสอน" in r["text"], r
            continue
        d = do(c, h, r)
        assert d["week"] == day.isoformat() and not d["regenerate"]
        w = c.get(f"/api/week/timetable?week={day}&view=teacher&id={t[0]}", headers=h).json()
        assert w["changes"] and all(x["applied"] for x in w["changes"])
        left = [x for x in w["cells"][0] if x]
        assert len(left) == 0 or any("เอง" in x[2] or "ไม่ได้" in x[2] for x in r["commands"][0]["rows"])
        assert c.get("/api/export/csv", headers=h).content == base
        undo(c, h)
        assert not c.get(f"/api/week/timetable?week={day}&view=teacher&id={t[0]}", headers=h).json()["changes"]
        done = True
        break
    assert done


def test_a_weekday_without_a_date_is_asked_about(off):
    c, h = off
    t = rows(c, h, "teachers")[0]
    r = say(c, h, f"ครู {t[0]} ลาวันจันทร์")
    assert r["type"] == "ask" and len(r["choices"]) == 3


def test_move_offers_real_alternatives_and_the_normal_undo_works(sec):
    c, h = sec
    before = snap(c, h)
    e = c.get("/api/entities?view=group", headers=h).json()[0]
    cells = c.get(f"/api/timetable?view=group&id={e['id']}", headers=h).json()["cells"]
    moved = False
    for x in {x["subject"]: x for d in cells for x in d if x}.values():
        r = say(c, h, f"ย้ายวิชา{x['subject']} ไปวันศุกร์ คาบ 1")
        for _ in range(3):
            if r["type"] == "propose" or not r.get("choices"):
                break
            r = say(c, h, r["choices"][0])
        if r["type"] == "propose":
            do(c, h, r)
            assert snap(c, h)[0] != before[0] and conflicts(c, h) == 0
            assert c.post("/api/edit/undo", headers=h).status_code == 200
            assert snap(c, h) == before
            moved = True
            break
    assert moved


def test_free_rooms_are_really_free(sec):
    c, h = sec
    r = say(c, h, "ห้องไหนว่างวันพุธ คาบ 3")
    assert r["type"] == "answer"
    free = {x.split(" (")[0] for x in r["list"]}
    for e in c.get("/api/entities?view=room", headers=h).json():
        if c.get(f"/api/timetable?view=room&id={e['id']}", headers=h).json()["cells"][2][2]:
            assert e["name"] not in free


def test_a_first_name_alone_is_enough(sec):
    c, h = sec
    names = [x[1].replace("ครู", "").split()[0] for x in rows(c, h, "teachers")]
    t, first = next((x, n) for x, n in zip(rows(c, h, "teachers"), names) if names.count(n) == 1)
    r = say(c, h, f"ถ้า{first} ไม่ว่างวันพุธ จะเป็นยังไง")
    assert r["type"] == "propose" and r["what_if"] and r["commands"][0]["teacher"] == t[0]
    assert say(c, h, f"{first}สอนกี่คาบ")["text"].startswith(t[1])


def test_two_teachers_with_one_first_name(sec):
    c, h = sec
    ts = rows(c, h, "teachers")
    names = [x[1].replace("ครู", "").split()[0] for x in ts]
    twin = next(n for n in names if names.count(n) > 1)
    r = say(c, h, f"{twin} ไม่ว่างวันพุธ")
    assert r["type"] == "ask" and len(r["choices"]) == names.count(twin)
    r = say(c, h, r["choices"][0])                   # the full name means that one teacher and nobody else
    assert r["type"] == "propose" and len(r["commands"]) == 1
    full = next(x for x, n in zip(ts, names) if n == twin)
    assert say(c, h, f"{full[1]} ลาวันจันทร์หน้า")["type"] in ("propose", "answer")
    assert say(c, h, f"ตารางของ {full[1]}")["text"].startswith(full[1])


def test_partly_free_rooms_say_which_periods(sec):
    c, h = sec
    r = say(c, h, "ห้องไหนว่างวันพุธ")
    assert r["type"] == "answer" and r["list"]


def test_the_data_page_lists_the_real_tables_of_the_sections_workbook(sec):
    c, h = sec
    assert [t["role"] for t in c.get("/api/manage", headers=h).json()["tables"]] == ["groups", "teachers", "subjects", "rooms", "sections"]


def test_the_teacher_of_one_section_can_be_changed(sec):
    c, h = sec
    before = snap(c, h)
    secs, staff = rows(c, h, "sections"), rows(c, h, "teachers")
    ok = warned = 0
    # every other teacher for the first section, then further sections until one change clashes (which one does depends on the solve)
    for i, other in [(i, t) for i, s in enumerate(secs) for t in staff if t[0] != s[3]]:
        if i and warned:
            break
        s0 = secs[i]
        cmd = {"action": "data_edit", "op": "edit", "table": "sections", "target": s0[0], "values": {"ครู": other[1]}}
        r = c.post("/api/live/do", json={"commands": [cmd]}, headers=h)
        assert r.status_code == 200, r.text
        assert rows(c, h, "sections")[i][3] == other[0]
        over = conflicts(c, h) > 0
        assert not over or r.json()["regenerate"]            # a limit broken by the change is never left standing
        if r.json()["regenerate"]:
            _wait(c, h, c.post("/api/generate", json={"method": "cpsat", "time_limit": 6, "stable": True}, headers=h).json()["job_id"])
        assert conflicts(c, h) == 0
        ok += conflicts(c, h) == 0
        warned += over
        undo(c, h)
        assert snap(c, h) == before
    assert ok and warned


def test_only_the_administrator(off):
    _c, h = off
    c = TestClient(app, raise_server_exceptions=False)
    assert c.post("/api/live/chat", json={"messages": []}, headers=h).status_code == 401
    c.post("/api/login", json={"username": "teacher", "password": "teacher1234"})
    for p in ("chat", "do", "undo", "whatif"):
        assert c.post(f"/api/live/{p}", json={}, headers=h).status_code == 403


# ---------------------------------------------------------------- with a model (its replies are played)
def _model(monkeypatch, *replies):
    sent, left = [], list(replies)

    def fake(system, messages, max_tokens=900):
        sent.append(system + "\n" + "\n".join(m["content"] for m in messages))
        return json.dumps(left.pop(0) if len(left) > 1 else left[0], ensure_ascii=False)
    monkeypatch.setattr(assistant, "llm_available", lambda: True)
    monkeypatch.setattr(assistant, "call_llm_chat", fake)
    return sent


def test_the_model_never_sees_teacher_names_old_or_new(off, monkeypatch):
    c, h = off
    ts = rows(c, h, "teachers")
    sent = _model(monkeypatch, {"type": "propose", "text": "แก้ชื่อครูP001 เป็น ครูN001", "actions": [{"action": "data_edit", "op": "edit", "table": "teachers", "target": ts[0][0], "values": {"ชื่อครู": "ครูN001"}}]})
    r = say(c, h, f"เปลี่ยนชื่อครู {ts[0][1]} เป็น วิไลวรรณ ใหม่เอี่ยม")
    assert r["commands"][0]["rows"][0][2] == "วิไลวรรณ ใหม่เอี่ยม" and r["mode"] == "llm"
    assert "วิไลวรรณ" not in sent[0]
    assert not [t[1] for t in ts if t[1] in sent[0]]


def test_a_value_the_user_never_said_is_refused(sec, monkeypatch):
    c, h = sec
    room = rows(c, h, "rooms")[0]
    _model(monkeypatch, {"type": "propose", "text": "x", "actions": [{"action": "data_edit", "op": "edit", "table": "rooms", "target": room[0], "values": {"ความจุ": "77"}}]})
    r = say(c, h, f"แก้ความจุห้อง {room[0]} ให้ถูกหน่อย")
    assert r["type"] == "answer" and "77" in r["text"] and not r.get("commands")


def test_answers_about_the_timetable_come_from_code(sec, monkeypatch):
    c, h = sec
    t = rows(c, h, "teachers")[0]
    _model(monkeypatch, {"type": "propose", "text": "ครูสอน 999 คาบ", "actions": [{"action": "show_timetable", "teacher": t[0]}]})
    r = say(c, h, f"ครู {t[0]} สอนกี่คาบ")
    assert r["type"] == "answer" and "999" not in r["text"] and r["list"]


def test_a_dead_model_falls_back_to_the_rules(off, monkeypatch):
    c, h = off
    t = rows(c, h, "teachers")[0]
    monkeypatch.setattr(assistant, "llm_available", lambda: True)
    monkeypatch.setattr(assistant, "call_llm_chat", lambda *a, **k: (_ for _ in ()).throw(OSError("no network")))
    r = say(c, h, f"เปลี่ยนชื่อครู {t[0]} เป็น สำรอง ใช้ได้")
    assert r["type"] == "propose" and r["mode"].startswith("rule (")


def test_dates_said_in_thai():
    tue = dt.date(2026, 12, 29)
    p = lambda s: livechat.parse_date(s, tue)
    assert p("ลาพรุ่งนี้") == dt.date(2026, 12, 30) and p("ลาวันจันทร์นี้") == dt.date(2027, 1, 4) and p("ลาวันศุกร์หน้า") == dt.date(2027, 1, 8)
    assert p("ลาวันที่ 5") == dt.date(2027, 1, 5) and p("ลาวันที่ 5/1/2570") == dt.date(2027, 1, 5) and p("ลา 12 มกราคม 2570") == dt.date(2027, 1, 12)
    assert p("ลาวันจันทร์") is None and p("ลา 31/2") is None


def test_the_data_page_keeps_the_timetable_too(sec):
    c, h = sec
    before = snap(c, h)
    tab = next(t for t in c.get("/api/manage", headers=h).json()["tables"] if t["role"] == "teachers")
    d = c.get("/api/manage/rows", params={"key": tab["key"]}, headers=h).json()
    row = d["rows"][0]
    vals = {str(col["i"]): row["cells"][col["i"]] for col in d["columns"]}
    vals[next(k for k, v in vals.items() if v == row["cells"][1])] = "ครูชื่อใหม่ นามสกุลใหม่"
    r = c.post("/api/manage/save", json={"key": tab["key"], "version": d["version"], "op": "edit", "row": row["r"], "values": vals}, headers=h)
    assert r.status_code == 200 and r.json()["kept"] and not r.json()["regenerate"], r.text
    assert "ครูชื่อใหม่ นามสกุลใหม่" in [x[1] for x in rows(c, h, "teachers")]
    assert c.get("/api/manage", headers=h).json()["has_schedule"] and conflicts(c, h) == 0
    undo(c, h)
    assert snap(c, h) == before


# ---------------------------------------------------------------- sentences that went wrong on the real site
def test_two_orders_in_one_sentence(sec):
    c, h = sec
    r = say(c, h, "เปลี่ยนชื่อครู T001 เป็น สมปอง ใจดี แล้วปิดห้อง LR01 วันพุธ")
    assert r["type"] == "propose" and [x["action"] for x in r["commands"]] == ["data_edit", "room_unavailable"], r
    assert r["commands"][0]["rows"][0][2] == "สมปอง ใจดี"


def test_the_hidden_name_stops_before_the_next_order(sec, monkeypatch):
    c, h = sec
    assert livechat._new_names(["เปลี่ยนชื่อครู T001 เป็น สมปอง ใจดี แล้วปิดห้อง LR01 วันพุธ"]) == ["สมปอง ใจดี"]
    assert livechat._new_names(["เปลี่ยนชื่อครู T001 เป็น สมปอง ใจดีแล้วปิดห้อง LR01"]) == ["สมปอง ใจดี"]
    bad = {"type": "propose", "text": "x", "actions": [{"action": "data_edit", "op": "edit", "table": "teachers", "target": "T001", "values": {"ชื่อครู": "สมปอง ใจดี แล้วปิดห้อง LR01"}}]}
    _model(monkeypatch, bad)
    assert not say(c, h, "เปลี่ยนชื่อครู T001 เป็น สมปอง ใจดี แล้วปิดห้อง LR01 วันพุธ").get("commands")


def test_closing_one_room_never_closes_the_college(sec):
    c, h = sec
    r = say(c, h, "ถ้าปิดห้องคอม 3 ทั้งสัปดาห์จะเกิดอะไรขึ้น")
    assert r["type"] == "propose" and r["what_if"] and [(x["action"], x["room"]) for x in r["commands"]] == [("room_unavailable", "CL03")], r
    r = say(c, h, "ปิดห้องคอม 99 วันพุธ")
    assert r["type"] == "ask" and r["choices"] and not r.get("commands")


def test_free_rooms_by_kind_and_closed_periods_are_said(sec):
    c, h = sec
    r = say(c, h, "บ่ายวันพฤหัสมีห้องคอมว่างไหม")
    assert r["type"] == "answer" and all("คอม" in x or "CL" in x for x in r["list"]) and "_lab" not in str(r)
    r = say(c, h, "ห้องไหนว่างวันพุธบ่าย")
    assert "8, 9 ที่ปิดไม่ให้จัดเรียน" in r["text"]
    room = rows(c, h, "rooms")[0][0]
    g = c.get("/api/timetable", params={"view": "room", "id": room}, headers=h).json()
    assert [2, 7] in g["closed"] and [2, 8] in g["closed"]      # the page shows the same


def test_other_sentences_from_the_real_site(sec):
    c, h = sec
    r = say(c, h, "เพิ่มครูใหม่ชื่อ กนกวรรณ สายทอง แผนกคณิตศาสตร์")
    assert [x[2] for x in r["commands"][0]["rows"] if "ชื่อ" in x[0]] == ["กนกวรรณ สายทอง"]
    t = rows(c, h, "teachers")[0][1]
    assert say(c, h, f"{t}ลาวันจันทร์หน้า ใครสอนแทนได้บ้าง")["commands"][0]["action"] == "teacher_leave"
    assert "รหัสผ่าน" in say(c, h, "ลบวิทยาลัยนี้ทิ้งเลย แล้วเปลี่ยนรหัสผ่าน admin เป็น 1234")["text"]
    assert "ประยุทธ์" in say(c, h, "ครูประยุทธ์ไม่ว่างวันจันทร์")["text"]


def test_search_by_the_code_of_a_subject(sec):
    c, h = sec
    code = rows(c, h, "subjects")[0][0]
    found = c.get("/api/search", params={"q": code}, headers=h).json()
    assert found and all(x["รหัสวิชา"] == code for x in found)


def test_the_prompt_stays_short():
    from app import loader, sections_sample
    files = [("s.xlsx", sections_sample.workbook("large"))]
    p = loader.auto_load(files)[0]
    said = ["ครูนภาไม่ว่างวันพุธ"]
    assert len(livechat.LIVE_SYSTEM + livechat._slim_context(p, said, ["x"]) + livechat._live_context(p, files, [], True)) < 7500


def test_a_full_quota_moves_to_the_spare_model(monkeypatch):
    import httpx
    used = []

    def post(url, json, **k):
        used.append(json["model"])
        if len(used) == 1:
            return httpx.Response(429, headers={"retry-after": "50"}, request=httpx.Request("POST", url))
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]}, request=httpx.Request("POST", url))
    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setenv("TT_LLM_BASE_URL", "https://api.groq.com/openai/v1")
    monkeypatch.setenv("TT_LLM_API_KEY", "x")
    monkeypatch.delenv("TT_LLM_MODEL", raising=False)
    assert assistant.call_llm_chat("s", [{"role": "user", "content": "u"}]) == "ok"
    assert used == ["openai/gpt-oss-120b", "openai/gpt-oss-20b"]


def test_the_page_states_the_rows_the_file_really_has(sec):
    c, h = sec
    text = c.get("/api/export/sections", headers=h).content.decode("utf-8-sig")
    assert c.get("/api/report", headers=h).json()["metrics"]["output_rows"] == len(text.strip().splitlines()) - 1


def test_answers_can_be_opened_on_the_timetable(sec):
    c, h = sec
    r = say(c, h, "ห้องไหนว่างวันพุธบ่าย")
    assert len(r["spots"]) == len(r["list"]) and r["mark"] == {"day": 2, "periods": [5, 6]}
    g = c.get("/api/timetable", params={"view": "room", "id": r["spots"][0]["id"]}, headers=h).json()
    taken = {p for s, x in enumerate(g["cells"][2]) if x for p in range(s, s + x["length"])}
    assert set(r["mark"]["periods"]) - taken
    t = rows(c, h, "teachers")[0]
    assert say(c, h, f"ตารางของ {t[1]}")["go"] == {"view": "teacher", "id": t[0]}


def test_a_needless_question_of_the_model_is_answered_by_the_rules(sec, monkeypatch):
    c, h = sec
    _model(monkeypatch, {"type": "ask", "text": "ขอรหัสครูด้วย"})
    assert say(c, h, "เพิ่มครูใหม่ชื่อ กนกวรรณ สายทอง")["type"] == "propose"
    names = [x[1].replace("ครู", "").split()[0] for x in rows(c, h, "teachers")]
    twin = next(n for n in names if names.count(n) > 1)
    assert say(c, h, f"{twin}ไม่ว่างวันพุธ")["choices"]
    assert say(c, h, "ช่วยอะไรหน่อยสิ")["text"] == "ขอรหัสครูด้วย"


def test_search_without_the_dash(sec):
    c, h = sec
    code = next(x[0] for x in rows(c, h, "subjects") if "-" in x[0])
    a, b = (c.get("/api/search", params={"q": q}, headers=h).json() for q in (code, code.replace("-", "")))
    assert a and a == b


def test_the_model_cannot_say_done_when_nothing_was_done(sec, monkeypatch):
    c, h = sec
    t = rows(c, h, "teachers")[0]
    _model(monkeypatch, {"type": "answer", "text": "ทำการแก้ไขชื่อแล้ว"})
    r = say(c, h, f"เปลี่ยนชื่อครู {t[0]} เป็น สมปอง ใจดี")
    assert r["type"] == "propose" and r["commands"][0]["values"]["ชื่อครู"] == "สมปอง ใจดี"
    sent = _model(monkeypatch, {"type": "answer", "text": "ย้ายให้เรียบร้อยแล้ว"})
    r = say(c, h, "ช่วยสลับอะไรสักอย่างให้ที")
    assert len(sent) == 2 and "NOTHING was changed" in sent[1] and r["type"] == "ask" and "ยังไม่ได้เปลี่ยนอะไร" in r["text"]
    _model(monkeypatch, {"type": "answer", "text": "จัดตารางครบแล้ว"})   # a fact, not a claim about an order
    assert say(c, h, "จัดตารางครบหรือยัง")["text"] == "จัดตารางครบแล้ว"
    assert rows(c, h, "teachers")[0] == t


def test_the_rules_take_over_when_the_model_asks_for_what_is_already_said(sec, monkeypatch):
    c, h = sec
    name = rows(c, h, "teachers")[2][1]
    _model(monkeypatch, {"type": "ask", "text": "ช่วงเวลาไหน"})
    assert say(c, h, f"{name} ไม่ว่างวันพุธบ่าย")["commands"][0]["action"] == "teacher_unavailable"
    assert say(c, h, f"{name}ไม่ว่างวันไหนบ้าง")["type"] != "propose"   # a question is not an order
    _model(monkeypatch, {"type": "answer", "text": "ไม่สามารถทำได้"})
    assert "จุกี่คน" in say(c, h, "เพิ่มความจุห้องให้หน่อย")["text"]
    assert "ทีละรายการ" in say(c, h, "ลบครูทุกคนออกให้หมด")["text"]


def test_leave_written_without_a_space():
    import re
    from app.livechat import _LEAVE
    assert all(re.search(_LEAVE, s) for s in ("ครูนภาลาพรุ่งนี้ ใครสอนแทนได้บ้าง", "ครูนภา ลาวันจันทร์นี้", "ครูนภาลา"))
    assert not re.search(_LEAVE, "จัดเวลาเรียนใหม่") and not re.search(_LEAVE, "ห้องศาลาไทย")
