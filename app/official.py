"""The competition's 7-CSV format (teacher, room, student_group, subject, teach, timeslot, register)
and its output.csv. Written from the organisers' sample-dataset document:

  teacher.csv        teacher_id, teacher_name
  room.csv           room_id, room_name                      (no capacity, no type)
  student_group.csv  group_id, group_name, student_count, advisor
  subject.csv        subject_id, subject_name, theory, practice, credit
  teach.csv          teacher_id, subject_id                  (who may teach what)
  timeslot.csv       timeslot_id, day, period, start, end
  register.csv       group_id, subject_id                    (what each group studies)
  output.csv         group_id, timeslot_id, day, period, subject_id, teacher_id, room_id   (one row per period)

Rules in that document: periods per subject = theory + practice; period 5 of every day is a break;
every registered subject is scheduled in full; at most 10 periods per group per day; a teacher cannot
be in two places at once; a room hosts one group/subject per period; teachers only teach subjects
listed in teach.csv.
"""
from __future__ import annotations

import csv
import io
import re
from collections import defaultdict
from typing import Optional

from .loader import Issue, _cellstr, _decode, _to_int
from .model import Config, Course, Group, Placement, Problem, Room, Teacher, piece_lengths

# Documented defaults of the competition's format. They are only what is used when the files say nothing: a settings table
# (config.csv), a break column in timeslot.csv or a block column in subject.csv overrides each of them.
GROUP_MAX_PER_DAY = 10
BREAK_PERIOD = 5  # 1-based, "คาบที่ 5 ของทุกวันเป็นคาบพัก"
LONG_BLOCK = 5  # when the day has an unbroken run this long (a 5-period afternoon), a 5-period subject may be taught in ONE session
DEFAULT_BLOCK = 4  # a scheduling policy (not in the document): up to 4 consecutive periods per session; measured to finish earliest
LUNCH = (12 * 60, 13 * 60)  # the document's lunch hour: what the documented break period must sit on

SETTINGS_NAME = re.compile(r"^(?:config|configs|setting|settings|ตั้งค่า|การตั้งค่า)(?:[^a-zก-๙].*)?$", re.I)
_K_BREAK = ("break_after", "break_periods", "break", "lunch", "พัก", "คาบพัก", "พักเที่ยง")
_K_GROUP_MAX = ("group_max_per_day", "max_periods_per_day", "เพดานคาบต่อวัน", "คาบสูงสุดต่อวัน", "กลุ่มเรียนสูงสุดต่อวัน", "คาบต่อวันสูงสุด")
_K_SPLIT = ("allow_split_same_day", "split_same_day", "แบ่งวิชาในวันเดียวกัน", "แบ่งวิชาเช้าบ่ายวันเดียวกัน")
_K_LUNCH = ("lunch_join", "join_lunch", "ต่อวิชาข้ามพักเที่ยง", "แบ่งคาบคร่อมพักเที่ยง", "คร่อมพักเที่ยง")
_K_BLOCK = ("max_block", "block", "คาบติดกันสูงสุด", "เรียนติดกันสูงสุด", "คาบติดกัน")
_K_TEACHER_DAY = ("teacher_max_per_day", "ครูสอนสูงสุดต่อวัน", "ชั่วโมงครูสูงสุดต่อวัน")
_NONE = ("none", "no", "ไม่จำกัด", "ไม่มี", "-", "unlimited")
_BREAK_WORDS = re.compile(r"พัก|break|lunch", re.I)

# A subject that the file does not tie to a room type is matched by its NAME to the kinds of room the room file lists: a Chinese
# course to the Chinese room, a computer/IT course to the computer lab, everything else to the ordinary classroom. Only kinds that
# exist in room.csv are used, and a subject.csv column (room_type) always wins.
_ROOM_CUES = (   # (words in the ROOM TYPE, words in the SUBJECT NAME) in priority order
    (("จีน",), ("ภาษาจีน", "จีน")),
    (("ญี่ปุ่น",), ("ภาษาญี่ปุ่น", "ญี่ปุ่น")),
    (("เกาหลี",), ("ภาษาเกาหลี", "เกาหลี")),
    (("คอม", "คอมพิวเตอร์", "computer", "lab it", "ไอที"),
     ("คอมพิวเตอร์", "โปรแกรม", "ซอฟต์แวร์", "เว็บ", "ฐานข้อมูล", "เครือข่าย", "อัลกอริทึม", "ข้อมูลเข้าสู่ระบบ", "โครงสร้างข้อมูล",
      "ปัญญาประดิษฐ์", "AI", "ไอที", "สารสนเทศ", "อินเทอร์เน็ต", "อินเตอร์เน็ต", "ส่วนติดต่อผู้ใช้", "ไอโอที", "IoT", "DevOps", "Back-End", "Front-End",
      "แอปพลิเคชัน", "มัลติมีเดีย", "กราฟิก", "ดิจิทัลคอนเทนต์", "สื่อดิจิทัล", "เทคโนโลยีดิจิทัล")),
    (("วิทยาศาสตร์", "ทดลอง", "science"), ("วิทยาศาสตร์", "ฟิสิกส์", "เคมี", "ชีววิทยา")),
    (("สนาม", "โรงยิม", "พลศึกษา", "กีฬา"), ("พลศึกษา", "กีฬา")),
)
_PLAIN_ROOM = ("ทฤษฎี", "ทั่วไป", "บรรยาย", "ปกติ", "classroom", "theory")


def infer_room_kinds(rooms, names: dict) -> tuple[dict, str]:
    """-> ({subject id: room type}, the plain classroom type). Empty when the rooms have no kinds to choose from."""
    kinds = []
    for r in rooms.values():
        if r.type and r.type not in kinds:
            kinds.append(r.type)
    if len(kinds) < 2 or kinds == ["ทั่วไป"]:
        return {}, ""
    count = {k: sum(1 for r in rooms.values() if r.type == k) for k in kinds}
    plain = next((k for k in kinds if any(w in k.lower() for w in _PLAIN_ROOM)), None) or max(kinds, key=lambda k: count[k])
    cue_type = {}
    for room_words, _subj in _ROOM_CUES:
        hit = next((k for k in kinds if k != plain and any(w.lower() in k.lower() for w in room_words)), None)
        if hit:
            cue_type[room_words] = hit
    out = {}
    for sid, nm in names.items():
        for room_words, subj_words in _ROOM_CUES:
            if room_words in cue_type and any(w.lower() in nm.lower() for w in subj_words):
                out[sid] = cue_type[room_words]
                break
        else:
            out[sid] = plain
    return out, plain


def settings_table(files) -> tuple[dict, str]:
    """The optional settings table: a csv named config / setting(s) / ตั้งค่า with `key,value` rows (the same keys as the xlsx config
    sheet). -> ({normalised key: value}, file name). Never mistaken for one of the seven tables."""
    from .loader import _norm, read_csv_grid
    for fname, data in files:
        stem = re.sub(r"\.[A-Za-z0-9]+$", "", fname.replace("\\", "/").rsplit("/", 1)[-1])
        if fname.lower().endswith(".csv") and SETTINGS_NAME.match(stem):
            grid = [[_cellstr(c) for c in r] for r in read_csv_grid(data)]
            kv = {_norm(r[0]): r[1].strip() for r in grid if len(r) >= 2 and r[0].strip() and r[1].strip()}
            if kv:
                return kv, fname
    return {}, ""


