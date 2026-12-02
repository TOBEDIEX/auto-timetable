"""The backup tool: a consistent copy of a database that is being used, kept for a while, put back on request."""
import datetime as dt
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import backup  # noqa: E402


def _db(path: Path, n: int = 3):
    con = sqlite3.connect(path)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE t(x)")
    con.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(n)])
    con.commit()
    return con   # left open: the 'server' is still running


def test_backup_of_a_database_in_use_restores_to_the_same_rows():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        live = _db(d / "timetable.db")
        out = backup.make(d / "timetable.db", d / "b")
        assert out.exists() and out.suffix == ".gz" and (out.stat().st_mode & 0o777) == 0o600
        live.execute("INSERT INTO t VALUES (99)"); live.commit(); live.close()   # the data moves on after the backup
        backup.restore(out, d / "timetable.db")
        con = sqlite3.connect(d / "timetable.db")
        assert con.execute("SELECT count(*) FROM t").fetchone()[0] == 3
        con.close()
        assert (d / "timetable.db.before-restore").exists()


def test_a_broken_backup_is_refused():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        bad = d / "timetable-20260101-000000.db.gz"
        import gzip
        with gzip.open(bad, "wb") as g:
            g.write(b"this is not a database" * 50)
        (d / "x.db").write_bytes(b"keep me")
        try:
            backup.restore(bad, d / "x.db")
            raise AssertionError("must refuse")
        except (SystemExit, sqlite3.DatabaseError):
            pass
        assert (d / "x.db").read_bytes() == b"keep me"


def test_pruning_keeps_the_newest_and_one_per_week():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        day0 = dt.datetime(2026, 12, 1, 2, 30)
        for i in range(40):   # a backup every day for 40 days
            (d / f"timetable-{(day0 - dt.timedelta(days=i)).strftime(backup.STAMP)}.db.gz").write_bytes(b"x")
        gone = backup.prune(d, keep=14, weeks=4)
        left = sorted(p.name for p in d.glob("timetable-*.db.gz"))
        assert len(left) + len(gone) == 40 and 14 <= len(left) <= 18
        newest14 = {f"timetable-{(day0 - dt.timedelta(days=i)).strftime(backup.STAMP)}.db.gz" for i in range(14)}
        assert newest14 <= set(left)
