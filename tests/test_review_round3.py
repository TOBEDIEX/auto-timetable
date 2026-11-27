"""Third external review: staged uploads, fix order, wrong ids, contradictory sentences, LLM grounding, header typos."""
import csv
import io
import os
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app import assistant, official, rules_th  # noqa: E402
from app.loader import auto_load  # noqa: E402
from app.main import S, app  # noqa: E402


def _client():
    c = TestClient(app)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    return c


def _up(c, files, **data):
    return c.post("/api/auto/import", files=[("files", (n, d, "text/csv")) for n, d in files], data={"start": "false", **data})


def _sample():
    return dict(official.sample_files())


def _edit_csv(data: bytes, fn) -> bytes:
    rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
    rows = fn(rows)
    b = io.StringIO()
    csv.writer(b, lineterminator="\n").writerows(rows)
    return b.getvalue().encode()


def _errors(r):
    return [f["message"] + " | " + f.get("fix", "") for f in r.json()["findings"] if f["level"] == "error"]


# ---------------------------------------------------------------- 1. add the missing files one at a time
def test_missing_files_can_be_added_one_by_one_and_the_set_is_remembered():
    c = _client()
    fs = _sample()
    part = [(n, d) for n, d in fs.items() if n not in ("teacher.csv", "student_group.csv")]
    r = _up(c, part)
    assert r.status_code == 422
    d = r.json()["detail"]
    assert "teacher.csv" in d and "student_group.csv" in d and "กลุ่มเรียน" in d and "รายชื่อนักเรียน" in d   # says what the file is
    r = _up(c, [("teacher.csv", fs["teacher.csv"])])
    assert r.status_code == 422
    d = r.json()["detail"]
    assert "student_group.csv" in d and "teacher.csv" not in d.split("ขาด")[-1] and "จำ" in d      # remembers the first set
    r = _up(c, [("student_group.csv", fs["student_group.csv"])])
    assert r.status_code == 200, r.text
    assert r.json()["summary"]["courses"] > 0
    # once loaded the staged set is gone: a lone file is judged on its own again
    assert _up(c, [("teacher.csv", fs["teacher.csv"])]).status_code == 422


def test_a_complete_new_upload_ignores_the_remembered_one():
    c = _client()
    fs = _sample()
    assert _up(c, [(n, d) for n, d in fs.items() if n != "teacher.csv"]).status_code == 422
    assert _up(c, list(fs.items())).status_code == 200


# ---------------------------------------------------------------- 2. say the real cause first
def test_unknown_subject_in_register_names_the_register_fix_and_not_teach():
    c = _client()
    fs = _sample()
    fs["register.csv"] = fs["register.csv"].rstrip(b"\n") + b"\nG1,UNKNOWN1\n"
    r = _up(c, list(fs.items()))
    errs = _errors(r)
    assert any("UNKNOWN1" in e and "register.csv" in e and "subject.csv" in e for e in errs), errs
    bad = [f for f in r.json()["findings"] if f["level"] == "error" and f["file"] == "teach.csv" and "UNKNOWN1" in f["message"]]
    assert not bad, bad      # nobody can teach a subject that does not exist yet: the teach.csv finding must not appear


# ---------------------------------------------------------------- 3. a wrong id must not pass quietly
def test_teacher_id_typo_that_leaves_a_subject_without_teachers_blocks_the_start():
    c = _client()
    fs = _sample()
    sid = auto_load(list(fs.items()))[0].courses[next(iter(auto_load(list(fs.items()))[0].courses))].code
    fs["teach.csv"] = _edit_csv(fs["teach.csv"], lambda rows: [[("T01X" if (i and r[1] == sid) else r[0]), r[1]] for i, r in enumerate(rows)])
    r = _up(c, list(fs.items()))
    errs = _errors(r)
    assert any(sid in e and "T01X" in e for e in errs), errs
    body = {"method": "cpsat", "seed": 1, "time_limit": 3, "quality": "fast"}
    g = c.post("/api/generate", json=body)
    assert g.status_code == 409


