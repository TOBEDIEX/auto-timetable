"""Which font the PDF export uses.

The college's own forms use TH SarabunNew / TH SarabunPSK. TH Sarabun New (SIPA, Version 1.35) is bundled in app/fonts/ with its licence
(free to use and to copy unmodified; it must not be sold by itself) and is used by default. Sarabun (OFL) is the fallback. A TH Sarabun file
in <data dir>/fonts/ or in the folder named by TT_FONT_DIR is preferred over the bundled one (for example the PSK files):

  THSarabunNew.ttf and THSarabunNew Bold.ttf (or THSarabunPSK ...).

On Windows they are in C:\\Windows\\Fonts when the college's fonts are installed. TH Sarabun draws smaller than Sarabun at the same point
size, so every size is scaled up (SCALE) when it is used.
"""
from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from pathlib import Path

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

BUNDLED = Path(__file__).with_name("fonts")   # TH SarabunNew (SIPA, free licence, see LICENSE-TH-SIPA-fonts.txt) and Sarabun (the fallback) live here
FALLBACK = Path(__file__).with_name("fonts")
TH_SCALE = 1.5      # TH SarabunNew is small for its point size (the college prints it at 14-16 pt): 8 pt of the layout becomes 12 pt


@dataclass(frozen=True)
class Face:
    regular: str
    bold: str
    scale: float
    label: str   # shown to the user: which font the file really uses


def _dirs() -> list[Path]:
    out = []
    if os.environ.get("TT_FONT_DIR"):
        out.append(Path(os.environ["TT_FONT_DIR"]))
    out.append(Path(os.environ.get("TT_DATA_DIR", BUNDLED.parent.parent / "data")) / "fonts")
    out.append(BUNDLED)
    return out


def _key(name: str) -> str:
    return re.sub(r"[\s_\-]+", "", name.lower())


def find_th() -> tuple[Path, Path] | None:
    """A TH Sarabun regular (and bold) file from the usual folders, or None."""
    for d in _dirs():
        try:
            files = [f for f in d.iterdir() if f.suffix.lower() == ".ttf" and "thsarabun" in _key(f.name)]
        except OSError:
            continue
        regular = next((f for f in sorted(files) if "bold" not in _key(f.name) and "italic" not in _key(f.name) and not _key(f.stem).endswith(("bi", "b", "i"))), None)
        if regular is None:
            continue
        bold = next((f for f in sorted(files) if "bold" in _key(f.name) and "italic" not in _key(f.name)), regular)
        return regular, bold
    return None


def _register(prefix: str, path: Path) -> str:
    name = f"{prefix}-{hashlib.md5((str(path) + str(path.stat().st_mtime_ns)).encode()).hexdigest()[:8]}"
    if name not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(name, str(path)))
    return name


def active() -> Face:
    """The font to draw with now: TH Sarabun when its files are present and readable, otherwise the bundled Sarabun."""
    th = find_th()
    if th:
        try:
            return Face(_register("THSarabun", th[0]), _register("THSarabun", th[1]), TH_SCALE, th[0].name)
        except Exception:
            pass   # a broken file must never stop the export
    return Face(_register("Sarabun", FALLBACK / "Sarabun-Regular.ttf"), _register("Sarabun", FALLBACK / "Sarabun-Bold.ttf"), 1.0, "Sarabun")
