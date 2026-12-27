"""Personal data (PDPA): the notice people agree to, what each role may see of other people, and names kept away from the outside AI.

Rules:
  * the administrator sees everything;
  * a student account sees its own record only (the student whose id is the account's student id), never another student's;
  * a teacher account may look one student up by id (advising), but is not handed the whole list with the rest of the data;
  * before text goes to an outside language model, teacher names are swapped for codes, and swapped back in the answer.
"""
from __future__ import annotations

import re
from collections import Counter

NOTICE_VERSION = "1"
NOTICE = [
    ("ข้อมูลที่เก็บ", "ชื่อ-นามสกุล ชื่อผู้ใช้ รหัสผ่าน (เก็บแบบเข้ารหัสทางเดียว อ่านกลับไม่ได้) รหัสนักศึกษาหรือรหัสครู วิทยาลัยที่สังกัด หมายเลขไอพีและเวลาที่สมัครหรือเข้าใช้ และข้อมูลตารางเรียนตารางสอนที่ผู้ดูแลนำเข้า"),
    ("ใช้ทำอะไร", "จัดตารางสอน ให้เจ้าของดูตารางของตนเอง ตรวจสอบและอนุมัติบัญชี และดูแลความปลอดภัยของระบบ ไม่ขายและไม่ใช้เพื่อการตลาด"),
    ("ใครเห็นได้", "ผู้ดูแลระบบเห็นข้อมูลของวิทยาลัยที่ดูแล นักศึกษาเห็นข้อมูลของตนเองเท่านั้น ครูค้นตารางของนักศึกษาได้ทีละคนด้วยรหัสเพื่อการให้คำปรึกษา"),
    ("ส่งออกนอกระบบ", "เมื่อผู้ดูแลใช้ผู้ช่วย AI ข้อความคำสั่งจะถูกส่งไปยังผู้ให้บริการ AI ภายนอก โดยระบบแทนชื่อครูที่มีอยู่ในข้อมูลด้วยรหัสก่อนส่ง ชื่อที่พิมพ์ย่อหรือสะกดต่างจากในข้อมูลอาจไม่ถูกแทน ไม่ส่งรายชื่อนักศึกษา"),
    ("เก็บนานเท่าไร", "จนกว่าผู้ดูแลจะลบบัญชีหรือลบข้อมูลวิทยาลัย บันทึกการใช้งานและไฟล์สำรองอาจยังอยู่ตามรอบของระบบ"),
    ("สิทธิ์ของคุณ", "ขอดูและดาวน์โหลดข้อมูลของตนเอง ขอให้แก้ไข และขอให้ลบบัญชี ได้จากเมนูข้อมูลส่วนตัวในระบบ หรือติดต่อผู้ดูแลระบบของวิทยาลัย"),
]


def own_student(prob, account: dict | None) -> str:
    """The student id of this account when the loaded college has that student, else ''."""
    ref = str((account or {}).get("ref_id") or "").strip()
    return ref if prob is not None and ref and ref in prob.students else ""


def scrub_problem(data: dict, own: str) -> dict:
    """The college's data without other people's records (for every account that is not the administrator)."""
    out = dict(data)
    if "students" in out:
        out["students"] = [s for s in out["students"] if own and str(s.get("id")) == own]
    if "clashes" in out:
        out["clashes"] = []
    if "teachers" in out:   # names stay (they are on every timetable); why and when a colleague is away does not
        out["teachers"] = [{k: v for k, v in t.items() if k in ("id", "name", "dept", "role")} for t in out["teachers"]]
    return out


_TITLE = re.compile(r"^(ครู|อาจารย์|อ\.|นาย|นางสาว|นาง)\s*")


class Mask:
    """Teacher names <-> codes for one conversation with the outside model."""

    def __init__(self, prob):
        teachers = list(prob.teachers.values()) if prob is not None else []
        firsts = Counter(_TITLE.sub("", t.name).split()[0] for t in teachers if _TITLE.sub("", t.name).split())
        alias: dict[str, str] = {}
        self.back: dict[str, str] = {}
        for n, t in enumerate(teachers, 1):
            code = f"ครูP{n:03d}"
            self.back[code] = t.name
            bare = _TITLE.sub("", t.name).strip()
            names = {t.name.strip(), bare}
            first = bare.split()[0] if bare.split() else ""
            if len(first) >= 2 and firsts[first] == 1:
                names |= {"ครู" + first, "อาจารย์" + first}
                if len(first) >= 4:
                    names.add(first)
            for x in names:
                if len(x) >= 3:
                    alias.setdefault(x, code)
        self.alias = sorted(alias.items(), key=lambda kv: -len(kv[0]))   # the full name before the short one

    def hide(self, text: str) -> str:
        for name, code in self.alias:
            text = text.replace(name, code)
        return text

    def show(self, text: str) -> str:
        for code, name in self.back.items():
            text = text.replace(code, name)
        return text

    def chat(self, system: str, messages: list[dict]):
        return self.hide(system), [{**m, "content": self.hide(m["content"])} for m in messages]