# the printed form's header: key words in the settings table -> field of Problem.meta
META_KEYS = {"college": ("ชื่อสถานศึกษา", "สถานศึกษา", "วิทยาลัย", "college", "school"), "term": ("ภาคเรียน", "term", "semester"),
             "year": ("ปีการศึกษา", "year", "academic_year"), "table_no": ("ตารางที่", "table_no"),
             "date_from": ("วันที่เริ่ม", "date_from", "start_date"), "date_to": ("วันที่สิ้นสุด", "date_to", "end_date")}
for _i in range(1, 5):
    META_KEYS[f"sign{_i}_name"] = (f"ผู้ลงนาม{_i}", f"sign{_i}_name")
    META_KEYS[f"sign{_i}_title"] = (f"ตำแหน่งผู้ลงนาม{_i}", f"sign{_i}_title")


def read_meta(kv: dict) -> dict:
    return {f: v for f, keys in META_KEYS.items() if (v := _pick(kv, keys))}


def _pick(kv: dict, keys) -> Optional[str]:
    from .loader import _norm
    for k in keys:
        if _norm(k) in kv:
            return kv[_norm(k)]
    return None


def _minutes(hhmm: str) -> Optional[int]:
    m = re.match(r"^(\d{1,2}):(\d{2})", str(hhmm or ""))
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None

# canonical file -> (header names that identify it)
SIGNATURE = {
    "teacher": {"teacher_id", "teacher_name"},
    "room": {"room_id", "room_name"},
    "student_group": {"group_id", "group_name"},   # student_count / advisor are optional columns (the newer files have neither count nor "advisor")
    "subject": {"subject_id", "subject_name"},
    "teach": {"teacher_id", "subject_id"},
    "timeslot": {"timeslot_id", "day", "period"},
    "register": {"group_id", "subject_id"},
}
DAYS_EN = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


def _read_csv(data: bytes):
    text = _decode(data)
    rows = list(csv.reader(io.StringIO(text)))
    rows = [r for r in rows if any(c.strip() for c in r)]
    if not rows:
        return [], []
    return [h.strip().lower().replace(" ", "_") for h in rows[0]], rows[1:]


def classify(files: list[tuple[str, bytes]]) -> Optional[dict]:
    """name -> (headers, rows) for the 7 files, or None if this is not the official format."""
    found = {}
    for fname, data in files:
        if not fname.lower().endswith(".csv"):
            continue
        headers, rows = _read_csv(data)
        hs = set(headers)
        best, score = None, 0
        for kind, sig in SIGNATURE.items():
            if sig <= hs and len(sig) > score:
                best, score = kind, len(sig)
        # teach.csv and register.csv share subject_id: tell them apart by the other column
        if best == "teach" and "group_id" in hs:
            best = "register"
        if best == "register" and "teacher_id" in hs and "group_id" not in hs:
            best = "teach"
        if best and best not in found:
            found[best] = (headers, rows, fname)
    need = {"student_group", "subject", "teach", "register", "timeslot", "teacher"}
    return found if need <= set(found) else None


def _col(headers, name):
    return headers.index(name) if name in headers else None


def _anycol(headers, names):
    """First column whose header is one of `names` (ignoring case/spaces): optional columns the competition may add."""
    norm = {re.sub(r"\s+", "", str(h)).lower(): i for i, h in enumerate(headers)}
    for n in names:
        i = norm.get(re.sub(r"\s+", "", n).lower())
        if i is not None:
            return i
    return None


def _truthy(v) -> bool:
    return str(v or "").strip().lower() in ("1", "y", "yes", "true", "t", "ใช่", "รวม", "เรียนรวม", "x", "✓")


REQUIRED_FILES = {"teacher": "teacher.csv", "student_group": "student_group.csv", "subject": "subject.csv",
                  "teach": "teach.csv", "register": "register.csv", "timeslot": "timeslot.csv"}


FILE_LABEL = {"teacher": "ข้อมูลครู", "student_group": "ข้อมูลกลุ่มเรียน (ห้อง/ชั้นเรียน ไม่ใช่รายชื่อนักเรียนรายคน)",
              "subject": "ข้อมูลวิชาและชั่วโมง", "teach": "ครูที่สอนวิชาไหนได้", "register": "รายวิชาที่แต่ละกลุ่มลงทะเบียน",
              "timeslot": "วันและช่วงเวลาเรียน"}


def kind_of(fname: str, data: bytes) -> Optional[str]:
    """Which of the competition's files this CSV is, judged by its header (None when it is not one of them)."""
    if not fname.lower().endswith(".csv"):
        return None
    headers, _rows = _read_csv(data)
    hs = set(headers)
    best, score = None, 0
    for kind, sig in SIGNATURE.items():
        if sig <= hs and len(sig) > score:
            best, score = kind, len(sig)
    if best == "teach" and "group_id" in hs:
        best = "register"
    return best


def _found_kinds(files: list[tuple[str, bytes]]) -> dict:
    found = {}
    for fname, data in files:
        best = kind_of(fname, data)
        if best and best not in found:
            found[best] = fname
    return found


def _is_competition_set(found: dict) -> bool:
    # teacher / room / group tables look the same in many general files; only these four mark the competition's format
    distinctive = {"subject", "teach", "register", "timeslot"} & set(found)
    # subject.csv (theory/practice/credit) and timeslot.csv (timeslot_id/day/period/start/end) have headers no general
    # file uses, so one of them alone already marks the competition's set; teach/register are two plain columns and
    # only count together with another file.
    return len(distinctive) >= 2 or bool(distinctive & {"subject", "timeslot"})


def missing_files(files: list[tuple[str, bytes]]) -> list[str]:
    """If the upload looks like the competition's 7-file set but some required file is absent, name them.
    (Empty list = not that format, or complete.) Without this the generic importer would quietly read a different problem."""
    found = _found_kinds(files)
    if not _is_competition_set(found) or set(REQUIRED_FILES) <= set(found):
        return []
    return [REQUIRED_FILES[k] for k in REQUIRED_FILES if k not in found]


