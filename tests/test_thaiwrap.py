"""The PDF export breaks Thai lines between words, never inside one (it used to cut "วิช|าชีพ" and "สี|อสาร")."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pytest  # noqa: E402
from reportlab.pdfbase import pdfmetrics  # noqa: E402
from reportlab.pdfbase.ttfonts import TTFont  # noqa: E402

from app import thaiwrap  # noqa: E402

if "Sarabun" not in pdfmetrics.getRegisteredFontNames():
    d = os.path.join(os.path.dirname(__file__), "..", "app", "fonts")
    pdfmetrics.registerFont(TTFont("Sarabun", os.path.join(d, "Sarabun-Regular.ttf")))
measure = lambda s: pdfmetrics.stringWidth(s, "Sarabun", 6.5)

NAMES = ["กิจกรรมองค์การวิชาชีพ", "ภาษาไทยเพื่อการสื่อสาร", "การบริหารธุรกิจเบื้องต้น", "วิทยาศาสตร์เพื่อพัฒนาทักษะชีวิต",
         "การเขียนโปรแกรมคอมพิวเตอร์", "เศรษฐกิจพอเพียง", "ระบบฐานข้อมูล"]


def _boundaries(text):
    """Offsets where a word ends: the only places a line may be cut."""
    out, n = set(), 0
    for t in thaiwrap.tokens(text):
        n += len(t)
        out.add(n)
    return out


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("width", [28, 40, 50, 62, 90, 140])
def test_lines_are_cut_between_words_only(name, width):
    lines = thaiwrap.wrap(name, width, measure)
    assert "".join(l.replace(" ", "") for l in lines) == name          # nothing lost, nothing added
    ok, pos = _boundaries(name), 0
    for l in lines[:-1]:
        pos += len(l.replace(" ", ""))
        # a cut may fall inside a word only when that single word is wider than the cell
        word = next(t for t in thaiwrap.tokens(name) if sum(len(x) for x in thaiwrap.tokens(name)[:thaiwrap.tokens(name).index(t)]) + len(t) > pos)
        assert pos in ok or measure(word) > width, (name, width, lines)


@pytest.mark.parametrize("name", NAMES)
def test_without_the_dictionary_a_line_never_starts_with_a_vowel_or_tone_mark(name, monkeypatch):
    monkeypatch.setattr(thaiwrap, "_tokenizer", lambda: None)
    for width in (20, 30, 45):
        for l in thaiwrap.wrap(name, width, measure):
            assert l[0] not in thaiwrap._NO_BREAK_BEFORE and l[-1] not in thaiwrap._NO_BREAK_AFTER, (name, width, l)


def test_the_screenshot_cases_wrap_at_a_word():
    w = 50
    assert thaiwrap.wrap("ภาษาไทยเพื่อการสื่อสาร", w, measure) == ["ภาษาไทยเพื่อ", "การสื่อสาร"]
    assert thaiwrap.wrap("กิจกรรมองค์การวิชาชีพ", w, measure) == ["กิจกรรมองค์การ", "วิชาชีพ"]
    assert thaiwrap.wrap("การบริหารธุรกิจเบื้องต้น", w, measure) == ["การบริหารธุรกิจ", "เบื้องต้น"]


def test_markup_characters_in_a_name_cannot_break_the_pdf():
    from app.views import to_pdf
    from app import sample
    from app.agent import run_agent
    from app.loader import auto_load
    prob = auto_load(sample.sample_files("small"))[0]
    next(iter(prob.courses.values())).subject = "ผสม <b>& วิชา </i> ทดสอบ"
    r = run_agent(prob, "cpsat", 1, 4, quick=True)
    assert to_pdf(prob, r.placements, "group").startswith(b"%PDF")
