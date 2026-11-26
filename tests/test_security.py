import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from app import makeenv, security

SAFE = {"TT_SECRET": "x" * 32, "TT_ADMIN_PASSWORD": "Qw3rty-pass", "TT_TEACHER_PASSWORD": "Tt3acher-pass", "TT_STUDENT_PASSWORD": "St3dent-pass"}


def test_defaults_are_detected_and_safe_values_pass():
    assert set(security.insecure_defaults({})) == set(security.KNOWN_DEFAULTS)
    assert security.insecure_defaults(SAFE) == []
    assert security.insecure_defaults({**SAFE, "TT_ADMIN_PASSWORD": "admin1234"}) == ["TT_ADMIN_PASSWORD"]


def test_require_secure_refuses_to_start_on_defaults():
    with pytest.raises(SystemExit) as e:
        security.enforce({"TT_REQUIRE_SECURE": "1", **{**SAFE, "TT_SECRET": "dev-secret-change-me"}})
    assert "TT_SECRET" in str(e.value)
    security.enforce({"TT_REQUIRE_SECURE": "1", **SAFE})   # fine
    security.enforce({"TT_ADMIN_PASSWORD": "admin1234"})   # only warns without TT_REQUIRE_SECURE


def test_makeenv_writes_random_values_once(tmp_path, capsys):
    p = tmp_path / ".env"
    assert makeenv.main(str(p)) == 0
    first = p.read_text()
    vals = dict(l.split("=", 1) for l in first.splitlines())
    assert set(vals) == {"TT_SECRET", "TT_ADMIN_PASSWORD", "TT_TEACHER_PASSWORD", "TT_STUDENT_PASSWORD", "PORT"}
    assert security.insecure_defaults(vals) == [] and len(vals["TT_SECRET"]) >= 32
    assert len({vals["TT_ADMIN_PASSWORD"], vals["TT_TEACHER_PASSWORD"], vals["TT_STUDENT_PASSWORD"]}) == 3
    makeenv.main(str(p))
    assert p.read_text() == first  # never overwrites


def test_server_process_refuses_defaults_when_required(tmp_path):
    root = os.path.dirname(os.path.dirname(__file__))
    env = {**os.environ, "TT_REQUIRE_SECURE": "1", "TT_DATA_DIR": str(tmp_path)}
    for k in security.KNOWN_DEFAULTS:
        env.pop(k, None)
    r = subprocess.run([sys.executable, "-c", "import app.main"], cwd=root, env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode != 0 and "ไม่เริ่มระบบ" in (r.stderr + r.stdout)
    env.update(SAFE)
    ok = subprocess.run([sys.executable, "-c", "import app.main"], cwd=root, env=env, capture_output=True, text=True, timeout=60)
    assert ok.returncode == 0, ok.stderr


def test_me_reports_insecure_only_to_admin():
    from fastapi.testclient import TestClient
    os.environ.setdefault("TT_DATA_DIR", __import__("tempfile").mkdtemp())
    from app.main import app
    a = TestClient(app)
    a.post("/api/login", json={"username": "admin", "password": os.environ.get("TT_ADMIN_PASSWORD", "admin1234")})
    t = TestClient(app)
    t.post("/api/login", json={"username": "teacher", "password": os.environ.get("TT_TEACHER_PASSWORD", "teacher1234")})
    assert isinstance(a.get("/api/me").json()["insecure"], list)
    assert t.get("/api/me").json()["insecure"] == []


def test_run_sh_keeps_a_port_given_by_the_caller():
    import pathlib
    s = pathlib.Path(__file__).resolve().parents[1].joinpath("run.sh").read_text()
    assert s.index('CALLER_PORT="${PORT:-}"') < s.index("done < .env") < s.index('PORT="$CALLER_PORT"')


def test_login_page_lists_only_the_published_default_accounts_that_are_still_in_use():
    from app import security
    assert security.default_accounts({}) == {"admin": "admin1234", "teacher": "teacher1234", "student": "student1234"}
    safe = {"TT_ADMIN_PASSWORD": "x9!long-random", "TT_TEACHER_PASSWORD": "teacher1234", "TT_STUDENT_PASSWORD": "change-me"}
    assert security.default_accounts(safe) == {"teacher": "teacher1234"}      # never reveals a non-default or placeholder value
    assert security.default_accounts({"TT_ADMIN_PASSWORD": "", "TT_TEACHER_PASSWORD": "q", "TT_STUDENT_PASSWORD": "q"}) == {}


def test_loginhint_endpoint_is_public_and_matches_the_running_config():
    from fastapi.testclient import TestClient
    from app.main import app
    r = TestClient(app).get("/api/loginhint")        # no login
    assert r.status_code == 200 and set(r.json()) == {"accounts"}
    import os
    from app import security
    assert r.json()["accounts"] == security.default_accounts(os.environ)