def test_unknown_group_in_register_is_an_error_naming_the_row_and_makes_the_result_incomplete():
    fs = _sample()
    fs["register.csv"] = _edit_csv(fs["register.csv"], lambda rows: [rows[0]] + [["G99" if i == 1 else r[0], r[1]] for i, r in enumerate(rows[1:], start=1)])
    prob, _ = auto_load(list(fs.items()))
    assert "G99" not in prob.groups, "a typo must not create an invented class"
    assert any("G99" in s and "register.csv" in s and "แถว 2" in s for s in prob.skipped), prob.skipped
    c = _client()
    r = _up(c, list(fs.items()))
    assert any("G99" in e and "register.csv" in e and "student_group.csv" in e for e in _errors(r)), _errors(r)
    from app.agent import run_agent
    run = run_agent(prob, "cpsat", 1, 3)
    cov = next(x for x in run.verification["checks"] if x["key"] == "coverage")
    assert cov["ok"] is False and any("G99" in d for d in cov["details"])


# ---------------------------------------------------------------- 4. contradictory / partly unreadable sentences
@pytest.fixture(scope="module")
def prob():
    return auto_load(__import__("app.sample", fromlist=["x"]).sample_files("small"))[0]


def test_available_day_is_not_blocked(prob):
    acts, need = rules_th.parse(prob, "ครูวิชัยว่างวันจันทร์ แต่ไม่ว่างวันศุกร์")
    days = [d for a in acts for d in a.get("days", [])]
    assert days == ["ศุกร์"], (acts, need)


def test_free_only_on_one_day_means_the_other_days_are_closed(prob):
    acts, _ = rules_th.parse(prob, "ครูวิชัยว่างเฉพาะวันจันทร์")
    assert acts and acts[0]["action"] == "teacher_unavailable" and set(acts[0]["days"]) == {"อังคาร", "พุธ", "พฤหัสบดี", "ศุกร์"}


def test_a_line_that_cannot_be_read_is_reported_not_silently_dropped(prob):
    acts, need, skipped = rules_th.parse_ex(prob, "ครูวิชัยไม่ว่างวันศุกร์\nครูวิชยไม่ว่างวันจันทร์")
    assert len(acts) == 1 and any("วิชย" in s for s in skipped)
    hist = [{"role": "user", "content": "ครูวิชัยไม่ว่างวันศุกร์\nครูวิชยไม่ว่างวันจันทร์"}]
    out = assistant._rule_chat(prob, hist)
    assert out["type"] == "propose" and "วิชย" in out["text"] and "ข้าม" in out["text"]


# ---------------------------------------------------------------- 5. the model's proposal is checked against what was typed
def _fake_llm(monkeypatch, reply):
    monkeypatch.setattr(assistant, "llm_available", lambda: True)
    monkeypatch.setattr(assistant, "call_llm_chat", lambda *a, **k: reply)


def test_llm_proposal_about_other_people_or_days_is_flagged_and_unchecked(monkeypatch, prob):
    names = [t.name for t in prob.teachers.values()]
    a, b = names[0], names[1]
    reply = '{"type":"propose","text":"ตั้งเงื่อนไข","actions":[{"action":"teacher_unavailable","teacher":"%s","days":["ศุกร์"]}]}' % b
    _fake_llm(monkeypatch, reply)
    out = assistant.chat(prob, [{"role": "user", "content": f"{a}ไม่ว่างวันจันทร์"}])
    assert out["type"] == "propose" and out["actions"]
    w = out["actions"][0].get("warn", "")
    assert b.replace("ครู", "") in w and "ศุกร์" in w, w            # names both the wrong person and the wrong day


def test_llm_proposal_that_matches_the_text_has_no_warning(monkeypatch, prob):
    a = next(iter(prob.teachers.values())).name
    reply = '{"type":"propose","text":"ตั้งเงื่อนไข","actions":[{"action":"teacher_unavailable","teacher":"%s","days":["ศุกร์"]}]}' % a
    _fake_llm(monkeypatch, reply)
    out = assistant.chat(prob, [{"role": "user", "content": f"{a}ไม่ว่างวันศุกร์"}])
    assert out["actions"] and not out["actions"][0].get("warn")


