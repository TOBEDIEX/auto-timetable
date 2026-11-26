"""Line breaks for Thai in the PDF export. Thai has no spaces between words, and reportlab only breaks at spaces, so a long subject
name was cut in the middle of a word ("วิช|าชีพ"). Here a line is only ever broken between words (a dictionary tokenizer, pythainlp),
or, when that library is missing, between syllable clusters (never before a vowel or tone mark, never after a leading vowel)."""
from __future__ import annotations

import re
from functools import lru_cache
from xml.sax.saxutils import escape

_THAI = re.compile(r"[฀-๿]")
# a character that must stay with the one before it (vowel signs, tone marks) or with the one after it (leading vowels)
_NO_BREAK_BEFORE = set("ะัาำิีึืฺุู็่้๊๋์ํ๎ๆฯ")
_NO_BREAK_AFTER = set("เแโใไ")


@lru_cache(maxsize=1)
def _tokenizer():
    try:
        from pythainlp.tokenize import word_tokenize
        word_tokenize("ทดสอบ", engine="newmm")   # loads the dictionary once
        return lambda s: word_tokenize(s, engine="newmm", keep_whitespace=True)
    except Exception:
        return None


def clusters(text: str) -> list[str]:
    """Pieces that may be separated: no piece starts with a vowel/tone mark and none ends with a leading vowel."""
    out: list[str] = []
    for ch in text:
        if out and (ch in _NO_BREAK_BEFORE or out[-1][-1] in _NO_BREAK_AFTER or not _THAI.match(ch) and not _THAI.match(out[-1][-1]) and not ch.isspace() and not out[-1][-1].isspace()):
            out[-1] += ch
        else:
            out.append(ch)
    return out


def tokens(text: str) -> list[str]:
    """Breakable pieces of one line: words (Thai by dictionary), Latin words and numbers whole, spaces kept as their own piece."""
    tk = _tokenizer()
    out: list[str] = []
    for chunk in re.split(r"(\s+)", text):
        if not chunk:
            continue
        if chunk.isspace() or not _THAI.search(chunk):
            out.append(chunk)
        else:
            out.extend(tk(chunk) if tk else clusters(chunk))
    return out


def wrap(text: str, width: float, measure) -> list[str]:
    """Lines no wider than `width` (measure(str) -> points). Breaks only between tokens; a single token wider than a line is cut between clusters."""
    lines: list[str] = []
    cur = ""
    for tok in tokens(text):
        if tok.isspace():
            if cur:
                cur += " "
            continue
        if measure(cur + tok) <= width or not cur:
            cur += tok
            if measure(cur) > width:   # one token alone is too wide: cut it between clusters
                parts, piece = [], ""
                for c in clusters(cur):
                    if piece and measure(piece + c) > width:
                        parts.append(piece)
                        piece = ""
                    piece += c
                lines.extend(parts)
                cur = piece
        else:
            lines.append(cur.rstrip())
            cur = tok
    if cur.strip():
        lines.append(cur.rstrip())
    return lines or [""]


def paragraph_text(text: str, width: float, font: str, size: float) -> str:
    """Markup for a reportlab Paragraph: every source line wrapped between words, joined with <br/>; markup characters escaped."""
    from reportlab.pdfbase.pdfmetrics import stringWidth
    measure = lambda s: stringWidth(s, font, size)
    return "<br/>".join(escape(l) for src in text.split("\n") for l in wrap(src, width, measure))
