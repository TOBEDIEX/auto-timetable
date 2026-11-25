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
