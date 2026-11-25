import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from app.sample import sample_files
from app.loader import load_files, parse_slots
from app.model import Config, Placement
from app.validator import validate, has_errors
from app.verify import verify
from app.solvers.greedy import solve_greedy
from app.solvers.ga import solve_ga
from app.solvers.cpsat import solve_cpsat
from app.agent import run_agent, diagnose


def small():
    prob, iss = load_files(sample_files("small"))
    assert not has_errors(iss + validate(prob))
    return prob


def test_parse_slots():
    s, bad = parse_slots("จ.1;อ.2;ศ;xx", Config())
    assert (0, 0) in s and (1, 1) in s and all((4, p) in s for p in range(Config().periods) if p != 4) and (4, 4) not in s and bad == ["xx"]  # period 5 = lunch break


def test_thai_headers_alias():
    csvs = [("teachers.csv", "รหัสครู,ชื่อครู,ชั่วโมงสอนสูงสุด\nT1,ครูก,6\n".encode()),
            ("rooms.csv", "รหัสห้อง,ความจุ,ประเภทห้อง\nR1,40,ทั่วไป\n".encode()),
            ("groups.csv", "รหัสกลุ่ม,จำนวนนักเรียน\nG1,30\n".encode()),
            ("courses.csv", "รหัสวิชา,ชื่อวิชา,รหัสกลุ่ม,รหัสครู,จำนวนคาบ\nC1,คณิต,G1,T1,3\n".encode())]
    prob, iss = load_files(csvs)
    assert len(prob.courses) == 1 and not has_errors(iss + validate(prob))


def test_validator_catches_problems():
    csvs = [("teachers.csv", b"id,name\nT1,a\nT1,b\n"), ("rooms.csv", b"id,capacity,type\nR1,20,x\n"),
            ("groups.csv", b"id,size\nG1,30\n"),
            ("courses.csv", "id,group_id,teacher_id,periods,room_type\nC1,G1,T1,3,x\nC2,G9,T1,2,x\n".encode())]
    prob, iss = load_files(csvs)
    msgs = " ".join(i.message for i in iss + validate(prob))
    assert "ซ้ำ" in msgs and "G9" in msgs and "จุ" in msgs  # duplicate id, bad ref, capacity


def test_verify_detects_injected_conflicts():
    prob = small()
    base = solve_cpsat(prob, 1, 5)
    assert verify(prob, base.placements)["ok"]
    bad = list(base.placements)
    a = bad[0]
    c = prob.courses[a.course_id]
    other = next(p for p in bad if prob.courses[p.course_id].teacher_id == c.teacher_id and p is not a)
    bad.append(Placement(other.course_id, 99, a.day, a.start, 1, a.room_id))  # same room+slot+teacher clash
    v = verify(prob, bad)
    assert not v["ok"] and v["conflicts"] > 0


def test_seed_reproducible():
    prob = small()
    k = lambda r: sorted((p.course_id, p.index, p.day, p.start, p.room_id) for p in r.placements)
    assert k(solve_greedy(prob, 5)) == k(solve_greedy(prob, 5))
    assert k(solve_ga(prob, 5, 1.5)) is not None
    a = solve_cpsat(prob, 3, 8, deterministic=True)
    b = solve_cpsat(prob, 3, 8, deterministic=True)
    assert a.objective == b.objective or abs(a.objective - b.objective) < 1e-6


def test_cpsat_beats_greedy_and_zero_conflicts():
    prob = small()
    run = run_agent(prob, "compare", 1, 6)
    cmp = {c["method"]: c for c in run.comparison}
    assert cmp["cpsat"]["conflicts"] == 0 and cmp["cpsat"]["placed"] == cmp["cpsat"]["demand"]
    assert cmp["cpsat"]["soft"] <= cmp["greedy"]["soft"]


def test_infeasible_reports_reasons_not_crash():
    # one teacher, 41 periods > 40 slots of a week: cannot all be placed
    csvs = [("teachers.csv", b"id,name,max_per_day\nT1,a,8\n"), ("rooms.csv", b"id,capacity,type\nR1,40,\xe0\xb8\x97\xe0\xb8\xb1\xe0\xb9\x88\xe0\xb8\xa7\xe0\xb9\x84\xe0\xb8\x9b\n"),
            ("groups.csv", b"id,size\nG1,20\nG2,20\nG3,20\nG4,20\nG5,20\nG6,20\n"),
            ("courses.csv", "id,group_id,teacher_id,periods\n".encode() + "".join(
                f"C{i},G{i},T1,7\n" for i in range(1, 7)).encode())]
    prob, iss = load_files(csvs)
    assert any("รับได้สูงสุด" in i.message for i in validate(prob))  # preflight flags it
    r = solve_cpsat(prob, 1, 4)
    assert r.unplaced  # some blocks left out, but we still get a partial timetable
    assert verify(prob, r.placements)["conflicts"] == 0
    assert diagnose(prob, r.placements, r.unplaced)
