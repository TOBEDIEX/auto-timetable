"""Several plans for one chat order: which ways are offered, what each does to whom, and that nothing is changed until one is used."""
import time

import pytest

from app import official, plans, sections_sample
from test_livechat import _college, no_llm, say  # noqa: F401  (no_llm: a fixture)


@pytest.fixture(scope="module")
def off():
    return _college(official.sample_files(), "แผนเจ็ดไฟล์")


@pytest.fixture(scope="module")
def sec():
    return _college([("s.xlsx", sections_sample.workbook("small"))], "แผนตอนเรียน")


@pytest.mark.parametrize("text, rest", [
    ("ครูนภา ไม่ว่างวันศุกร์ เสนอ 3 แผน", "ครูนภา ไม่ว่างวันศุกร์"),
    ("ถ้าครูนภาไม่ว่างวันศุกร์ มีทางเลือกอะไรบ้าง", "ครูนภาไม่ว่างวันศุกร์"),
    ("ปิดห้อง LR01 วันพุธ ขอดูหลายแผนหน่อย", "ปิดห้อง LR01 วันพุธ"),
    ("เสนอ 2-3 แผนให้หน่อย ถ้าครูนภาไม่ว่างวันศุกร์", "ครูนภาไม่ว่างวันศุกร์"),
    ("ครูนภาไม่ว่างวันศุกร์ ทำยังไงดี", "ครูนภาไม่ว่างวันศุกร์"),
    ("มีกี่แผน", ""),
])
def test_asking_for_plans_is_read_apart_from_the_order(text, rest):
    assert plans.asked(text) == (True, rest)


@pytest.mark.parametrize("text", ["เพิ่มครูใหม่ชื่อ กนกวรรณ สายทอง แผนกคณิตศาสตร์", "ครูแผนกช่างไม่ว่างวันศุกร์", "ห้องไหนว่างวันพุธบ่าย"])
def test_a_department_is_not_a_plan(text):
    assert plans.asked(text) == (False, text)


def _try(c, h, commands, pid):
    w = c.post("/api/live/whatif", json={"commands": commands, "plan": pid}, headers=h)
    assert w.status_code == 200, w.text
    w = w.json()
    for _ in range(600):
        if not w["job_id"]:
            break
        j = c.get("/api/jobs/" + w["job_id"], headers=h).json()
        if j["status"] != "running":
            assert j["status"] == "done", j
            break
        time.sleep(0.1)
    return w["draft_id"]


def _busy(c, h):
    """A teacher and a day this teacher really has classes on."""
    all_ = c.get("/api/search", headers=h).json()
    x = all_[0]
    return x["ครู"], x["วัน"]


@pytest.mark.parametrize("kind", ["sec", "off"])
def test_plans_are_tried_compared_used_and_taken_back(kind, request):
    c, h = request.getfixturevalue(kind)
    who, day = _busy(c, h)
    before = c.get("/api/search", headers=h).json()
    r = say(c, h, f"{who} ไม่ว่างวัน{day} เสนอ 3 แผน")
    assert r["type"] == "propose" and r["plans"], r
    ps = c.post("/api/live/plans", json={"commands": r["commands"]}, headers=h).json()["plans"]
    assert [p["id"] for p in ps][0] == "least" and [p["id"] for p in ps][-1] == "fresh" and len(ps) == 3 and ps[1]["id"] in ("cover", "wish")
    ids = [_try(c, h, r["commands"], p["id"]) for p in ps]
    d = c.get("/api/live/plans/compare", params={"ids": ",".join(ids)}, headers=h).json()
    got = {x["id"]: x for x in d["rows"]}
    assert set(got) | {x["id"] for x in d["twins"]} == {p["id"] for p in ps} and d["best"] in got and "least" in got
    assert all(x["conflicts"] == 0 and x["reason"] for x in d["rows"])
    assert got["least"]["moved"] <= got.get("fresh", got["least"])["moved"]
    top = got[d["best"]]
    assert all((top["conflicts"], top["missing"]) <= (x["conflicts"], x["missing"]) for x in d["rows"])
    assert c.get("/api/search", headers=h).json() == before   # trying changes nothing
    a = c.post("/api/shortfall/apply", json={"draft_id": top["draft_id"]}, headers=h)
    assert a.status_code == 200, a.text
    after = c.get("/api/search", headers=h).json()
    assert after != before
    if d["best"] != "wish":
        assert not [x for x in after if x["ครู"] == who and x["วัน"] == day]
    assert c.post("/api/live/undo", headers=h).status_code == 200
    assert c.get("/api/search", headers=h).json() == before


def test_the_plan_before_is_meant_when_only_plans_are_asked_for(sec):
    c, h = sec
    who, day = _busy(c, h)
    r = c.post("/api/live/chat", json={"messages": [{"role": "user", "content": f"{who} ไม่ว่างวัน{day}"}, {"role": "assistant", "content": "จะทำตามนี้"},
                                                    {"role": "user", "content": "มีกี่แผน"}]}, headers=h).json()
    assert r["type"] == "propose" and r["plans"]


def test_an_order_without_choices_has_no_plans(sec):
    c, h = sec
    r = say(c, h, "จัดตารางใหม่ทั้งหมด")
    if r["type"] == "propose":
        assert len(c.post("/api/live/plans", json={"commands": r["commands"]}, headers=h).json()["plans"]) == 1
    r = say(c, h, "ห้องไหนว่างวันพุธบ่าย เสนอ 3 แผน")
    assert r["type"] == "answer" and not r.get("plans")
    assert c.post("/api/live/whatif", json={"commands": [{"action": "regenerate"}], "plan": "cover"}, headers=h).status_code == 409


def test_the_rules_put_a_complete_timetable_before_a_gentle_one():
    f = dict(conflicts=0, missing=0, left=0, teachers=1, groups=1, moved=1, idle=5, late=0)
    best, why = plans.rank([{"id": "least", **f, "missing": 2}, {"id": "cover", **f, "teachers": 3}, {"id": "wish", **f, "left": 2}, {"id": "fresh", **f, "teachers": 9, "idle": 1}])
    assert best == "cover" and "วางไม่ได้ 2 คาบ" in why["least"] and "2 คาบ" in why["wish"] and "กระทบมากกว่า" in why["fresh"]


def test_a_rule_does_not_say_the_word_teacher_twice(sec):
    c, h = sec
    who, day = _busy(c, h)
    assert who.startswith("ครู")
    r = say(c, h, f"{who} ไม่ว่างวัน{day}")
    assert r["commands"][0]["text"].startswith(who + " ไม่ว่าง"), r["commands"]
