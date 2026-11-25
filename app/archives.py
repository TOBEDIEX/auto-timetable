"""Accept a .zip of data files as if the files had been dropped one by one.

Everything is read in memory: nothing is ever written to disk, so a hostile file name (../../x) cannot escape anywhere.
Limits stop zip bombs: a member that expands far beyond its compressed size, too many files, or too much data in total.
"""
from __future__ import annotations

import io
import posixpath
import zipfile

ALLOWED = (".csv", ".xlsx", ".xlsm", ".json", ".tsv", ".txt")
UNSUPPORTED_ARCHIVES = (".rar", ".7z", ".tar", ".gz", ".tgz", ".bz2", ".xz")
MAX_FILES = 200
MAX_TOTAL = 200 * 1024 * 1024      # bytes after expanding
MAX_RATIO = 200                    # a member bigger than 10 MB must not expand more than this many times


class ArchiveError(ValueError):
    """A message meant for the user (Thai)."""


def expand(files: list[tuple[str, bytes]]) -> tuple[list[tuple[str, bytes]], list[tuple[str, str]]]:
    """-> (plain files, [(archive name, note about something that was skipped)])."""
    out: list[tuple[str, bytes]] = []
    notes: list[tuple[str, str]] = []
    for name, data in files:
        low = name.lower()
        if low.endswith(UNSUPPORTED_ARCHIVES):
            ext = low[low.rfind("."):]
            raise ArchiveError(f"ไม่รองรับไฟล์ {ext} ({name}) กรุณาบีบเป็น .zip แล้วอัปโหลดใหม่ "
                               "(วินโดวส์: คลิกขวาที่โฟลเดอร์ → ส่งไปยัง → โฟลเดอร์บีบอัด (zip))")
        if not low.endswith(".zip"):
            out.append((name, data))
            continue
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile:
            raise ArchiveError(f"ไฟล์ {name} ไม่ใช่ zip ที่สมบูรณ์ อ่านไม่ได้ ลองบีบใหม่อีกครั้ง")
        total = 0
        seen = {n for n, _ in out}
        for info in z.infolist():
            if info.is_dir():
                continue
            path = info.filename.replace("\\", "/")
            base = posixpath.basename(path)  # only the file name is used: folders and ../ tricks are dropped
            if not base or base.startswith(".") or "__MACOSX" in path:
                continue
            if not base.lower().endswith(ALLOWED):
                notes.append((name, f"ข้าม {path} (ชนิดไฟล์ไม่รองรับ)"))
                continue
            if info.flag_bits & 0x1:
                raise ArchiveError(f"ไฟล์ {name} ตั้งรหัสผ่านไว้ อ่านไม่ได้ ให้บีบใหม่โดยไม่ตั้งรหัส")
            if info.file_size > 10 * 1024 * 1024 and info.compress_size and info.file_size / info.compress_size > MAX_RATIO:
                raise ArchiveError(f"ไฟล์ {path} ใน {name} บีบอัดผิดปกติ (อาจเป็นไฟล์อันตราย) จึงไม่เปิด")
            total += info.file_size
            if total > MAX_TOTAL:
                raise ArchiveError(f"ข้อมูลใน {name} ใหญ่เกิน {MAX_TOTAL // (1024 * 1024)} MB เมื่อแตกไฟล์")
            try:
                with z.open(info) as f:
                    content = f.read(MAX_TOTAL + 1)  # hard cap even if the header lies about the size
            except Exception as e:
                raise ArchiveError(f"แตกไฟล์ {path} ใน {name} ไม่ได้ ({type(e).__name__})")
            if len(content) > MAX_TOTAL:
                raise ArchiveError(f"ไฟล์ {path} ใน {name} ใหญ่เกินกำหนด")
            final, k = base, 1
            while final in seen:  # two folders with the same file name
                k += 1
                stem, dot, ext = base.rpartition(".")
                final = f"{stem}_{k}.{ext}"
            seen.add(final)
            out.append((final, content))
        if len(out) > MAX_FILES:
            raise ArchiveError(f"มีไฟล์มากเกิน {MAX_FILES} ไฟล์")
    if not out:
        raise ArchiveError("ไม่พบไฟล์ข้อมูล (CSV, XLSX, JSON) ในไฟล์ที่อัปโหลด")
    return out, notes