def test_llm_uses_earlier_turns_as_context_for_grounding(monkeypatch, prob):
    a = next(iter(prob.teachers.values())).name
    reply = '{"type":"propose","text":"ตั้งเงื่อนไข","actions":[{"action":"teacher_unavailable","teacher":"%s","days":["ศุกร์"]}]}' % a
    _fake_llm(monkeypatch, reply)
    out = assistant.chat(prob, [{"role": "user", "content": f"{a}ไม่ว่าง"}, {"role": "assistant", "content": "วันไหนครับ", "kind": "ask"},
                                {"role": "user", "content": "วันศุกร์"}])
    assert out["actions"] and not out["actions"][0].get("warn")


# ---------------------------------------------------------------- 6. a file that is there but has a wrong header
def test_wrong_header_is_not_reported_as_a_missing_file():
    c = _client()
    fs = _sample()
    fs["teacher.csv"] = fs["teacher.csv"].replace(b"teacher_id", b"techer_id", 1)
    r = _up(c, list(fs.items()))
    assert r.status_code == 422
    d = r.json()["detail"]
    assert "หัวคอลัมน์" in d and "teacher_id" in d and "techer_id" in d, d
    assert "ขาด teacher.csv" not in d
    fs2 = dict(fs)
    fs2["teachers_final.csv"] = fs2.pop("teacher.csv")           # renamed as well
    d2 = _up(c, list(fs2.items())).json()["detail"]
    assert "หัวคอลัมน์" in d2 or "teacher_id" in d2, d2


# ---------------------------------------------------------------- found by running the real model (no false alarms)
def _chat_with(monkeypatch, prob, reply, hist):
    _fake_llm(monkeypatch, reply)
    return assistant.chat(prob, hist)


def test_no_skipped_note_for_a_follow_up_or_a_single_line_request(monkeypatch, prob):
    a = next(iter(prob.teachers.values())).name
    r = '{"type":"propose","text":"ตั้งเงื่อนไข","actions":[{"action":"teacher_unavailable","teacher":"%s","days":["พุธ"]}]}' % a
    out = _chat_with(monkeypatch, prob, r, [{"role": "user", "content": f"{a}ไม่ว่าง"}, {"role": "assistant", "content": "วันไหน", "kind": "ask"},
                                           {"role": "user", "content": "วันพุธ"}])
    assert "ข้ามไว้" not in out["text"]
    r2 = '{"type":"propose","text":"ปิดคาบหลัง 17:00","actions":[{"action":"block_time","days":["ทุกวัน"],"from":11,"to":12}]}'
    out = _chat_with(monkeypatch, prob, r2, [{"role": "user", "content": "ไม่อยากให้มีเรียนหลัง 17:00 ทุกกลุ่ม"}])
    assert "ข้ามไว้" not in out["text"]


def test_a_second_unreadable_line_is_still_reported(monkeypatch, prob):
    a = next(iter(prob.teachers.values())).name
    r = '{"type":"propose","text":"ตั้งเงื่อนไข","actions":[{"action":"teacher_unavailable","teacher":"%s","days":["ศุกร์"]}]}' % a
    out = _chat_with(monkeypatch, prob, r, [{"role": "user", "content": f"{a}ไม่ว่างวันศุกร์\nครูสมชายไม่ว่างวันจันทร์"}])
    assert "ข้ามไว้" in out["text"] and "สมชาย" in out["text"]


def test_replacing_a_teacher_does_not_warn_about_every_course(monkeypatch, prob):
    names = [t.name for t in prob.teachers.values()]
    a, b = names[0], names[1]
    r = '{"type":"propose","text":"สอนแทน","actions":[{"action":"teacher_replace","from_teacher":"%s","to_teacher":"%s"}]}' % (a, b)
    out = _chat_with(monkeypatch, prob, r, [{"role": "user", "content": f"{a}ลา ให้{b}สอนแทน"}])
    assert out["actions"] and not out["actions"][0].get("warn"), out["actions"][0].get("warn")


