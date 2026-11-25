"""The organisers' 7-CSV format. The checker below is written straight from the 8 rules in their
document and shares no code with the app's own verifier."""
import csv, io, os, sys, tempfile
os.environ["TT_DATA_DIR"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from collections import Counter, defaultdict
from app import official
from app.agent import run_agent
from app.loader import auto_load


def rows(files, name):
    data = dict(files)[name].decode("utf-8-sig")
    return list(csv.DictReader(io.StringIO(data)))


def check_rules(files, out_bytes):
    """Return the list of violated rules (1-8) for an output.csv, per the document."""
    out = list(csv.DictReader(io.StringIO(out_bytes.decode("utf-8"))))
    subj = {r["subject_id"]: int(r["theory"]) + int(r["practice"]) for r in rows(files, "subject.csv")}
    reg = defaultdict(set)
    for r in rows(files, "register.csv"):
        reg[r["group_id"]].add(r["subject_id"])
    teach = {(r["teacher_id"], r["subject_id"]) for r in rows(files, "teach.csv")}
    slot = {r["timeslot_id"]: (r["day"], int(r["period"])) for r in rows(files, "timeslot.csv")}
    bad = set()
    per_gs = Counter((r["group_id"], r["subject_id"]) for r in out)
    for g, subs in reg.items():                                                     # 1: periods = theory + practice
        for s in subs:
            if per_gs[(g, s)] != subj[s]:
                bad.add(1)
    if any(int(r["period"]) == 5 for r in out):                                     # 2: period 5 is a break
        bad.add(2)
    got = defaultdict(set)
    for r in out:
        got[r["group_id"]].add(r["subject_id"])
    if any(got[g] != reg[g] for g in reg):                                          # 3: same subjects as registered
        bad.add(3)
    if len(out) != sum(subj[s] for subs in reg.values() for s in subs):             # 4: total periods
        bad.add(4)
    per_day = Counter((r["group_id"], r["day"]) for r in out)
    if any(n > 10 for n in per_day.values()):                                       # 5: <= 10 periods a day
        bad.add(5)
    t_use = Counter((r["teacher_id"], r["timeslot_id"]) for r in out)
    if any(n > 1 for n in t_use.values()):                                          # 6: teacher not in 2 places
        bad.add(6)
    r_use = Counter((r["room_id"], r["timeslot_id"]) for r in out)
    if any(n > 1 for n in r_use.values()):                                          # 7: room used once per period
        bad.add(7)
    if any((r["teacher_id"], r["subject_id"]) not in teach for r in out):           # 8: only subjects they may teach
        bad.add(8)
    if any(slot.get(r["timeslot_id"]) != (r["day"], int(r["period"])) for r in out):  # ids match timeslot.csv
        bad.add("timeslot")
    return sorted(bad, key=str)


def test_importer_reads_the_documented_files():
    files = official.sample_files(groups=6)
    prob, issues = auto_load(files)
    assert prob.source_format == "official"
    assert (prob.config.days, prob.config.periods, prob.config.break_after, prob.config.group_max_per_day) == (5, 12, [5], 10)
    assert prob.config.timeslot_ids["1,0"] == "13"                                   # Tuesday period 1 = timeslot 13 (as in the sample)
    assert len(prob.groups) == 6 and len(prob.courses) == 48
    assert all(c.teacher_id and c.teacher_id in c.candidates for c in prob.courses.values())   # teacher picked from teach.csv
    assert all(r.capacity > 10 ** 5 for r in prob.rooms.values())                    # no capacity in the data = not checked


def test_output_csv_satisfies_all_eight_rules():
    files = official.sample_files(groups=8)
    prob, _ = auto_load(files)
    run = run_agent(prob, "cpsat", 1, 15)
    assert run.verification["ok"], run.verification["checks"]
    out = official.to_output_csv(prob, run.placements)
    assert out.splitlines()[0] == b"group_id,timeslot_id,day,period,subject_id,teacher_id,room_id"
    assert check_rules(files, out) == []


def test_checker_catches_violations():
    files = official.sample_files(groups=4)
    prob, _ = auto_load(files)
    run = run_agent(prob, "cpsat", 1, 8)
    lines = official.to_output_csv(prob, run.placements).decode().splitlines()
    # break the output on purpose: move one row into period 5 and duplicate a teacher slot
    parts = lines[1].split(",")
    parts[3] = "5"
    broken = "\n".join([lines[0], ",".join(parts)] + lines[2:])
    assert 2 in check_rules(files, broken.encode())


def test_subject_without_a_teacher_is_reported_not_given_to_a_stranger():
    files = official.sample_files(groups=3)
    kept = [r for r in rows(files, "teach.csv") if r["subject_id"] != "30000-1500"]   # nobody may teach the first subject
    buf = io.StringIO(); w = csv.writer(buf, lineterminator="\n"); w.writerow(["teacher_id", "subject_id"])
    w.writerows([[r["teacher_id"], r["subject_id"]] for r in kept])
    files = [(n, buf.getvalue().encode() if n == "teach.csv" else d) for n, d in files]
    prob, issues = auto_load(files)
    assert any(i.kind == "subject_no_teacher" for i in issues)
    run = run_agent(prob, "cpsat", 1, 8)
    assert run.verification["conflicts"] == 0
    assert all("ไม่มีครู" in " ".join(u["reasons"]) for u in run.unplaced)
    out = official.to_output_csv(prob, run.placements)
    assert 8 not in check_rules(files, out)                                           # still never a teacher outside teach.csv


def test_file_names_may_differ_from_the_document():
    files = [("student_groups.csv" if n == "student_group.csv" else n, d) for n, d in official.sample_files(groups=2)]
    prob, _ = auto_load(files)                                                        # the doc uses both spellings
    assert prob.source_format == "official" and len(prob.groups) == 2
