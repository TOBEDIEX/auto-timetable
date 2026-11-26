"""The competition score sheet, checked on the real example dataset (1 group, 42 periods, 9 teachers)."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app import archives, rubric  # noqa: E402
from app.agent import run_agent  # noqa: E402
from app.loader import auto_load  # noqa: E402

FIX = os.path.join(os.path.dirname(__file__), "fixtures", "official_dataset.rar")


@pytest.fixture(scope="module")
def solved():
    try:
        files, _ = archives.expand([("x.rar", open(FIX, "rb").read())])
    except archives.ArchiveError:
        pytest.skip("libarchive not available")
    prob, _ = auto_load(files)
    run = run_agent(prob, "cpsat", 1, 8)
    return prob, run, {i["n"]: i for i in rubric.evaluate(prob, run.placements, run.verification, run.metrics)}


def test_real_example_dataset_shape(solved):
    prob, run, _ = solved
    assert len(prob.groups) == 1 and sum(c.periods for c in prob.courses.values()) == 42 and len(prob.teachers) == 9
    assert run.verification["ok"]


def test_minimum_hours_for_everybody_is_proved_impossible_on_this_data(solved):
    it = solved[2][2]
    assert it["status"] == "violate" and it["unavoidable"] and "162" in it["detail"] and "42" in it["detail"], it


def test_clash_rows_pass_and_unknown_attributes_are_not_counted_as_passed(solved):
    r = solved[2]
    assert all(r[n]["status"] == "ok" for n in (3, 4, 5, 6, 10))
    for n in (1, 7, 13, 14, 17, 18):
        assert r[n]["status"] == "na", (n, r[n])         # the data has no positions / departments / scouts / room types
    assert rubric.summary(list(r.values()))["na"] >= 6


def test_late_rows_compare_with_the_proved_minimum(solved):
    it = solved[2][9]
    assert "เลี่ยงได้เหลือแค่ 1 วัน" in it["detail"] or it["status"] == "ok", it


def test_report_endpoint_carries_the_rubric():
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app)
    assert c.post("/api/login", json={"username": "admin", "password": "admin1234"}).status_code == 200
    assert c.get("/api/auto/sample/small?start=false").status_code == 200
    assert c.post("/api/generate", json={"method": "cpsat", "seed": 1, "time_limit": 4, "quality": "fast"}).status_code == 200
    import time
    for _ in range(60):
        time.sleep(1)
        r = c.get("/api/report")
        if r.status_code == 200:
            break
    rb = r.json()["rubric"]
    assert len(rb["items"]) == 17 and rb["summary"]["total"] == 17
