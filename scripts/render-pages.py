#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["jinja2"]
# ///
"""Render the documentation site's Markdown templates (``*.md.j2``).

``scripts/prepare-docs.mjs`` collects every page's values and runs this script
once; the pages are rendered with Jinja2 in the same environment as the model
READMEs (``markdown_env``). It reads from stdin

    {"pages": [{"template": "<path in the repository>",
                "target": "<file to write>",
                "values": {...}}]}

and writes each target. An unknown variable fails the build rather than
publish a page without it.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import jinja2
from model_page import markdown_env


def main() -> int:
    environment = markdown_env()
    for page in json.load(sys.stdin)["pages"]:
        try:
            text = environment.get_template(page["template"]).render(page["values"])
        except jinja2.TemplateError as error:
            print(f"render-pages: {page['template']}: {error}", file=sys.stderr)
            return 1
        Path(page["target"]).write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
