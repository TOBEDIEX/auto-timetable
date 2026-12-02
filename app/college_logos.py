"""Logos of colleges the system knows by name: every PNG / JPG in app/static/college_logos/ whose file name is the college's name
(`วิทยาลัยเทคนิคร้อยเอ็ด.png`). A college that uploads its own logo (header settings) uses that one instead. Adding a logo = adding a file."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional
from urllib.parse import quote

DIR = Path(__file__).resolve().parent / "static" / "college_logos"
EXT = (".png", ".jpg", ".jpeg")


def norm(name: str) -> str:
    return re.sub(r"[\s​]+", "", str(name or "")).lower()


def find(name: str) -> Optional[Path]:
    key = norm(name)
    if not key or not DIR.is_dir():
        return None
    for p in DIR.iterdir():
        if p.suffix.lower() in EXT and norm(p.stem) == key:
            return p
    return None


def url_for(name: str) -> str:
    p = find(name)
    return f"/static/college_logos/{quote(p.name)}?v={int(p.stat().st_mtime)}" if p else ""
