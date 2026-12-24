#!/usr/bin/env python3
"""Write docs/loop.svg from the drawing in tour/index.html; `--check` exits 1 when it is out of date.

The tour owns the drawing. The README shows the same one as an image, which cannot take its colours
from the page: this copies both palettes and the `loop-svg` rules into the file. The flame is left
out, GitHub blocks data images inside an SVG.
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOUR = ROOT / "tour" / "index.html"
OUT = ROOT / "docs" / "loop.svg"


def render(html: str) -> str:
    light, dark = re.findall(r":root \{\n(.*?)\n *\}", html, re.S)[:2]
    rules = re.search(r"/\* loop-svg:begin.*?\*/\n(.*?)\n/\* loop-svg:end", html, re.S)
    svg = re.search(r'<svg id="loop-svg".*?</svg>', html, re.S)
    if not rules or not svg:
        raise SystemExit("tour/index.html: the loop-svg markers or the drawing are missing")
    body = re.sub(r"\s*<image [^>]*/>", "", svg.group(0)).replace('x="80"', 'x="40"')
    body = body.replace(" data-fl", "")  # the walk's hook, no valid XML without a value
    head, rest = body.split(">", 1)
    head = head.replace("<svg ", '<svg xmlns="http://www.w3.org/2000/svg" ')
    style = (
        f"\n  <style>\n#loop-svg {{\n{light}\n}}\n@media (prefers-color-scheme: dark) {{\n"
        f"  #loop-svg {{\n{dark}\n  }}\n}}\n{rules.group(1)}\n  </style>"
    )
    ground = '\n  <rect width="100%" height="100%" rx="16" style="fill: var(--bg)"/>'
    return head + ">" + style + ground + rest + "\n"


def main() -> int:
    text = render(TOUR.read_text(encoding="utf-8"))
    if "--check" in sys.argv[1:]:
        if OUT.exists() and OUT.read_text(encoding="utf-8") == text:
            return 0
        print("docs/loop.svg is out of date: run python3 scripts/export_loop_svg.py")
        return 1
    OUT.write_text(text, encoding="utf-8")
    print(OUT.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
