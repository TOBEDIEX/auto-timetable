"""Writes the files used in the demonstration into docs/demo-data/ (see docs/DEMO_SCRIPT.md):

  paper_set/    the competition paper's case: 3 classes, department teachers with positions and hour ranges, typed rooms,
                the scouts' joint class at the field, in the 7-file format with the optional columns and a small config.csv
  paper_broken/ the same set with most registrations pointing at subjects that do not exist: the system stops (red bar)
                and the file editor is the way out

    python tools/make_demo_data.py
"""
import csv
import io
import os
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))
from test_joint_paper import paper_files  # noqa: E402


def write(dirname, files):
    d = os.path.join(ROOT, "docs", "demo-data", dirname)
    os.makedirs(d, exist_ok=True)
    for name, data in files:
        open(os.path.join(d, name), "wb").write(data)
    print(dirname, [n for n, _ in files])


files = paper_files()
files.append(("config.csv", "ภาคเรียน,2\nปีการศึกษา,2569\nตารางที่,1\nวันที่เริ่ม,19/10/2569\nวันที่สิ้นสุด,20/02/2570\n".encode("utf-8")))
write("paper_set", files)

broken = []
for name, data in files:
    if name == "register.csv":
        rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
        out = [rows[0]] + [r if i < 6 else [r[0], f"BAD-{i}"] for i, r in enumerate(rows[1:])]
        b = io.StringIO()
        csv.writer(b, lineterminator="\n").writerows(out)
        data = b.getvalue().encode("utf-8")
    broken.append((name, data))
write("paper_broken", broken)