def describe_missing(files: list[tuple[str, bytes]]) -> str:
    """The message for an incomplete set. A file that is attached but whose header is wrong is said so, instead of being
    called missing; every missing file says what it holds."""
    gone = missing_files(files)
    if not gone:
        return ""
    by_name = {REQUIRED_FILES[k]: k for k in REQUIRED_FILES}
    names = {fn.lower(): (fn, data) for fn, data in files}
    parts = []
    for fn in gone:
        kind = by_name[fn]
        want = {t.rstrip("s") for t in kind.split("_")}
        def same_file(k):   # same name, or the same words ("teachers_final.csv" for teacher): never a prefix of another word
            base = re.sub(r"\.[a-z]+$", "", k.rsplit("/", 1)[-1])
            return k.rsplit("/", 1)[-1] == fn or want <= {t.rstrip("s") for t in re.split(r"[^a-z]+", base) if t}
        hit = next((v for k, v in names.items() if same_file(k) and not kind_of(*v)), None)   # a file that classifies as something else is that file
        if hit:
            have = _read_csv(hit[1])[0]
            parts.append(f"พบไฟล์ {hit[0]} แต่หัวคอลัมน์ไม่ตรง: ต้องมี {', '.join(sorted(SIGNATURE[kind]))} (ไฟล์นี้มี {', '.join(have[:6]) or 'ไม่มีหัวคอลัมน์'}) แก้หัวคอลัมน์ในไฟล์ หรือกด แก้ไข ที่ขั้นตรวจสอบ")
        else:
            parts.append(f"ขาด {fn} ({FILE_LABEL[kind]})")
    return "ชุดไฟล์ 7 ไฟล์ไม่ครบ: " + " · ".join(parts)


def _runs(cfg):
    """Lengths of the unbroken runs of schedulable periods in a day."""
    cur = 0
    for p in range(cfg.periods):
        if cfg.is_break(p):
            if cur:
                yield cur
            cur = 0
        else:
            cur += 1
    if cur:
        yield cur


def _resolve_settings(files, cfg, rows, h, slots, fn, note) -> None:
    """Break periods, the per-day cap of a class and the longest block: file column > settings table > documented default.
    Two sources that disagree are said, never silently picked; an impossible value falls back to the default and says so."""
    kv, kv_name = settings_table(files)
    # -- breaks
    ci = _anycol(h, ("type", "ประเภท", "kind", "break", "พัก", "หมายเหตุ", "note", "remark"))
    pi = _col(h, "period")
    marked = set()
    il, ia = _anycol(h, ("is_lunch", "lunch", "is_break")), _anycol(h, ("teaching_allowed", "allow_teaching", "can_teach"))
    if pi is not None:
        for r in rows:
            try:
                m = re.search(r"\d+", str(r[pi]))
                if not m:
                    continue
                hit = (ci is not None and ci < len(r) and _BREAK_WORDS.search(str(r[ci]))) \
                    or (il is not None and il < len(r) and _truthy(r[il])) \
                    or (ia is not None and ia < len(r) and str(r[ia]).strip().lower() in ("0", "false", "no", "n", "ไม่"))
                if hit:
                    marked.add(int(m.group()))
            except (ValueError, IndexError):
                continue
    raw_break = _pick(kv, _K_BREAK)
    from_settings = sorted({int(x) for x in re.findall(r"\d+", raw_break)}) if raw_break is not None and raw_break.strip().lower() not in _NONE else ([] if raw_break is not None else None)
    default_break = [BREAK_PERIOD] if cfg.periods >= BREAK_PERIOD else []
    where = ""
    if marked:
        cfg.break_after, where = sorted(marked), f"คอลัมน์ในไฟล์ {fn}"
        if from_settings is not None and from_settings != sorted(marked):
            note("setting_conflict", f"คาบพักสองแหล่งไม่ตรงกัน: {fn} บอกคาบ {sorted(marked)} แต่ {kv_name} บอกคาบ {from_settings} ใช้ของ {fn}", kv_name, "fix")
    elif from_settings is not None:
        bad = [b for b in from_settings if not 1 <= b <= cfg.periods]
        if bad:
            note("setting_invalid", f"คาบพัก {bad} ใน {kv_name} อยู่นอกช่วง 1-{cfg.periods} ใช้ค่าตามเอกสารแทน: คาบ {default_break or 'ไม่มี'}", kv_name, "fix")
            cfg.break_after, where = default_break, "ค่าตามเอกสาร"
        else:
            cfg.break_after, where = from_settings, f"ไฟล์ตั้งค่า {kv_name}"
    else:
        cfg.break_after, where = default_break, "ค่าตามเอกสาร"
        times = {p: (_minutes(s), _minutes(e)) for _i, _d, p, s, e in slots if _minutes(s) is not None and _minutes(e) is not None}
        if default_break and default_break[0] in times:   # the time is the evidence: the documented break must be the lunch hour
            a, b = times[default_break[0]]
            if not (a < LUNCH[1] and b > LUNCH[0]):
                note("break_contradiction", f"ค่าตามเอกสารบอกว่าคาบ {default_break[0]} เป็นพัก แต่ใน {fn} คาบนี้คือ {a // 60:02d}:{a % 60:02d}–{b // 60:02d}:{b % 60:02d} "
                                            f"ไม่ใช่ช่วงพักเที่ยง 12:00–13:00 ถ้าพักจริงคนละคาบ ให้ใส่ไฟล์ตั้งค่า (คาบพัก) หรือคอลัมน์ “ประเภท” ใน {fn}", fn, "fix")
    shown = ", ".join(f"คาบ {b}" for b in cfg.break_after) or "ไม่มีคาบพัก"
    note("break", f"คาบพัก: {shown} · ที่มา: {where}" + ("" if where != "ค่าตามเอกสาร" else " (ใส่ไฟล์ตั้งค่า หรือคอลัมน์ “ประเภท” ใน timeslot.csv เพื่อกำหนดเอง)"), fn)

    # -- the most periods a class may study in a day
    raw_cap = _pick(kv, _K_GROUP_MAX)
    cap_where = "ค่าตามเอกสาร"
    cfg.group_max_per_day = GROUP_MAX_PER_DAY
    if raw_cap is not None:
        if raw_cap.strip().lower() in _NONE:
            cfg.group_max_per_day, cap_where = None, f"ไฟล์ตั้งค่า {kv_name} (ไม่จำกัด)"
        elif (_to_int(raw_cap) or 0) >= 1:
            cfg.group_max_per_day, cap_where = _to_int(raw_cap), f"ไฟล์ตั้งค่า {kv_name}"
        else:
            note("setting_invalid", f"เพดานคาบต่อวันของกลุ่ม '{raw_cap}' ใน {kv_name} ไม่ใช่จำนวนเต็มบวก ใช้ค่าตามเอกสารแทน: {GROUP_MAX_PER_DAY} คาบ", kv_name, "fix")
    note("group_cap", "เพดานคาบต่อวันของกลุ่มเรียน: " + (f"{cfg.group_max_per_day} คาบ" if cfg.group_max_per_day else "ไม่จำกัด") + f" · ที่มา: {cap_where}"
         + ("" if cap_where != "ค่าตามเอกสาร" else " (ใส่ในไฟล์ตั้งค่าเพื่อกำหนดเอง)"), fn)

    # -- the longest block: a column of subject.csv decides per subject, this is for subjects that do not say
    raw_blk = _pick(kv, _K_BLOCK)
    longest = 0
    cur = 0
    for p in range(cfg.periods):
        cur = 0 if cfg.is_break(p) else cur + 1
        longest = max(longest, cur)
    cfg.max_block, blk_where = max(DEFAULT_BLOCK, min(longest, LONG_BLOCK)), "นโยบายของระบบ"   # a day with a 5-period run: a 5-period subject stays in one piece
    if raw_blk is not None:
        v = _to_int(raw_blk)
        if v is None or v < 1:
            note("setting_invalid", f"คาบติดกันสูงสุด '{raw_blk}' ใน {kv_name} ไม่ใช่จำนวนเต็มบวก ใช้ {DEFAULT_BLOCK} แทน", kv_name, "fix")
        else:
            cfg.max_block, blk_where = v, f"ไฟล์ตั้งค่า {kv_name}"
    if longest and cfg.max_block > longest:
        note("setting_invalid", f"คาบติดกันสูงสุด {cfg.max_block} ยาวกว่าช่วงต่อเนื่องที่ยาวที่สุดของวัน ({longest} คาบ ถูกคาบพักตัด) ใช้ {longest} แทน", kv_name or fn, "fix")
        cfg.max_block = longest
    raw_split = _pick(kv, _K_SPLIT)
    cfg.split_same_day = raw_split is not None and raw_split.strip().lower() in ("1", "true", "yes", "y", "ใช่", "เปิด", "อนุญาต")
    split_where = f"ไฟล์ตั้งค่า {kv_name}" if raw_split is not None else "นโยบายของระบบ"
    raw_join = _pick(kv, _K_LUNCH)   # default ON: a subject too long for the morning meets on ONE day, around lunch, not on two days
    cfg.lunch_join = raw_join is None or raw_join.strip().lower() not in ("0", "false", "no", "n", "ไม่", "ปิด", "ไม่ใช่", "off")
    join_where = f"ไฟล์ตั้งค่า {kv_name}" if raw_join is not None else "นโยบายของระบบ"
    if cfg.split_same_day:
        note("split_same_day", "เปิดให้แบ่งวิชาเป็นช่วงเช้า/บ่ายในวันเดียวกันได้ (ตามไฟล์ตั้งค่า) เงื่อนไขข้อ 11 จะไม่นับเป็นฉีกคาบ", kv_name)
    cfg.sources = {"break": where, "cap": cap_where, "block": blk_where, "split": split_where, "lunch": join_where}
    return blk_where


