"""run.sh / run.bat make a .env only for what the host does not already provide (Codespaces secrets, exported variables)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app import makeenv  # noqa: E402

KEYS = ("TT_SECRET", "TT_ADMIN_PASSWORD", "TT_TEACHER_PASSWORD", "TT_STUDENT_PASSWORD")


def test_nothing_is_made_when_the_environment_has_everything(tmp_path, monkeypatch, capsys):
    for k in KEYS:
        monkeypatch.setenv(k, "from-secrets")
    path = tmp_path / ".env"
    assert makeenv.main(str(path)) == 0
    assert not path.exists()


def test_only_the_missing_ones_are_made(tmp_path, monkeypatch, capsys):
    for k in KEYS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("TT_ADMIN_PASSWORD", "mine")
    path = tmp_path / ".env"
    makeenv.main(str(path))
    written = dict(line.split("=", 1) for line in path.read_text().splitlines())
    assert "TT_ADMIN_PASSWORD" not in written and {"TT_SECRET", "TT_TEACHER_PASSWORD", "TT_STUDENT_PASSWORD"} <= set(written)
    assert "mine" not in capsys.readouterr().out
