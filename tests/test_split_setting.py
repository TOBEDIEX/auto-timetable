"""The "split a subject into a morning and an afternoon part" setting: off by default, written to the college's own settings table."""
import os
import sys
import tempfile

os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from fastapi.testclient import TestClient

from app import official
from app.main import app


def test_setting_is_off_then_on_then_off_again_and_survives_a_reread():
    c = TestClient(app, raise_server_exceptions=False)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    files = [("files", (n, d, "text/csv")) for n, d in official.sample_files()]
    r = c.post("/api/auto/import", files=files, data={"start": "false"}, headers={"X-College-New": "split-" + os.urandom(3).hex()})
    assert r.status_code == 200, r.text
    h = {"X-College": r.headers["x-college"]}
    get = lambda: c.get("/api/prep", headers=h).json()["settings"]
    assert get()["split"] is False
    on = c.put("/api/settings", headers=h, json={"split": "on"})
    assert on.status_code == 200, on.text
    assert get()["split"] is True and "ไฟล์ตั้งค่า" in get()["sources"]["split"]
    off = c.put("/api/settings", headers=h, json={"split": "default"})
    assert off.status_code == 200 and get()["split"] is False
