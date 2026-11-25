"""Accept an archive of data files (.zip, .rar, .7z, .tar, .tar.gz ...) as if the files had been dropped one by one.

.zip is handled with the standard library. The other formats go through libarchive when it is installed on the host
(pip: libarchive-c, system: libarchive); without it the user is asked to send a .zip instead.

Everything is read in memory: nothing is ever written to disk, so a hostile file name (../../x) cannot escape anywhere.
Limits stop zip bombs: a member that expands far beyond its compressed size, too many files, or too much data in total.
"""
from __future__ import annotations

import io
import posixpath
import zipfile

try:  # optional: only needed for .rar / .7z / .tar*
    import libarchive
except Exception:  # missing python package or missing system library
    libarchive = None

ALLOWED = (".csv", ".xlsx", ".xlsm", ".json", ".tsv", ".txt")
OTHER_ARCHIVES = (".rar", ".7z", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".tbz2", ".txz")
MAX_FILES = 200
MAX_TOTAL = 200 * 1024 * 1024      # bytes after expanding
MAX_RATIO = 200                    # a member bigger than 10 MB must not expand more than this many times


class ArchiveError(ValueError):
    """A message meant for the user (Thai)."""


def _flat_name(path: str, seen: set) -> str | None:
    """Folder names and ../ tricks are dropped, only the file name is used; duplicates get _2, _3 ..."""
    base = posixpath.basename(path.replace("\\", "/"))
    if not base or base.startswith(".") or "__MACOSX" in path:
        return None
    final, k = base, 1
    while final in seen:
        k += 1
        stem, _dot, ext = base.rpartition(".")
        final = f"{stem or base}_{k}.{ext}" if _dot else f"{base}_{k}"
    seen.add(final)
    return final


def _expand_libarchive(name: str, data: bytes, seen: set, notes: list) -> list[tuple[str, bytes]]:
    if libarchive is None:
        raise ArchiveError(f"เซิร์ฟเวอร์นี้ยังไม่รองรับไฟล์ {name[name.rfind('.'):]} กรุณาบีบเป็น .zip แล้วอัปโหลดใหม่ "
                           "(วินโดวส์: คลิกขวาที่โฟลเดอร์ → ส่งไปยัง → โฟลเดอร์บีบอัด (zip))")
    out, total, declared = [], 0, 0
    try:
        with libarchive.memory_reader(data) as arc:
            for e in arc:
                if not e.isreg:  # folders, links and devices are never extracted
                    continue
                base = posixpath.basename(e.pathname.replace("\\", "/"))
                if not base or base.startswith(".") or "__MACOSX" in e.pathname:
                    continue
                if not base.lower().endswith(ALLOWED):
                    notes.append((name, f"ข้าม {e.pathname} (ชนิดไฟล์ไม่รองรับ)"))
                    continue
                declared += e.size or 0
                if declared > 10 * 1024 * 1024 and declared / max(1, len(data)) > MAX_RATIO:
                    raise ArchiveError(f"ข้อมูลใน {name} บีบอัดผิดปกติ (อาจเป็นไฟล์อันตราย) จึงไม่เปิด")
                chunks = []
                for block in e.get_blocks():
                    total += len(block)
                    if total > MAX_TOTAL:  # hard cap even if the header lies
                        raise ArchiveError(f"ข้อมูลใน {name} ใหญ่เกิน {MAX_TOTAL // (1024 * 1024)} MB เมื่อแตกไฟล์")
                    chunks.append(block)
                fn = _flat_name(e.pathname, seen)
                if fn:
                    out.append((fn, b"".join(chunks)))
    except ArchiveError:
        raise
    except Exception as ex:  # corrupt, encrypted, or not an archive at all
        if name.lower().endswith((".gz", ".bz2", ".xz")) and not name.lower().endswith((".tar.gz", ".tar.bz2", ".tar.xz")):
            try:  # a single compressed file such as data.csv.gz
                with libarchive.memory_reader(data, format_name="raw") as arc:
                    for e in arc:
                        content = b"".join(e.get_blocks())
                        if len(content) > MAX_TOTAL:
                            raise ArchiveError("ไฟล์ใหญ่เกินกำหนดเมื่อแตก")
                        fn = _flat_name(name.rsplit(".", 1)[0], seen)
                        if fn:
                            return [(fn, content)]
            except ArchiveError:
                raise
            except Exception:
                pass
        raise ArchiveError(f"อ่านไฟล์ {name} ไม่ได้ (ไฟล์เสีย ตั้งรหัสผ่านไว้ หรือไม่ใช่ไฟล์บีบอัด) ลองบีบเป็น .zip แล้วอัปโหลดใหม่")
    return out


def expand(files: list[tuple[str, bytes]]) -> tuple[list[tuple[str, bytes]], list[tuple[str, str]]]:
    """-> (plain files, [(archive name, note about something that was skipped)])."""
    out: list[tuple[str, bytes]] = []
    notes: list[tuple[str, str]] = []
    for name, data in files:
        low = name.lower()
        if low.endswith(OTHER_ARCHIVES):
            out += _expand_libarchive(name, data, {n for n, _ in out}, notes)
            continue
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
