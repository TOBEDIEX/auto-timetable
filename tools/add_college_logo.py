"""Adds a college's logo to the system: python tools/add_college_logo.py "วิทยาลัยเทคนิคร้อยเอ็ด" logo.png
The picture is shrunk to at most 256 px and saved as app/static/college_logos/<name>.png; the system then shows it beside that college's name
(home page, college list) and prints it on the timetable forms when the college has not uploaded a logo of its own."""
import sys
from pathlib import Path

from PIL import Image

DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "college_logos"


def main(argv):
    if len(argv) != 3:
        print(__doc__)
        return 2
    name, src = argv[1].strip(), argv[2]
    im = Image.open(src).convert("RGBA")
    im.thumbnail((256, 256))
    DIR.mkdir(parents=True, exist_ok=True)
    out = DIR / f"{name}.png"
    im.save(out, optimize=True)
    print(f"{out} ({im.width}x{im.height})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
