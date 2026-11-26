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
    # Whatever the host already provides (Codespaces / Render secrets, exported variables) is kept: only the missing ones are made up.
    make = {"TT_SECRET": lambda: secrets.token_urlsafe(32), "TT_ADMIN_PASSWORD": lambda: secrets.token_urlsafe(9),
            "TT_TEACHER_PASSWORD": lambda: secrets.token_urlsafe(9), "TT_STUDENT_PASSWORD": lambda: secrets.token_urlsafe(9)}
    vals = {k: f() for k, f in make.items() if not os.environ.get(k, "").strip()}
    if not vals:
        print("ใช้ TT_SECRET และรหัสผ่านที่ตั้งไว้ใน environment/secrets (ไม่สร้างไฟล์ .env)")
        return 0
    vals["PORT"] = "8000"
    p.write_text("".join(f"{k}={v}\n" for k, v in vals.items()), encoding="utf-8")
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    print("สร้างไฟล์ .env แล้ว (รหัสผ่านอยู่ในไฟล์นี้ ห้ามอัปขึ้น git):")
    for k in ("TT_ADMIN_PASSWORD", "TT_TEACHER_PASSWORD", "TT_STUDENT_PASSWORD"):
        if k in vals:
            print(f"  {k.replace('TT_', '').replace('_PASSWORD', '').lower():8} {vals[k]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