def build(files: list[tuple[str, bytes]]) -> Optional[tuple[Problem, list[Issue]]]:
    found = classify(files)
    if found is None:
        return None
    issues: list[Issue] = []

    def note(kind, msg, file="", level="info"):
        """level "info": what was read, what the file did not say, the document's default, a scheduling policy: shown, never counted.
        level "fix": the file tried to say something and a value was substituted or a row dropped: counted, breaks "clean"."""
        issues.append(Issue(level, file, 0, msg, "", kind))

    prob = Problem(config=Config(), source_format="official")
    cfg = prob.config

    # ---- timeslots -> grid ---------------------------------------------------------------------
    h, rows, fn = found["timeslot"]
    ti, di, pi = (_col(h, k) for k in ("timeslot_id", "day", "period"))
    si, ei = _anycol(h, ("start", "start_time", "เริ่ม", "เวลาเริ่ม")), _anycol(h, ("end", "end_time", "สิ้นสุด", "เวลาสิ้นสุด"))
    slots = []
    for r in rows:
        try:
            m = re.search(r"\d+", _cellstr(r[pi]))   # "5", "5.0" or "P05"
            if not m:
                continue
            slots.append((_cellstr(r[ti]), _cellstr(r[di]), int(m.group()), _cellstr(r[si]) if si is not None else "",
                          _cellstr(r[ei]) if ei is not None else ""))
        except (ValueError, IndexError):
            continue
    seen_slot, uniq = set(), []
    for s_ in slots:   # a day/period listed twice: the first row counts (the file check says so)
        if (s_[1], s_[2]) not in seen_slot:
            seen_slot.add((s_[1], s_[2]))
            uniq.append(s_)
    slots = uniq
    day_order = []
    for _, d, *_r in slots:
        if d not in day_order:
            day_order.append(d)
    if not slots:
        return None
    day_idx = {d: i for i, d in enumerate(day_order)}
    # keep calendar order when the file uses Mon..Sun names
    if all(d.lower()[:3] in DAYS_EN for d in day_order):
        day_order = sorted(day_order, key=lambda d: DAYS_EN[d.lower()[:3]])
        day_idx = {d: i for i, d in enumerate(day_order)}
    cfg.days = len(day_order)
    cfg.periods = max(p for _, _, p, *_ in slots)
    cfg.day_labels = day_order
    blk_where = _resolve_settings(files, cfg, rows, h, slots, fn, note)
    prob.meta = read_meta(settings_table(files)[0])
    first = next((s for s in slots if s[2] == 1 and s[3]), None)
    if first and re.match(r"^\d{1,2}:\d{2}", first[3]):
        cfg.start = first[3][:5]
        if re.match(r"^\d{1,2}:\d{2}", first[4]):
            try:
                a = [int(x) for x in first[3][:5].split(":")]
                b = [int(x) for x in first[4][:5].split(":")]
                mins = (b[0] * 60 + b[1]) - (a[0] * 60 + a[1])
                if mins > 0:
                    cfg.minutes = mins
            except ValueError:
                pass
    cfg.timeslot_ids = {f"{day_idx[d]},{p - 1}": tid for tid, d, p, *_ in slots if d in day_idx}
    # The grid is days x max period, but the file may not list every cell. A cell the file does not list is not a real
    # slot: nothing may be scheduled there, and output.csv must never invent an id for it.
    missing = {(d, p) for d in range(cfg.days) for p in range(cfg.periods)
               if f"{d},{p}" not in cfg.timeslot_ids and not cfg.is_break(p)}
    cfg.blocked |= missing
    if missing:
        note("slots_missing", f"timeslot.csv ไม่มี {len(missing)} ช่องจากตาราง {cfg.days} วัน × {cfg.periods} คาบ: ช่องเหล่านั้นถูกปิด ไม่จัดวิชาลง", fn, "fix")
    note("grid", f"อ่านตารางคาบ: {cfg.days} วัน × {cfg.periods} คาบ เริ่ม {cfg.start} คาบละ {cfg.minutes} นาที (จาก {fn})", fn)

    # ---- teachers / rooms / groups -------------------------------------------------------------
    h, rows, fn = found["teacher"]
    i_id, i_nm = _col(h, "teacher_id"), _col(h, "teacher_name")
    i_pos = _anycol(h, ("position", "role", "ตำแหน่ง"))
    i_dep = _anycol(h, ("dept", "department", "แผนก"))
    i_hrs = _anycol(h, ("hours", "weekly_hours", "ชั่วโมงสอน", "ชั่วโมง"))
    i_lo, i_hi = _anycol(h, ("min_hours", "min_per_week", "ชั่วโมงขั้นต่ำ")), _anycol(h, ("max_hours", "max_per_week", "ชั่วโมงสูงสุด"))
    i_qual = _anycol(h, ("วุฒิการศึกษา", "วุฒิ", "qualification", "degree"))
    i_duty = _anycol(h, ("หน้าที่พิเศษ", "หน้าที่", "duty", "duties"))
    i_mpd = _anycol(h, ("max_per_day", "maxperday", "ชั่วโมงสูงสุดต่อวัน", "สอนสูงสุดต่อวัน", "เพดานต่อวัน"))
    bad_mpd = []
    i_un = _anycol(h, ("unavailable", "ไม่ว่าง", "เวลาไม่ว่าง"))   # strict: the teacher cannot come then
    i_av = _anycol(h, ("เวลาไม่สะดวก", "ไม่สะดวก"))                # inconvenient: avoided when possible (a wish), never at the price of a dropped class
    extra_t = []
    dup_t, first_t = [], {}
    same = lambda row: [str(c).strip() for c in row]
    for n, r in enumerate(rows, start=2):
        tid = _cellstr(r[i_id]) if i_id is not None and i_id < len(r) else ""
        if tid and tid not in prob.teachers:
            first_t[tid] = same(r)
            nm = _cellstr(r[i_nm]) if i_nm is not None and i_nm < len(r) else tid
            t = prob.teachers[tid] = Teacher(tid, nm or tid, cfg.usable_periods, set(), n)
            cell = lambda i: _cellstr(r[i]) if i is not None and i < len(r) else ""
            t.role, t.dept = cell(i_pos), cell(i_dep)
            t.qualification, t.duty = cell(i_qual), cell(i_duty)
            if cell(i_mpd):
                v = _to_int(cell(i_mpd))
                if v is None or v < 1:
                    bad_mpd.append(f"{t.name}: '{cell(i_mpd)}'")
                else:
                    t.max_per_day = min(v, cfg.usable_periods)
            m = re.search(r"(\d+)\s*(?:-|–|ถึง)\s*(\d+)", cell(i_hrs))
            lo, hi = (int(m.group(1)), int(m.group(2))) if m else (_to_int(cell(i_lo)), _to_int(cell(i_hi)))
            if lo:
                t.min_per_week = lo
            if hi:
                t.max_per_week = hi
            for col, pool in ((i_un, t.unavailable), (i_av, t.avoid)):
                if cell(col):
                    from .loader import parse_slots
                    slots, bad = parse_slots(cell(col), cfg)
                    pool |= slots
                    if bad:
                        extra_t.append(f"{t.name}: อ่านเวลา '{cell(col)}' ไม่ได้ (ใช้รูปแบบ จ.1-4;ศ.6-9 หรือบอกผ่านแชท)")
            if t.role or t.dept or lo or hi or t.unavailable or t.avoid:
                extra_t.append(t.name)
        elif tid:
            dup_t.append((tid, same(r) == first_t.get(tid)))
    if dup_t:   # a repeat of the very same row loses nothing (info); a different row under the same id is dropped (a repair)
        diff = sorted({t for t, ident in dup_t if not ident})
        note("dup_id", (f"รหัสครูซ้ำและข้อมูลต่างกัน {len(diff)} รหัส ใช้แถวแรก ไม่ใช้แถวที่เหลือ: {', '.join(diff[:5])}" if diff else
                        f"รหัสครูซ้ำ {len(dup_t)} แถว ข้อมูลเหมือนกันทุกช่อง นับเป็นรายการเดียว"), fn, "fix" if diff else "info")
    cols = {"role": i_pos, "dept": i_dep, "hours": (i_hrs, i_lo, i_hi), "day": i_mpd, "times": (i_un, i_av)}
    if cols["times"] == (None, None):
        note("unspecified_times", "ครู: ไม่ได้ระบุเวลาไม่ว่าง/ไม่สะดวก → ถือว่าว่างทั้งสัปดาห์ · ผลต่อตาราง: ครูอาจถูกจัดสอนในเวลาที่จริง ๆ มาไม่ได้ (บอกเพิ่มทางแชทได้)", fn)
    if cols["hours"] == (None, None, None):
        note("unspecified_hours", "ครู: ไม่ได้ระบุชั่วโมงสอนขั้นต่ำ/สูงสุดต่อสัปดาห์ → ไม่มีเพดานและไม่มีขั้นต่ำ · ผลต่อตาราง: ภาระครูไม่ถูกจำกัด ข้อ “ครูหัวหน้า 18–24 ชม.” “ครูทุกคนอย่างน้อย 18 ชม.” ตรวจไม่ได้", fn)
    if cols["day"] is None:
        note("unspecified_teacher_day", "ครู: ไม่ได้ระบุชั่วโมงสอนสูงสุดต่อวัน → ไม่จำกัด · ผลต่อตาราง: ครูบางคนอาจสอนติดกันทั้งวัน", fn)
    if cols["role"] is None and cols["dept"] is None:
        note("unspecified_role", "ครู: ไม่ได้ระบุตำแหน่ง/แผนก → ไม่รู้ว่าใครเป็นหัวหน้าหรือแผนกไหน · ผลต่อตาราง: ข้อที่อิงตำแหน่ง/แผนก (หัวหน้า 18–24 ชม., ครูแผนกสอนทุกวัน) ใช้ไม่ได้จนกว่าจะบอก", fn)
    if bad_mpd:
        note("teacher_max_invalid", f"เพดานชั่วโมงสอนต่อวันที่ไม่ใช่จำนวนเต็มบวก {len(bad_mpd)} คน ({'; '.join(bad_mpd[:3])}) ใช้ไม่จำกัดแทน", fn, "fix")
    if extra_t:
        note("teacher_columns", f"อ่านข้อมูลเพิ่มของครูจากไฟล์ (ตำแหน่ง/แผนก/ชั่วโมงสอน/เวลาไม่สะดวก): {', '.join(x for x in extra_t[:4])}" + (f" และอีก {len(extra_t) - 4}" if len(extra_t) > 4 else ""), fn)
    if "room" in found:
        h, rows, fn = found["room"]
        i_id, i_nm = _col(h, "room_id"), _col(h, "room_name")
        i_rt = _anycol(h, ("type", "room_type", "ประเภท", "ชนิด", "ประเภทห้อง"))
        i_cap = next((c for c in (_col(h, k) for k in ("capacity", "room_capacity", "seats", "seat", "จำนวนที่นั่ง", "ความจุ")) if c is not None), None)
        dup_r, with_cap, first_r = [], 0, {}
        for n, r in enumerate(rows, start=2):
            rid = _cellstr(r[i_id]) if i_id is not None and i_id < len(r) else ""
            if rid and rid not in prob.rooms:
                first_r[rid] = same(r)
                nm = _cellstr(r[i_nm]) if i_nm is not None and i_nm < len(r) else rid
                cap = _to_int(r[i_cap]) if i_cap is not None and i_cap < len(r) else None
                with_cap += 1 if cap and cap > 0 else 0
                # no capacity in the file = unconstrained (and reported as "cannot check"); a stated capacity is enforced
                rt = _cellstr(r[i_rt]) if i_rt is not None and i_rt < len(r) else ""
                prob.rooms[rid] = Room(rid, nm or rid, cap if cap and cap > 0 else 10 ** 6, rt or "ทั่วไป", n)
            elif rid:
                dup_r.append((rid, same(r) == first_r.get(rid)))
        if dup_r:
            diff = sorted({t for t, ident in dup_r if not ident})
            note("dup_id", (f"รหัสห้องซ้ำและข้อมูลต่างกัน {len(diff)} รหัส ใช้แถวแรก: {', '.join(diff[:5])}" if diff else
                            f"รหัสห้องซ้ำ {len(dup_r)} แถว ข้อมูลเหมือนกันทุกช่อง นับเป็นห้องเดียว"), fn, "fix" if diff else "info")
        kinds_read = sorted({r.type for r in prob.rooms.values() if r.type != "ทั่วไป"})
        if kinds_read:
            note("rooms_kinds", f"อ่านชนิดห้องจาก room.csv: " + ", ".join(f"{k} {sum(1 for r in prob.rooms.values() if r.type == k)} ห้อง" for k in kinds_read), fn)
        if with_cap:
            note("rooms_capacity", f"อ่านความจุห้องจาก room.csv {with_cap}/{len(prob.rooms)} ห้อง: กลุ่มจะถูกจัดเฉพาะห้องที่จุพอ", fn)
        elif kinds_read:
            note("unspecified_capacity", "ห้อง: ไม่ได้ระบุความจุ → ทุกห้องจุไม่จำกัด (ไม่เดาความจุเอง) · ผลต่อตาราง: กลุ่มใหญ่อาจถูกจัดเข้าห้องเล็ก แต่ชนิดห้องถูกตรวจตามที่ไฟล์ระบุ", fn)
        else:
            note("unspecified_rooms", "ห้อง: ไม่ได้ระบุความจุและประเภท → ทุกห้องใช้แทนกันได้ จุไม่จำกัด · ผลต่อตาราง: กลุ่มใหญ่อาจถูกจัดเข้าห้องเล็ก และวิชาปฏิบัติอาจลงห้องทฤษฎี (ข้อ “วิชาคอมต้องห้องคอม” ตรวจไม่ได้)", fn)
    h, rows, fn = found["student_group"]
    i_id, i_nm, i_n = _col(h, "group_id"), _col(h, "group_name"), _col(h, "student_count")
    i_adv = next((c for c in (_col(h, k) for k in ("advisor", "advisors", "advisor_name", "ครูที่ปรึกษา", "ที่ปรึกษา")) if c is not None), None)
    adv_ok, adv_bad = 0, []
    for n, r in enumerate(rows, start=2):
        gid = _cellstr(r[i_id]) if i_id is not None and i_id < len(r) else ""
        if gid and gid not in prob.groups:
            size = _to_int(r[i_n]) if i_n is not None and i_n < len(r) else None
            nm = _cellstr(r[i_nm]) if i_nm is not None and i_nm < len(r) else gid
            prob.groups[gid] = Group(gid, nm or gid, size or 30, n)
            if i_adv is not None and i_adv < len(r) and _cellstr(r[i_adv]):
                from .conditions import match_teachers
                g = prob.groups[gid]
                g.advisor_text = _cellstr(r[i_adv])
                g.advisors, bad = match_teachers(prob, g.advisor_text)
                adv_ok += len(g.advisors)
                adv_bad += [f"{g.name}: {b}" for b in bad]
    if i_adv is not None:
        note("advisors_read", f"อ่านครูที่ปรึกษาจากคอลัมน์ advisor: จับคู่กับครูในไฟล์ได้ {adv_ok} คน" + (f" · จับคู่ไม่ได้ {len(adv_bad)}: {'; '.join(adv_bad[:3])}" if adv_bad else ""), fn, "fix" if adv_bad else "info")

    # ---- subjects, teaching rights, registrations ----------------------------------------------
    h, rows, fn = found["subject"]
    i_id, i_nm = _col(h, "subject_id"), _col(h, "subject_name")
    i_t, i_p = _anycol(h, ("theory", "theory_hours", "ชั่วโมงทฤษฎี", "ทฤษฎี")), _anycol(h, ("practice", "practice_hours", "ชั่วโมงปฏิบัติ", "ปฏิบัติ"))
    i_srt = _anycol(h, ("room_type", "room", "ห้อง", "ห้องเรียน", "ประเภทห้อง"))
    i_joint = _anycol(h, ("joint", "รวม", "เรียนรวม"))
    i_time = _anycol(h, ("time", "เวลาเรียน", "fixed_time", "เวลา"))
    i_blk = _anycol(h, ("block", "คาบติดกัน", "เรียนติดกัน", "consecutive", "คาบต่อเนื่อง"))
    subj_blk, bad_blk = {}, []
    subj_rt, subj_joint, subj_pin = {}, set(), {}
    subj = {}
    i_cr = _col(h, "credit")
    subj_hrs = {}
    for r in rows:
        sid = _cellstr(r[i_id]) if i_id is not None and i_id < len(r) else ""
        if sid:
            subj_hrs[sid] = (_to_int(r[i_t]) if i_t is not None and i_t < len(r) else None, _to_int(r[i_p]) if i_p is not None and i_p < len(r) else None,
                             _to_int(r[i_cr]) if i_cr is not None and i_cr < len(r) else None)
            th = _to_int(r[i_t]) if i_t is not None and i_t < len(r) else 0
            pr = _to_int(r[i_p]) if i_p is not None and i_p < len(r) else 0
            subj[sid] = (_cellstr(r[i_nm]) if i_nm is not None and i_nm < len(r) else sid, (th or 0) + (pr or 0))
            if i_blk is not None and i_blk < len(r) and _cellstr(r[i_blk]):
                v = _to_int(r[i_blk])
                if v is None or v < 1:
                    bad_blk.append(f"{sid}: '{_cellstr(r[i_blk])}'")
                else:
                    subj_blk[sid] = v
            rt = _cellstr(r[i_srt]) if i_srt is not None and i_srt < len(r) else ""
            if rt and rt not in ("-", "–"):
                subj_rt[sid] = rt
            if i_joint is not None and i_joint < len(r) and _truthy(r[i_joint]):
                subj_joint.add(sid)
            tm = _cellstr(r[i_time]) if i_time is not None and i_time < len(r) else ""
            if tm and tm not in ("-", "–"):   # a fixed time such as "วันพุธ 15.00 - 17.00"
                from . import rules_th
                from .conditions import day_index
                dd, pp = rules_th.parse_days(tm), rules_th.parse_periods(tm, cfg)
                di = day_index(dd[0]) if dd and dd[0] != "ทุกวัน" else None
                if di is not None and pp:
                    subj_pin[sid] = (di, pp["from"] - 1)
    h, rows, fn = found["teach"]
    i_t, i_s = _col(h, "teacher_id"), _col(h, "subject_id")
    can_teach = defaultdict(list)
    for r in rows:
        if i_t is not None and i_s is not None and max(i_t, i_s) < len(r):
            t, s = _cellstr(r[i_t]), _cellstr(r[i_s])
            if t in prob.teachers and t not in can_teach[s]:
                can_teach[s].append(t)
    h, rows, fn = found["register"]
    i_g, i_s = _col(h, "group_id"), _col(h, "subject_id")
    seen, no_teacher, no_periods, unknown_group = set(), set(), set(), set()
    for n, r in enumerate(rows, start=2):
        if i_g is None or i_s is None or max(i_g, i_s) >= len(r):
            continue
        g, s = _cellstr(r[i_g]), _cellstr(r[i_s])
        if not g or not s or (g, s) in seen:
            continue
        seen.add((g, s))
        if g not in prob.groups:   # a typo must not become an invented class that then "passes" every check
            unknown_group.add(g)
            prob.skipped.append(f"register.csv แถว {n}: กลุ่ม {g} ไม่มีใน student_group.csv (วิชา {s}) แก้รหัสกลุ่มใน register.csv หรือเพิ่มกลุ่มใน student_group.csv")
            continue
        name, periods = subj.get(s, (s, 0))
        if periods <= 0:
            no_periods.add(s)
            prob.skipped.append(f"register.csv แถว {n}: กลุ่ม {g} ลงทะเบียนวิชา {s} ซึ่ง" + ("ไม่มีใน subject.csv" if s not in subj else "มี theory+practice เป็น 0"))
            continue
        cands = can_teach.get(s, [])
        if not cands:
            no_teacher.add(s)
        # The data has no "consecutive periods" rule. Real classes are taught in blocks, so teach a subject in
        # blocks of up to 4 periods (5 -> 4+1, 6 -> 4+2, 8 -> 4+4). Measured on this format: 4-period blocks
        # fit the 4-period morning exactly and finish much earlier than an even 3+2 split (which wastes a period).
        block = min(periods, subj_blk.get(s, cfg.max_block))
        prob.courses[f"{g}|{s}"] = Course(f"{g}|{s}", name, g, "", periods, subj_rt.get(s, "ทั่วไป"), block, n, s, list(cands), False,
                                          pin=subj_pin.get(s), joint=("J:" + s) if s in subj_joint else "")
        prob.courses[f"{g}|{s}"].theory, prob.courses[f"{g}|{s}"].practice, prob.courses[f"{g}|{s}"].credit = subj_hrs.get(s, (None, None, None))
        prob.courses[f"{g}|{s}"].block_free = s not in subj_blk
    if not subj_rt:   # the file names no room type per subject: match by subject name to the room kinds room.csv lists
        guess, plain = infer_room_kinds(prob.rooms, {sid: nm for sid, (nm, _p) in subj.items()})
        if guess:
            for c in prob.courses.values():
                c.room_type = guess.get(c.code, plain)
            special = {}
            for sid, k in guess.items():
                if k != plain and any(c.code == sid for c in prob.courses.values()):
                    special.setdefault(k, []).append(subj[sid][0])
            note("room_kind_inferred", "จับคู่ชนิดห้องกับวิชาจากชื่อวิชา (ไฟล์ไม่ได้ระบุ): " + " · ".join(
                 f"{k}: {len(v)} วิชา ({', '.join(v[:4])}{' …' if len(v) > 4 else ''})" for k, v in special.items()) + f" · ที่เหลือใช้ {plain}", fn)
    if cfg.max_block > DEFAULT_BLOCK:   # only so many days have a run this long: a class can hold that many long sessions a week; the others are cut shorter
        slots_long = cfg.days * sum(1 for r in _runs(cfg) if r > DEFAULT_BLOCK)
        by_group: dict = defaultdict(list)
        for c in prob.courses.values():
            if c.block_free and c.block > DEFAULT_BLOCK:
                by_group[c.group_id].append(c)
        for cs in by_group.values():
            # A long day-slot is a scarce thing (one per afternoon). Spend it where it saves the most sessions per slot used:
            # a 5-period subject takes ONE slot and goes from 2 sessions to 1; a 12-period project would take TWO slots and still be 3
            # sessions, while in 4+4+4 it needs none. The others are cut to the ordinary block, so no group asks for more long sessions
            # than the week has (which would leave a piece that can never be placed).
            def worth(c):
                long_n = sum(1 for n in piece_lengths(c.periods, c.block) if n > DEFAULT_BLOCK)
                saved = len(piece_lengths(c.periods, DEFAULT_BLOCK)) - len(piece_lengths(c.periods, c.block))
                return (-(saved / long_n) if long_n else 0, -c.periods, c.id), long_n, saved
            used = 0
            for c in sorted(cs, key=lambda c: worth(c)[0]):
                _k, long_n, saved = worth(c)
                if saved > 0 and used + long_n <= slots_long:
                    used += long_n
                else:
                    c.block = DEFAULT_BLOCK
    if not subj_rt and not any(r.type != "ทั่วไป" for r in prob.rooms.values()):
        note("unspecified_room_kind", "วิชา: ไม่ได้ระบุชนิดห้องที่ต้องใช้ → ใช้ห้องไหนก็ได้ · ผลต่อตาราง: แยกห้องคอมพิวเตอร์/ทฤษฎี/สนามไม่ได้", fn)
    if not any(g.advisors for g in prob.groups.values()):
        note("unspecified_advisor", "กลุ่มเรียน: ไม่ได้ระบุครูที่ปรึกษา → ไม่รู้ว่าใครเป็นที่ปรึกษา · ผลต่อตาราง: เงื่อนไข “วิชาลูกเสือสอนโดยครูที่ปรึกษา” ใช้ไม่ได้จนกว่าจะบอก", found["student_group"][2])
    if subj_rt or subj_joint or subj_pin:
        note("subject_columns", "อ่านข้อมูลเพิ่มของวิชาจากไฟล์: " + " · ".join(x for x in (f"ชนิดห้อง {len(subj_rt)} วิชา" if subj_rt else "",
             f"เรียนรวม {len(subj_joint)} วิชา" if subj_joint else "", f"ล็อกเวลา {len(subj_pin)} วิชา" if subj_pin else "") if x), fn)
    # a joint class of one group is just a class
    for tag in {c.joint for c in prob.courses.values() if c.joint}:
        if sum(1 for c in prob.courses.values() if c.joint == tag) < 2:
            for c in prob.courses.values():
                if c.joint == tag:
                    c.joint = ""
    note("register_loaded", f"อ่านการลงทะเบียน {len(prob.courses)} รายการ รวม {sum(c.periods for c in prob.courses.values())} คาบ "
                            f"(จำนวนคาบของวิชา = ชั่วโมงทฤษฎี + ชั่วโมงปฏิบัติ)", fn)
    longest = max((n for n in _runs(cfg)), default=0)
    too_long = sorted(s for s, v in subj_blk.items() if v > longest > 0)
    if bad_blk or too_long:
        note("block_invalid", (f"คาบติดกันที่ไม่ใช่จำนวนเต็มบวก {len(bad_blk)} วิชา ({'; '.join(bad_blk[:3])}) ใช้นโยบายของระบบแทน " if bad_blk else "")
             + (f"วิชา {', '.join(too_long[:3])} ขอติดกันยาวกว่าช่วงต่อเนื่องที่ยาวที่สุด ({longest} คาบ) จึงแบ่งเป็นช่วงสั้นลง" if too_long else ""), fn, "fix")
    note("block", f"ความยาวช่วงเรียน: " + (f"อ่านจากคอลัมน์ในไฟล์ {len(subj_blk)} วิชา · ที่เหลือ " if subj_blk else "") +
         f"ติดกันครั้งละไม่เกิน {cfg.max_block} คาบ (วิชาที่ยาวกว่านั้นแบ่งเป็นช่วงที่ไม่เหลือคาบเดี่ยว เช่น {cfg.max_block + 1} คาบ เป็น {(cfg.max_block + 2) // 2} + {(cfg.max_block + 1) // 2}"
         + (" ในวันเดียวกัน ท้ายเช้า + ต้นบ่าย คร่อมพักเที่ยง" if cfg.lunch_join else "") + f") · ที่มา: {blk_where}"
         + (" (ใส่ไฟล์ตั้งค่า หรือคอลัมน์ “คาบติดกัน” ใน subject.csv เพื่อกำหนดเอง)" if blk_where == "นโยบายของระบบ" and not subj_blk else ""), fn)
    if no_teacher:
        note("subject_no_teacher", f"{len(no_teacher)} วิชาไม่มีครูใน teach.csv: จัดไม่ได้ (ห้ามให้ครูนอกรายการสอน) "
                                   f"ตัวอย่าง {', '.join(sorted(no_teacher)[:3])}", fn, "fix")
    if no_periods:
        note("subject_no_periods", f"{len(no_periods)} วิชามี theory+practice = 0 หรือไม่พบใน subject.csv: ข้ามไป "
                                   f"({', '.join(sorted(no_periods)[:3])})", fn, "fix")
    if unknown_group:
        note("group_unknown", f"{len(unknown_group)} กลุ่มที่ลงทะเบียนแต่ไม่อยู่ใน student_group.csv: ข้ามแถวเหล่านั้น ไม่สร้างกลุ่มให้เอง ({', '.join(sorted(unknown_group)[:3])})", fn, "fix")
    if not prob.rooms:
        prob.notes.append("ไม่มี room.csv: ระบบสร้างห้องให้อัตโนมัติ")
    return prob, issues


