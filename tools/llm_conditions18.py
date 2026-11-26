"""The 18 conditions of the competition score sheet, typed to the real chat assistant (TT_LLM_* in the environment, no key stored).
  python tools/llm_conditions18.py [numbers]   Prints what the model answered, the actions, every warning and what the Thai rule parser read."""
import sys, time, json
import os; sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app import assistant, sample, rules_th, explain
from app.loader import auto_load
from app.model import Room, Course

if "--paper" in sys.argv:   # the competition's paper input (roles, departments, hour ranges, typed rooms, scouts at the field): tests/test_joint_paper.py
    sys.argv.remove("--paper")
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tests"))
    from test_joint_paper import paper_files
    prob = auto_load(paper_files())[0]
else:
    prob = auto_load(sample.sample_files("small"))[0]
    prob.teachers["T002"].name = "ครูเมธา"
    for t in ("T001", "T004", "T006"):
        prob.teachers[t].dept = "คอมพิวเตอร์"
    prob.rooms["S01"] = Room("S01", "สนาม", 60, "สนาม", 0)
    prob.courses["CS1"] = Course("CS1", "ลูกเสือ", "G01", "T003", 2, "สนาม", 2, 0, "SC1")
ROWS = [
 (1, "ครูตำแหน่งหัวหน้า ต้องมีชั่วโมงสอน 18 – 24 ชั่วโมงต่อสัปดาห์"),
 (2, "ครูทุกคนต้องสอนอย่างน้อย 18 ชั่วโมง"),
 (3, "นักเรียนแต่ละกลุ่มห้ามเรียน มากกว่า 1 วิชาในช่วงเวลาเดียวกัน"),
 (4, "ครูแต่ละคนห้ามสอน มากกว่า 1 วิชาในช่วงเวลาเดียวกัน"),
 (5, "ครูแต่ละคนห้ามสอน มากกว่า 1 กลุ่มเรียนในช่วงเวลาเดียวกัน"),
 (6, "ห้องเรียนแต่ละห้อง ห้ามมีการใช้งานมากกว่า 1 วิชาในช่วงเวลาเดียวกัน"),
 (7, "คาบเรียนวิชาลูกเสือ ต้องเรียน วันพุธ เวลา 15.00 – 17.00 น. ที่สนาม"),
 (8, "คาบเรียนเริ่มเวลา 08.00 น. ของทุกวัน"),
 (9, "ถ้าเป็นไปได้ นักเรียนไม่ควรเรียนเกิน 17.00 น."),
 (10, "ต้องพักเที่ยงพร้อมกันเวลา 12.00 - 13.00 น. ของทุกวัน"),
 (11, "ถ้าเป็นไปได้ ในรายวิชาเรียนแต่ละวิชา ไม่ควรฉีกคาบเรียนออกจากกัน"),
 (13, "ครูแผนกคอมพิวเตอร์ทุกคนต้องมีชั่วโมงสอนทุกวัน"),
 (14, "ถ้าเป็นไปได้ ครูเมธาต้องการเวลาว่าง วันจันทร์ 08.00-12.00 น. และวันศุกร์ 13.00-16.00 น."),
 (15, "ถ้าเป็นไปได้ ครูประจำ ควรเฉลี่ยจำนวนชั่วโมงสอนให้ใกล้เคียงกัน"),
 (16, "ถ้าเป็นไปได้ ในการเรียนแต่ละวิชา ควรเป็นผู้สอนคนเดียวกัน"),
 (17, "วิชาที่เป็นคอมพิวเตอร์ต้องเรียนในห้องเรียนที่เป็นคอมพิวเตอร์เท่านั้น"),
 (18, "วิชาลูกเสือ ครูผู้สอนต้องเป็นครูที่ปรึกษาของห้องนั้นเท่านั้น"),
]
only = {int(x) for x in sys.argv[1:]}
for n, text in ROWS:
    if only and n not in only: continue
    t0 = time.time()
    try:
        out = assistant.chat(prob, [{"role": "user", "content": text}], None)
    except Exception as e:
        print(f"## {n}: EXC {type(e).__name__} {e}"); continue
    rules, need, _sk = rules_th.parse_ex(prob, text)
    print(f"## {n} {text[:60]}")
    print(f"   LLM type={out['type']} ({time.time()-t0:.1f}s) text: {out['text'][:200]}".replace("\n"," "))
    for a in out["actions"]: print("   ACTION:", a.get("action"), "|", a.get("text"), "| WARN:" if a.get("warn") else "", (a.get("warn") or "")[:140])
    for r in out["rejected"]: print("   REJECTED:", r.get("error"))
    print("   RULES:", [(a['action'], {k: v for k, v in a.items() if k != 'action'}) for a in rules][:3], "need:", need)