def test_free_only_phrase_is_not_flagged_for_the_complement_days(monkeypatch, prob):
    a = next(iter(prob.teachers.values())).name
    r = '{"type":"propose","text":"x","actions":[{"action":"teacher_unavailable","teacher":"%s","days":["อังคาร","พุธ","พฤหัสบดี","ศุกร์"]}]}' % a
    out = _chat_with(monkeypatch, prob, r, [{"role": "user", "content": f"{a}ว่างเฉพาะวันจันทร์"}])
    assert not out["actions"][0].get("warn"), out["actions"][0].get("warn")
    r = '{"type":"propose","text":"x","actions":[{"action":"teacher_unavailable","teacher":"%s","days":["จันทร์","ศุกร์"]}]}' % a
    out = _chat_with(monkeypatch, prob, r, [{"role": "user", "content": f"{a}ว่างวันจันทร์ แต่ไม่ว่างวันศุกร์"}])
    assert "จันทร์" in out["actions"][0].get("warn", "")           # the model closed a day the user said was free


def test_second_opinion_from_the_rule_parser_flags_a_different_reading(monkeypatch, prob):
    # "after 17:00" read by the rules as periods starting at/after 17:00; a model that closes later periods only is flagged
    r = '{"type":"propose","text":"x","actions":[{"action":"block_time","days":["ทุกวัน"],"from":11,"to":12}]}'
    out = _chat_with(monkeypatch, prob, r, [{"role": "user", "content": "ปิดคาบหลัง 17:00 ทุกกลุ่ม"}])
    w = out["actions"][0].get("warn", "")
    assert "ตัวแปลงแบบกฎ" in w and "10" in w, w
    r = '{"type":"propose","text":"x","actions":[{"action":"block_time","days":["ทุกวัน"],"from":10,"to":12}]}'
    out = _chat_with(monkeypatch, prob, r, [{"role": "user", "content": "ปิดคาบหลัง 17:00 ทุกกลุ่ม"}])
    assert not out["actions"][0].get("warn")


def test_two_actions_for_two_days_equal_one_action_for_both(monkeypatch, prob):
    a = next(iter(prob.teachers.values())).name
    r = ('{"type":"propose","text":"x","actions":[{"action":"teacher_unavailable","teacher":"%s","days":["จันทร์"]},'
         '{"action":"teacher_unavailable","teacher":"%s","days":["พุธ"]}]}') % (a, a)
    out = _chat_with(monkeypatch, prob, r, [{"role": "user", "content": f"{a}ไม่ว่างวันจันทร์ ว่างวันอังคาร ไม่ว่างวันพุธ"}])
    assert len(out["actions"]) == 2 and not any(x.get("warn") for x in out["actions"]), [x.get("warn") for x in out["actions"]]


def test_rules_read_the_natural_phrase_for_no_classes_after_a_time(prob):
    acts, _ = rules_th.parse(prob, "ไม่อยากให้มีเรียนหลัง 17:00 ทุกกลุ่ม")
    assert acts and acts[0]["action"] == "block_time" and acts[0]["from"] == 10


