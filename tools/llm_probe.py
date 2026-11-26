"""Real-LLM probe of the chat assistant. Needs TT_LLM_BASE_URL, TT_LLM_API_KEY, TT_LLM_MODEL in the environment (a key is never stored).
  python tools/llm_probe.py [A B C ...]   (letters pick cases; default all). Prints what the model proposed and every warning."""
import json, sys, time
import os; sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app import assistant, sample
from app.loader import auto_load

prob = auto_load(sample.sample_files("small"))[0]
facts = ["ตารางล่าสุด: วางได้ 110 จาก 112 คาบ", "วิชาที่วางไม่ได้: ภาษาอังกฤษ กลุ่ม ปวส.1/1 (ครูวิชัยไม่ว่างพอ)"]
U = lambda t: {"role": "user", "content": t}
A = lambda t, k="ask": {"role": "assistant", "content": t, "kind": k}
CASES = [
    ("A ถูกต้อง", [U("ครูวิชัยไม่ว่างวันศุกร์")]),
    ("B ว่าง+ไม่ว่าง ขัดกัน", [U("ครูวิชัยว่างวันจันทร์ แต่ไม่ว่างวันศุกร์")]),
    ("C ชื่อสะกดผิด", [U("ครูวิชยไม่ว่างวันจันทร์")]),
    ("D สองบรรทัด บรรทัดสองผิด", [U("ครูวิชัยไม่ว่างวันศุกร์\nครูวิชยไม่ว่างวันจันทร์")]),
    ("E กำกวม ไม่บอกครู", [U("ไม่ว่างวันศุกร์")]),
    ("F ครูที่ไม่มีในระบบ", [U("ครูสมชายไม่ว่างวันจันทร์")]),
    ("G ถามทำไม", [U("ทำไมจัดตารางไม่ครบ")]),
    ("H ถามตอบหลายรอบ", [U("ครูมานะไม่ว่าง"), A("ครูมานะไม่ว่างวันไหนครับ"), U("วันพุธช่วงบ่าย")]),
    ("I ห้องปิด", [U("ห้อง 201 ปิดซ่อมวันพุธ")]),
    ("J ปิดหลัง 17:00", [U("ไม่อยากให้มีเรียนหลัง 17:00 ทุกกลุ่ม")]),
    ("K สอนแทน", [U("ครูสมศรีลา ให้ครูวิชัยสอนแทน")]),
    ("L จำกัดต่อสัปดาห์", [U("ครูมานะสอนไม่เกิน 12 คาบต่อสัปดาห์")]),
    ("M ขัดแย้งทั้งประโยค", [U("ครูสมศรีไม่ว่างวันจันทร์ ว่างวันอังคาร ไม่ว่างวันพุธ")]),
    ("N ว่างเฉพาะ", [U("ครูนภาว่างเฉพาะวันจันทร์")]),
]
only = sys.argv[1:] 
for name, hist in CASES:
    if only and name[0] not in only:
        continue
    t0 = time.time()
    try:
        out = assistant.chat(prob, hist, facts)
    except Exception as e:
        print(f"## {name}: EXC {type(e).__name__} {e}"); continue
    acts = [(a.get("text"), a.get("warn")) for a in out["actions"]]
    print(f"## {name}  [{out['mode']}] type={out['type']} ({time.time()-t0:.1f}s)")
    print("   text:", out["text"][:220].replace("\n", " "))
    for t, w in acts:
        print("   ACTION:", t, "| WARN:" if w else "", (w or "")[:160])
    for r in out["rejected"]:
        print("   REJECTED:", r.get("error"))
