"""Daily backup of the database (every college's data, accounts and settings live in this one file).

    python tools/backup.py                       copy data/timetable.db to backups/timetable-YYYYmmdd-HHMMSS.db.gz (safe while the server runs)
    python tools/backup.py --to /mnt/usb/tt      also copy the new file to another place (a mounted disk, a share)
    python tools/backup.py --keep 14 --weeks 8   keep the newest 14 files and the newest of each of the last 8 weeks; delete the rest
    python tools/backup.py --check FILE.db.gz    open a backup and run SQLite's own integrity check
    python tools/backup.py --restore FILE.db.gz  put a backup back (stop the service first; the database now in use is kept as .before-restore)

It uses SQLite's online-backup call, so a half-written page is never copied, and it checks every new backup before keeping it.
The passwords in the backup are hashes; the secrets in .env are NOT included (keep that file safely somewhere else).
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("TT_DATA_DIR", ROOT / "data"))
STAMP = "%Y%m%d-%H%M%S"


def _check(path: Path) -> str:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return con.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        con.close()


def make(db: Path, out_dir: Path, now: dt.datetime | None = None) -> Path:
    if not db.exists():
        raise SystemExit(f"ไม่พบฐานข้อมูล {db}")
    out_dir.mkdir(parents=True, exist_ok=True)
    now = now or dt.datetime.now()
    target = out_dir / f"timetable-{now.strftime(STAMP)}.db.gz"
    with tempfile.TemporaryDirectory(dir=out_dir) as tmp:
        plain = Path(tmp) / "copy.db"
        src = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        dst = sqlite3.connect(plain)
        try:
            src.backup(dst)   # online backup: consistent even while the server writes
        finally:
            dst.close()
            src.close()
        res = _check(plain)
        if res != "ok":
            raise SystemExit(f"สำเนาไม่ผ่านการตรวจ ({res}) ไม่เก็บไว้")
        part = target.with_suffix(".part")
        with open(plain, "rb") as f, gzip.open(part, "wb", compresslevel=6) as g:
            shutil.copyfileobj(f, g)
        os.replace(part, target)
    os.chmod(target, 0o600)
    return target


def _when(p: Path) -> dt.datetime:
    return dt.datetime.strptime(p.name[len("timetable-"):-len(".db.gz")], STAMP)


def prune(out_dir: Path, keep: int, weeks: int) -> list[Path]:
    """Keep the newest `keep` backups, and the newest one of each of the last `weeks` calendar weeks; return what was deleted."""
    files = sorted((p for p in out_dir.glob("timetable-*.db.gz") if p.name[10:25].replace("-", "").isdigit()), key=_when, reverse=True)
    keepers = set(files[:keep])
    seen: set = set()
    for p in files:
        wk = _when(p).isocalendar()[:2]
        if wk not in seen and len(seen) < weeks:
            seen.add(wk)
            keepers.add(p)
    gone = [p for p in files if p not in keepers]
    for p in gone:
        p.unlink()
    return gone


def restore(src: Path, db: Path) -> None:
    if not src.exists():
        raise SystemExit(f"ไม่พบไฟล์สำรอง {src}")
    with tempfile.TemporaryDirectory(dir=db.parent) as tmp:
        plain = Path(tmp) / "restored.db"
        with gzip.open(src, "rb") as g, open(plain, "wb") as f:
            shutil.copyfileobj(g, f)
        res = _check(plain)
        if res != "ok":
            raise SystemExit(f"ไฟล์สำรองเสียหาย ({res}) ไม่ใส่กลับ")
        if db.exists():
            shutil.copy2(db, db.with_name(db.name + ".before-restore"))
        for ext in ("-wal", "-shm"):   # leftovers of the old database must not be replayed onto the restored one
            db.with_name(db.name + ext).unlink(missing_ok=True)
        os.replace(plain, db)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=str(DATA / "timetable.db"))
    ap.add_argument("--out", default=str(ROOT / "backups"))
    ap.add_argument("--to", help="คัดลอกไฟล์ใหม่ไปอีกที่ (ดิสก์ที่เมานต์ไว้ / แชร์)")
    ap.add_argument("--keep", type=int, default=14)
    ap.add_argument("--weeks", type=int, default=8)
    ap.add_argument("--check", metavar="FILE")
    ap.add_argument("--restore", metavar="FILE")
    a = ap.parse_args(argv)
    if a.check:
        with tempfile.TemporaryDirectory() as tmp:
            plain = Path(tmp) / "x.db"
            with gzip.open(a.check, "rb") as g, open(plain, "wb") as f:
                shutil.copyfileobj(g, f)
            res = _check(plain)
        print("ok" if res == "ok" else f"เสีย: {res}")
        return 0 if res == "ok" else 1
    if a.restore:
        restore(Path(a.restore), Path(a.db))
        print(f"ใส่กลับแล้ว: {a.db} (ฐานข้อมูลเดิมเก็บไว้เป็น .before-restore) เปิดบริการอีกครั้งได้")
        return 0
    out = Path(a.out)
    new = make(Path(a.db), out)
    print(f"สำรองแล้ว: {new} ({new.stat().st_size / 1024:.0f} KB)")
    if a.to:
        dest = Path(a.to)
        dest.mkdir(parents=True, exist_ok=True)
        shutil.copy2(new, dest / new.name)
        print(f"คัดลอกไปที่ {dest / new.name}")
    gone = prune(out, a.keep, a.weeks)
    if gone:
        print(f"ลบสำรองเก่า {len(gone)} ไฟล์")
    return 0


if __name__ == "__main__":
    sys.exit(main())