# ---------------------------------------------------------------- output.csv
HEADER = ["group_id", "day", "period", "subject_id", "teacher_id", "room_id"]  # exactly the organisers' 6 columns: no timeslot_id


def to_output_csv(prob: Problem, placements: list[Placement]) -> bytes:
    """One row per (group, period), exactly as in the organisers' output.csv -- except a class that one teacher gives to a pair of groups
    together, which is ONE row (under the first group of the pair): the judges' validator counts such a subject once for the pair, so a
    row for each group is "hours exceeded", a teacher / room / group clash all at once."""
    cfg = prob.config
    tid_of = cfg.timeslot_ids or {}
    days = cfg.day_labels or [f"D{i + 1}" for i in range(cfg.days)]
    rows = []
    followers = prob.joint_followers()   # the 2nd, 3rd ... group of a joint class: its rows are the first group's rows
    for pl in placements:
        if pl.course_id in followers:
            continue
        c = prob.courses[pl.course_id]
        for i in range(pl.length):
            d, p = pl.day, pl.start + i
            if tid_of.get(f"{d},{p}") is None:   # never place outside the source slots: a bug to surface, not hide (timeslot_id itself is not in the organisers' output, only used here to validate)
                raise ValueError(f"วิชา {c.id} ถูกวางที่วัน {d + 1} คาบ {p + 1} ซึ่งไม่มีใน timeslot.csv")
            rows.append((c.group_id, d, p, days[d] if d < len(days) else d,
                         p + 1, c.code or c.id, c.teacher_id, pl.room_id))
    rows.sort(key=lambda r: (r[0], r[1], r[2]))
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(HEADER)
    for g, d, p, dl, pn, sid, teacher, room in rows:
        w.writerow([g, dl, pn, sid, teacher, room])
    return buf.getvalue().encode("utf-8")


