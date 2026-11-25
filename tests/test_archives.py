import io
import os
import sys
import tempfile
import zipfile

os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import pytest
from fastapi.testclient import TestClient

from app import archives, official
from app.main import app


def _zip(members, password=False):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in members:
            z.writestr(name, data)
    return buf.getvalue()


def test_zip_with_a_folder_is_read_like_loose_files():
    fs = official.sample_files()
    z = _zip([("dataset/" + n, d) for n, d in fs] + [("dataset/readme.pdf", b"x"), ("__MACOSX/._x.csv", b"x"), (".hidden.csv", b"x")])
    out, notes = archives.expand([("dataset.zip", z)])
    assert sorted(n for n, _ in out) == sorted(n for n, _ in fs)
    assert any("readme.pdf" in m for _, m in notes)


def test_hostile_names_and_duplicates_are_flattened():
    z = _zip([("../../etc/passwd.csv", b"a,b\n1,2\n"), ("a/x.csv", b"1"), ("b/x.csv", b"2")])
    out, _ = archives.expand([("z.zip", z)])
    names = [n for n, _ in out]
    assert all("/" not in n and ".." not in n for n in names) and len(set(names)) == 3


def test_bad_archives_give_a_message():
    for name, data, word in [("a.rar", b"Rar!", "zip"), ("a.7z", b"7z", "zip"), ("bad.zip", b"not a zip", "สมบูรณ์"), ("empty.zip", _zip([("x.pdf", b"x")]), "ไม่พบไฟล์ข้อมูล")]:
        with pytest.raises(archives.ArchiveError) as e:
            archives.expand([(name, data)])
        assert word in str(e.value)


def test_zip_bomb_is_refused(monkeypatch):
    z = _zip([("big.csv", b"0" * (30 * 1024 * 1024))])  # 30 MB of zeros compresses to ~30 KB (ratio ~1000)
    with pytest.raises(archives.ArchiveError) as e:
        archives.expand([("bomb.zip", z)])
    assert "ผิดปกติ" in str(e.value)
    monkeypatch.setattr(archives, "MAX_TOTAL", 1024)
    with pytest.raises(archives.ArchiveError):
        archives.expand([("big.zip", _zip([("a.csv", os.urandom(4096))]))])


def test_upload_of_a_zip_through_the_api():
    c = TestClient(app)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    z = _zip([("dataset/" + n, d) for n, d in official.sample_files()])
    r = c.post("/api/auto/import", files=[("files", ("dataset.zip", z, "application/zip"))], data={"start": "false"})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["job_id"] is None and j["summary"]["groups"] > 0 and len(j["files"]) == 7
    rar = c.post("/api/auto/import", files=[("files", ("dataset.rar", b"Rar!\x1a\x07", "application/x-rar"))], data={"start": "false"})
    assert rar.status_code == 422 and "zip" in rar.json()["detail"]


# ---------------- rar / 7z / tar via libarchive ----------------
FIXTURE_RAR = os.path.join(os.path.dirname(__file__), "fixtures", "official_dataset.rar")
needs_libarchive = pytest.mark.skipif(archives.libarchive is None, reason="libarchive not installed on this machine")


@needs_libarchive
def test_real_rar_from_the_organisers_files():
    out, _ = archives.expand([("dataset.rar", open(FIXTURE_RAR, "rb").read())])
    assert sorted(n for n, _ in out) == ["register.csv", "room.csv", "student_group.csv", "subject.csv", "teach.csv", "teacher.csv", "timeslot.csv"]
    assert all(len(d) > 100 for _, d in out)


@needs_libarchive
def test_tar_gz_and_single_gz_and_traversal():
    import gzip
    import tarfile
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for n, d in official.sample_files():
            ti = tarfile.TarInfo("data/" + n)
            ti.size = len(d)
            t.addfile(ti, io.BytesIO(d))
        evil = tarfile.TarInfo("../../evil.csv")
        evil.size = 3
        t.addfile(evil, io.BytesIO(b"a,b"))
        link = tarfile.TarInfo("link.csv")
        link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
        t.addfile(link)
    out, _ = archives.expand([("d.tar.gz", buf.getvalue())])
    names = [n for n, _ in out]
    assert "evil.csv" in names and all("/" not in n for n in names) and "link.csv" not in names and len(names) == 8
    one, _ = archives.expand([("teacher.csv.gz", gzip.compress(official.sample_files()[0][1]))])
    assert one[0][0] == "teacher" or one[0][0].startswith("teacher")  # single compressed file keeps its stem


