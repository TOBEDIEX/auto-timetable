"""A college whose name the system knows shows its logo; one that uploads its own shows that."""
import os
import sys
import tempfile
from urllib.parse import quote

os.environ.setdefault("TT_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from fastapi.testclient import TestClient

from app import college_logos, official
from app.main import app


def test_name_matching_ignores_spaces_and_case():
    assert college_logos.find("วิทยาลัยเทคนิคร้อยเอ็ด") is not None
    assert college_logos.find(" วิทยาลัยเทคนิค ร้อยเอ็ด ") is not None
    assert college_logos.find("วิทยาลัยที่ไม่มีตรา") is None and college_logos.find("") is None
    assert college_logos.url_for("วิทยาลัยเทคนิคร้อยเอ็ด").startswith("/static/college_logos/")


def _admin():
    c = TestClient(app, raise_server_exceptions=False)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    return c


def _college(c, name):
    files = [("files", (n, d, "text/csv")) for n, d in official.sample_files()]
    r = c.post("/api/auto/import", files=files, data={"start": "false"}, headers={"X-College-New": quote(name)})
    assert r.status_code == 200, r.text
    return {"X-College": r.headers["x-college"]}


def test_list_carries_the_logo_and_an_upload_wins():
    c = _admin()
    h1 = _college(c, "วิทยาลัยเทคนิคร้อยเอ็ด" + "")
    rows = {x["name"]: x for x in c.get("/api/colleges").json()["colleges"]}
    assert rows["วิทยาลัยเทคนิคร้อยเอ็ด"]["logo"].startswith("/static/college_logos/")
    h2 = _college(c, "วิทยาลัยทดสอบไม่มีตรา")
    assert {x["name"]: x for x in c.get("/api/colleges").json()["colleges"]}["วิทยาลัยทดสอบไม่มีตรา"]["logo"] == ""
    png = college_logos.find("วิทยาลัยเทคนิคร้อยเอ็ด").read_bytes()
    assert c.post("/api/report/logo", files={"file": ("l.png", png, "image/png")}, headers=h2).status_code == 200
    mine = {x["name"]: x for x in c.get("/api/colleges").json()["colleges"]}["วิทยาลัยทดสอบไม่มีตรา"]
    assert mine["logo"].startswith(f"/api/colleges/{mine['id']}/logo")
    got = c.get(mine["logo"])
    assert got.status_code == 200 and got.content == png and got.headers["content-type"] == "image/png"
    assert c.get("/api/report/meta", headers=h1).json()["logo"] == "matched" and c.get("/api/report/meta", headers=h2).json()["logo"] == "custom"