# ---------------------------------------------------------------- "how I read it" (built by code, not by the model)
def test_explanation_shows_what_was_read_known_unused_and_what_to_change(prob):
    from app import explain
    t = next(iter(prob.teachers.values())).name
    msg = f"{t} เป็นหัวหน้าแผนก ให้แกสอนได้ไม่เกิน 6 ช.ม ต่อสัปดาห์"
    out = assistant._rule_chat(prob, [{"role": "user", "content": msg}])
    kinds_ = [a["action"] for a in out["actions"]]
    assert out["type"] == "propose" and kinds_[0] == "teacher_role" and "teacher_max_per_week" in kinds_      # the fact AND the rule
    assert [a["value"] for a in out["actions"] if a["action"] == "teacher_max_per_week"] == [6]               # hours read as periods
    ex = explain.build(prob, [msg], out)
    kinds = {s["kind"] for s in ex["spans"]}
    assert {"teacher", "verb", "number", "unit"} <= kinds
    assert next(s for s in ex["spans"] if s["kind"] == "number")["means"].startswith("6 ชั่วโมง นับเป็น 6 คาบ")
    assert any(s["kind"] == "verb" and "ตำแหน่ง" in s["means"] for s in ex["spans"])          # “เป็นหัวหน้า” is now understood, not unused
    assert ex["unused"] == []
    assert any("ต้องสอน" in k and "คาบ/สัปดาห์" in k for k in ex["known"])
    assert any("เพดาน 6 คาบ/สัปดาห์" in k for k in ex["known"])
    assert any("6 คาบ" in x for x in ex["tips"])                                    # hours vs periods advice
    assert ex["steps"][-1] == "ระบบจะไม่เปลี่ยนแปลงข้อมูลจนกว่าจะคลิก ยืนยัน"
    assert all(ex["message"][s["s"]:s["e"]] == s["text"] for s in ex["spans"])      # every span points at real text


def test_words_the_system_does_not_use_are_still_listed_as_unused(prob):
    from app import explain
    t = next(iter(prob.teachers.values())).name
    msg = f"{t} ชอบกินข้าวผัดมากเลย ไม่ว่างวันศุกร์"
    out = assistant._rule_chat(prob, [{"role": "user", "content": msg}])
    ex = explain.build(prob, [msg], out)
    assert any("ข้าวผัด" in u for u in ex["unused"]) and any("ไม่มีผล" in x for x in ex["tips"])


def test_explanation_for_a_misspelt_name_suggests_the_real_one(prob):
    from app import explain
    real = [rules_th._title_free(t.name) for t in prob.teachers.values()]
    typo = real[1][:-2] + "ย"                                   # drop the vowel mark: วิชัย -> วิชย
    msg = f"ครู{typo}ไม่ว่างวันจันทร์"
    out = assistant._rule_chat(prob, [{"role": "user", "content": msg}])
    ex = explain.build(prob, [msg], out)
    bad = [s for s in ex["spans"] if s["kind"] == "name_unknown"]
    assert bad and real[1] in " ".join(bad[0].get("near", [])), (bad, real)
    assert any(real[1] in x for x in ex["tips"])


def test_explanation_for_a_message_without_a_name_says_what_is_missing(prob):
    from app import explain
    out = assistant._rule_chat(prob, [{"role": "user", "content": "ไม่ว่างวันศุกร์"}])
    ex = explain.build(prob, ["ไม่ว่างวันศุกร์"], out)
    assert any("ใคร" in x for x in ex["tips"]) and ex["unused"] == []


def test_chat_endpoint_returns_the_explanation():
    from fastapi.testclient import TestClient
    c = _client()
    c.get("/api/auto/sample/small?start=false")
    r = c.post("/api/assistant/chat", json={"messages": [{"role": "user", "content": "ครูวิชัยไม่ว่างวันศุกร์"}]})
    assert r.status_code == 200
    ex = r.json()["explain"]
    assert ex and ex["spans"] and ex["steps"] and ex["message"] == "ครูวิชัยไม่ว่างวันศุกร์"


# ---------------------------------------------------------------- the competition's own 18 conditions, typed to the real model
def test_minimum_hours_is_never_turned_into_a_maximum(monkeypatch, prob):
    a = next(iter(prob.teachers.values())).name
    r = '{"type":"propose","text":"x","actions":[{"action":"teacher_max_per_week","teacher":"%s","value":18}]}' % a
    out = _chat_with(monkeypatch, prob, r, [{"role": "user", "content": f"{a}ต้องสอนอย่างน้อย 18 ชั่วโมง"}])
    assert out["actions"] == [] and any("ตรงข้าม" in x["error"] for x in out["rejected"]), out