# ---------------------------------------------------------------- sample files (for the template/demo)
def sample_files(groups: int = 6, teachers_per_subject: int = 2, seed: int = 3) -> list[tuple[str, bytes]]:
    """A small dataset in the organisers' format (invented data, only to try the importer)."""
    import random
    rng = random.Random(seed)
    names = ["ภาษาไทย", "ภาษาอังกฤษ", "คณิตศาสตร์", "การเขียนโปรแกรม", "ฐานข้อมูล", "เครือข่าย", "ปัญญาประดิษฐ์", "เว็บแอปพลิเคชัน", "กิจกรรม", "พลศึกษา"]
    subjects = [(f"3{i:04d}-{1500 + i}", names[i], (2, 1, 3, 1, 2)[i % 5], (0, 2, 0, 2, 2)[i % 5]) for i in range(len(names))]
    n_teachers = max(6, len(subjects) * teachers_per_subject // 2)

    def mk(rows, header):
        b = io.StringIO(); w = csv.writer(b, lineterminator="\n"); w.writerow(header); w.writerows(rows)
        return b.getvalue().encode("utf-8")
    teach = []
    for si, (sid, *_x) in enumerate(subjects):
        for k in range(teachers_per_subject):
            teach.append([f"T{(si * teachers_per_subject // 2 + k) % n_teachers + 1:02d}", sid])
    days = ["Mon", "Tue", "Wed", "Thu", "Fri"]
    ts = []
    tid = 0
    for d in days:
        for p in range(1, 13):
            tid += 1
            ts.append([tid, d, p, f"{7 + p:02d}:00", f"{8 + p:02d}:00"])
    reg = []
    for g in range(1, groups + 1):
        for sid, *_x in rng.sample(subjects, 8):
            reg.append([f"G{g}", sid])
    return [
        ("teacher.csv", mk([[f"T{i:02d}", f"ครูคนที่ {i}"] for i in range(1, n_teachers + 1)], ["teacher_id", "teacher_name"])),
        ("room.csv", mk([[5300 + i, f"ห้อง {5300 + i}"] for i in range(1, groups + 3)], ["room_id", "room_name"])),
        ("student_group.csv", mk([[f"G{g}", f"กลุ่ม {g}", rng.randint(20, 40), "T01"] for g in range(1, groups + 1)],
                                 ["group_id", "group_name", "student_count", "advisor"])),
        ("subject.csv", mk([[sid, nm, th, pr, th + pr] for sid, nm, th, pr in subjects], ["subject_id", "subject_name", "theory", "practice", "credit"])),
        ("teach.csv", mk(teach, ["teacher_id", "subject_id"])),
        ("timeslot.csv", mk(ts, ["timeslot_id", "day", "period", "start", "end"])),
        ("register.csv", mk(reg, ["group_id", "subject_id"])),
    ]
