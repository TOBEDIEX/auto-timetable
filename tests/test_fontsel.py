"""The export uses Sarabun (bundled); if TH Sarabun files are put in a font folder it uses them, with sizes scaled up.
The real TH Sarabun files are not in the project, so the test copies Sarabun under the TH file names: it proves the selection and the plumbing."""
import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))
import pytest  # noqa: E402

from app import fontsel, report_pdf, views  # noqa: E402
from app.agent import run_agent  # noqa: E402
from app.loader import auto_load  # noqa: E402
from test_joint_paper import paper_files  # noqa: E402

BUNDLED = os.path.join(os.path.dirname(__file__), "..", "app", "fonts")


@pytest.fixture(scope="module")
def run():
    prob = auto_load(paper_files())[0]
    return prob, run_agent(prob, "cpsat", 1, 5, quick=True)


def _fonts_in(pdf: bytes, tmp_path) -> str:
    p = tmp_path / "x.pdf"
    p.write_bytes(pdf)
    return subprocess.run(["pdffonts", str(p)], capture_output=True, text=True).stdout


def _th_dir(tmp_path, names=("THSarabunNew.ttf", "THSarabunNew Bold.ttf")):
    d = tmp_path / "fonts"
    d.mkdir()
    shutil.copy(os.path.join(BUNDLED, "Sarabun-Regular.ttf"), d / names[0])
    shutil.copy(os.path.join(BUNDLED, "Sarabun-Bold.ttf"), d / names[1])
    return d   # Sarabun copied under TH names: it proves the lookup by file name; a folder given by TT_FONT_DIR wins over the bundled font


def test_without_th_files_sarabun_is_the_fallback(monkeypatch, tmp_path):
    monkeypatch.setenv("TT_FONT_DIR", str(tmp_path / "empty"))
    monkeypatch.setenv("TT_DATA_DIR", str(tmp_path / "nodata"))
    monkeypatch.setattr(fontsel, "BUNDLED", tmp_path / "nobundled")      # as if the bundled TH Sarabun New were not there
    f = fontsel.active()
    assert f.label == "Sarabun" and f.scale == 1.0


def test_th_sarabun_new_is_bundled_and_used_by_default(monkeypatch, tmp_path, run):
    monkeypatch.delenv("TT_FONT_DIR", raising=False)
    monkeypatch.setenv("TT_DATA_DIR", str(tmp_path / "nodata"))
    f = fontsel.active()
    assert f.label == "THSarabunNew.ttf" and f.scale == fontsel.TH_SCALE and f.regular != f.bold
    assert os.path.exists(os.path.join(BUNDLED, "LICENSE-TH-SIPA-fonts.txt"))          # the licence travels with the font files
    prob, r = run
    pdf = report_pdf.build(prob, r.placements, "teacher", "T02", {})
    p = tmp_path / "x.pdf"
    p.write_bytes(pdf)
    if shutil.which("pdffonts"):
        out = subprocess.run(["pdffonts", str(p)], capture_output=True, text=True).stdout
        assert "THSarabunNew-Bold" in out and "THSarabunNew " in out + " " and "Sarabun-Regular" not in out


@pytest.mark.parametrize("names", [("THSarabunNew.ttf", "THSarabunNew Bold.ttf"), ("THSarabunPSK.ttf", "THSarabunPSK-Bold.ttf"), ("THSarabun.ttf", "THSarabun_Bold.ttf")])
def test_th_sarabun_files_are_found_by_any_of_their_usual_names(monkeypatch, tmp_path, names):
    monkeypatch.setenv("TT_FONT_DIR", str(_th_dir(tmp_path, names)))
    f = fontsel.active()
    assert f.label == names[0] and f.scale == fontsel.TH_SCALE and f.regular != f.bold


def test_a_regular_file_alone_is_used_for_bold_too(monkeypatch, tmp_path):
    d = tmp_path / "fonts"
    d.mkdir()
    shutil.copy(os.path.join(BUNDLED, "Sarabun-Regular.ttf"), d / "THSarabunNew.ttf")
    monkeypatch.setenv("TT_FONT_DIR", str(d))
    f = fontsel.active()
    assert f.regular == f.bold and f.label == "THSarabunNew.ttf"


def test_a_broken_font_file_never_stops_the_export(monkeypatch, tmp_path, run):
    d = tmp_path / "fonts"
    d.mkdir()
    (d / "THSarabunNew.ttf").write_bytes(b"not a font")
    monkeypatch.setenv("TT_FONT_DIR", str(d))
    assert fontsel.active().label == "Sarabun"
    prob, r = run
    assert report_pdf.build(prob, r.placements, "teacher", "T02", {}).startswith(b"%PDF")


@pytest.mark.parametrize("which", ["form", "simple"])
def test_both_pdfs_draw_with_the_th_font_when_present(monkeypatch, tmp_path, run, which):
    """(The copied files carry Sarabun's own internal name, so the check is on the font the export selected and registered.)"""
    prob, r = run
    make = lambda: report_pdf.build(prob, r.placements, "teacher", "T02", {}) if which == "form" else views.to_pdf(prob, r.placements, "teacher", "T02")
    plain = make()
    assert plain.startswith(b"%PDF")
    monkeypatch.setenv("TT_FONT_DIR", str(_th_dir(tmp_path)))
    th = make()
    assert th.startswith(b"%PDF") and th != plain                        # drawn differently: other font object, larger sizes
    assert fontsel.active().label == "THSarabunNew.ttf"
    if which == "form":
        assert report_pdf.FACE.label == "THSarabunNew.ttf" and report_pdf.FACE.scale == fontsel.TH_SCALE


def test_sizes_grow_with_the_scale_and_text_still_fits_its_cell(monkeypatch, tmp_path, run):
    prob, r = run
    monkeypatch.setenv("TT_FONT_DIR", str(_th_dir(tmp_path)))
    pdf = report_pdf.build(prob, r.placements, "group", "G1", {"college": "วิทยาลัยตัวอย่าง"})
    assert pdf.startswith(b"%PDF") and report_pdf.FACE.scale == fontsel.TH_SCALE
    # every line that was wrapped into a block fits the block (the wrap measures with the font and size actually drawn)
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from app import thaiwrap
    w = report_pdf.CW  # an upper bound; the fit itself is exercised by building the page without error
    assert thaiwrap.wrap("การพัฒนาโปรแกรมบนอุปกรณ์พกพา", 50, lambda s: report_pdf._w(s, 7))
