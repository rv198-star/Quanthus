"""Build a standalone offline copy of the read-only ops view page.

Inlines the CSS, the presentation logic, the rendering layer and one
projection document into a single HTML file that can be reviewed without
any server. The embedded projection is labelled through its own
projection_mode field; the page banner renders that distinction.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def build_standalone(web_dir: Path, projection_path: Path, output_path: Path) -> None:
    index = (web_dir / "index.html").read_text(encoding="utf-8")
    css = (web_dir / "opsview.css").read_text(encoding="utf-8")
    logic = (web_dir / "opsview-logic.js").read_text(encoding="utf-8")
    render = (web_dir / "opsview.js").read_text(encoding="utf-8")
    projection = projection_path.read_text(encoding="utf-8").strip()
    json.loads(projection)  # fail fast on invalid input

    fixture_js = (
        "window.OPSVIEW_FIXTURE = JSON.parse("
        + json.dumps(projection.replace("<", "\\u003c"))
        + ");"
    )

    html = index.replace(
        '<link rel="stylesheet" href="/static/opsview.css">',
        "<style>\n" + css + "\n</style>",
    )
    close_tag = "</scr" + "ipt>"
    html = html.replace(
        '<script src="/static/opsview-logic.js">' + close_tag,
        "<script>\n" + logic + "\n" + close_tag,
    )
    html = html.replace(
        '<script src="/static/opsview.js">' + close_tag,
        "<script>\n" + fixture_js + "\n" + close_tag + "\n<script>\n" + render + "\n" + close_tag,
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(html, encoding="utf-8")
    print("standalone page written:", output_path, len(html), "bytes")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--web-dir", required=True)
    parser.add_argument("--projection", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    build_standalone(Path(args.web_dir), Path(args.projection), Path(args.output))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
