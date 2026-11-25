"""First run: write a .env with random secret and passwords (works the same on Linux, macOS and Windows).

    python -m app.makeenv
Does nothing when .env already exists. The passwords are printed once and kept only in .env (not in git).
"""
from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path


def main(path: str = ".env") -> int:
    p = Path(path)
    if p.exists():
        return 0
    vals = {"TT_SECRET": secrets.token_urlsafe(32), "TT_ADMIN_PASSWORD": secrets.token_urlsafe(9),
            "TT_TEACHER_PASSWORD": secrets.token_urlsafe(9), "TT_STUDENT_PASSWORD": secrets.token_urlsafe(9), "PORT": "8000"}
    p.write_text("".join(f"{k}={v}\n" for k, v in vals.items()), encoding="utf-8")
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    print("สร้างไฟล์ .env แล้ว (รหัสผ่านอยู่ในไฟล์นี้ ห้ามอัปขึ้น git):")
    for k in ("TT_ADMIN_PASSWORD", "TT_TEACHER_PASSWORD", "TT_STUDENT_PASSWORD"):
        print(f"  {k.replace('TT_', '').replace('_PASSWORD', '').lower():8} {vals[k]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