@needs_libarchive
def test_7z_when_the_tool_exists(tmp_path):
    import shutil
    import subprocess
    if not shutil.which("7z"):
        pytest.skip("no 7z tool to build a fixture")
    d = tmp_path / "dataset"
    d.mkdir()
    for n, data in official.sample_files():
        (d / n).write_bytes(data)
    subprocess.run(["7z", "a", "-bd", str(tmp_path / "x.7z"), str(d)], check=True, capture_output=True)
    out, _ = archives.expand([("x.7z", (tmp_path / "x.7z").read_bytes())])
    assert len(out) == 7


def test_without_libarchive_the_user_is_told_to_send_a_zip(monkeypatch):
    monkeypatch.setattr(archives, "libarchive", None)
    with pytest.raises(archives.ArchiveError) as e:
        archives.expand([("dataset.rar", b"Rar!")])
    assert "zip" in str(e.value) and "เซิร์ฟเวอร์นี้ยังไม่รองรับ" in str(e.value)


@needs_libarchive
def test_upload_of_the_real_rar_through_the_api():
    c = TestClient(app)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    r = c.post("/api/auto/import", files=[("files", ("dataset.rar", open(FIXTURE_RAR, "rb").read(), "application/x-rar"))], data={"start": "false"})
    assert r.status_code == 200, r.text
    j = r.json()
    assert len(j["files"]) == 7 and all(f["status"] == "ok" for f in j["files"]) and j["summary"]["groups"] > 0


# ---------------- step 2: cross-file findings and previews ----------------
def test_crosscheck_names_the_problem_and_what_happens_next():
    from app import filecheck
    from app.loader import auto_load
    files = dict(official.sample_files())
    subj_ids = [l.split(",")[0] for l in files["subject.csv"].decode().splitlines()[1:] if l.strip()]
    files["register.csv"] += f"G99,{subj_ids[0]}\nG1,NOPE-1\n".encode()      # unknown group, unknown subject
    files["teach.csv"] += b"T99," + subj_ids[0].encode() + b"\n"             # unknown teacher
    fs = list(files.items())
    prob, _ = auto_load(fs)
    msgs = [f["message"] for f in filecheck.crosscheck(fs, prob)]
    assert any("G99" in m for m in msgs) and any("NOPE-1" in m for m in msgs) and any("T99" in m for m in msgs)


def test_orphan_subject_is_an_error_and_clean_data_is_ok():
    from app import filecheck
    from app.loader import auto_load
    fs = official.sample_files()
    prob, _ = auto_load(fs)
    levels = {f["level"] for f in filecheck.crosscheck(fs, prob)}
    assert "error" not in levels
    files = dict(fs)
    files["teach.csv"] = b"teacher_id,subject_id\n"  # nobody may teach anything
    fs2 = list(files.items())
    prob2, _ = auto_load(fs2)
    out = filecheck.crosscheck(fs2, prob2)
    assert any(f["level"] == "error" and "ไม่มีครูที่สอนได้" in f["message"] for f in out)


def test_feasibility_flags_overloaded_group_and_teacher():
    from app import filecheck
    from app.loader import auto_load
    from app import sample
    prob = auto_load(sample.sample_files("small"))[0]
    c = next(iter(prob.courses.values()))
    c.periods = 200
    out = filecheck.feasibility(prob)
    assert any(f["level"] == "error" and "กลุ่ม" in f["message"] for f in out) and any("ครู" in f["message"] for f in out)


def test_previews_are_returned_for_each_table():
    from app import filecheck
    rep = filecheck.check_files(official.sample_files())
    assert all(r["preview"] and r["preview"]["headers"] and 1 <= len(r["preview"]["rows"]) <= 5 for r in rep)