def test_two_pins_of_one_subject_keep_only_the_first(monkeypatch, prob):
    sub = next(iter(prob.courses.values()))
    g = prob.groups[sub.group_id].id
    r = ('{"type":"propose","text":"x","actions":[{"action":"subject_pin","subject":"%s","group":"%s","day":"พุธ","period":8},'
         '{"action":"subject_pin","subject":"%s","group":"%s","day":"พุธ","period":9}]}') % (sub.id, g, sub.id, g)
    out = _chat_with(monkeypatch, prob, r, [{"role": "user", "content": f"วิชา{sub.subject} กลุ่ม {prob.groups[g].name} ต้องเรียนวันพุธ 15.00-17.00"}])
    pins = [x for x in out["actions"] if x["action"] == "subject_pin"]
    assert len(pins) == 1 and pins[0]["period"] == 8 and any("ซ้ำ" in x["error"] for x in out["rejected"]), out


def test_if_possible_is_flagged_when_it_becomes_a_strict_rule(monkeypatch, prob):
    r = '{"type":"propose","text":"x","actions":[{"action":"block_time","days":["ทุกวัน"],"from":10,"to":12}]}'
    out = _chat_with(monkeypatch, prob, r, [{"role": "user", "content": "ถ้าเป็นไปได้ นักเรียนไม่ควรเรียนเกิน 17.00 น."}])
    assert "ไม่บังคับ" in out["actions"][0].get("warn", ""), out["actions"][0]


def test_rules_read_must_study_on_a_day_and_time_as_a_pin(prob):
    sub = next(iter(prob.courses.values()))
    acts, _ = rules_th.parse(prob, f"คาบเรียนวิชา{sub.subject} ต้องเรียน วันพุธ เวลา 15.00 – 17.00 น.")
    assert acts and acts[0]["action"] == "subject_pin" and acts[0]["day"] == "พุธ" and acts[0]["period"] == 8, acts


def test_free_time_wish_with_a_different_range_for_each_day(prob):
    t = next(iter(prob.teachers.values())).name
    acts, _ = rules_th.parse(prob, f"ถ้าเป็นไปได้ {t}ต้องการเวลาว่าง วันจันทร์ 08.00-12.00 น. และวันศุกร์ 13.00-16.00 น.")
    got = [(a["days"][0], a["from"], a["to"]) for a in acts if a["action"] == "teacher_avoid"]   # "ถ้าเป็นไปได้" = a wish (soft), not a closed time
    assert got == [("จันทร์", 1, 4), ("ศุกร์", 6, 8)], acts
    acts, _ = rules_th.parse(prob, f"{t}ต้องการเวลาว่าง วันจันทร์ 08.00-12.00 น. และวันศุกร์ 13.00-16.00 น.")
    assert [(a["action"], a["days"][0], a["from"], a["to"]) for a in acts] == [("teacher_unavailable", "จันทร์", 1, 4), ("teacher_unavailable", "ศุกร์", 6, 8)]


def test_wanting_free_time_is_not_read_as_being_free_when_the_model_closes_it(monkeypatch, prob):
    t = next(iter(prob.teachers.values())).name
    r = ('{"type":"propose","text":"x","actions":[{"action":"teacher_unavailable","teacher":"%s","days":["จันทร์"],"from":1,"to":4},'
         '{"action":"teacher_unavailable","teacher":"%s","days":["ศุกร์"],"from":6,"to":8}]}') % (t, t)
    out = _chat_with(monkeypatch, prob, r, [{"role": "user", "content": f"{t}ต้องการเวลาว่าง วันจันทร์ 08.00-12.00 น. และวันศุกร์ 13.00-16.00 น."}])
    assert out["actions"] and not any("ผู้ใช้บอกว่าว่าง" in (x.get("warn") or "") for x in out["actions"]), [x.get("warn") for x in out["actions"]]
    assert not any("กฎอ่านข้อความนี้ต่าง" in (x.get("warn") or "") for x in out["actions"])    # the rules read the same two ranges
