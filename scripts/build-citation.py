#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["cffconvert==2.0.0", "jinja2", "pyyaml"]
# ///
"""Render and validate one ``CITATION.cff`` per model.

Writes ``models/<model>/CITATION.cff`` (git-ignored) from ``config.json`` and
``stac.json``; see ``scripts/citation.py`` for the mapping and why the files
exist (the NFDI4Earth Knowledge Hub harvests them):

    uv run scripts/build-citation.py                 # staging render
    uv run scripts/build-citation.py --check         # validate only
    uv run scripts/build-citation.py --version v0.7 --doi <version-doi> \\
        --base-url https://zenodo.org/records/<id>/files \\
        --assets-dir cff                             # release assets <model>.cff

``--assets-dir`` writes flat ``<model>.cff`` copies for the GitHub release, so
``https://github.com/danlooo/fair-geo-fm/releases/latest/download/<model>.cff``
always serves the latest release. The authors are those of the root
``CITATION.cff``, which is validated too, as are the static copies of its
concept DOI (``project_citation.DOI_COPIES``).
"""

from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path

import project_citation
from citation import CITATION_FILE, model_dirs, render, validate
from process_graphs import DEFAULT_BASE_URL

REPO_ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--models-dir",
        type=Path,
        default=REPO_ROOT / "models",
        help="directory containing one subdirectory per model (default: models/)",
    )
    parser.add_argument(
        "--base-url",
        default=DEFAULT_BASE_URL,
        help=(
            "base URL of the published process graphs, used for "
            f"repository-artifact (default: {DEFAULT_BASE_URL}; a release "
            "passes its Zenodo record files URL)"
        ),
    )
    parser.add_argument(
        "--version",
        default="main",
        help="release tag; 'main' (default) renders the staging files",
    )
    parser.add_argument("--doi", default=None, help="version DOI of the release")
    parser.add_argument(
        "--date-released",
        default=None,
        help="release date, YYYY-MM-DD (default: today for a release)",
    )
    parser.add_argument(
        "--assets-dir",
        type=Path,
        default=None,
        help="also write flat <model>.cff copies here for the GitHub release",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="render and validate without writing",
    )
    args = parser.parse_args()

    date_released = args.date_released or (
        date.today().isoformat() if args.version != "main" else None
    )

    problems = validate(
        project_citation.PATH.read_text(encoding="utf-8"), CITATION_FILE
    ) + project_citation.stale_doi_copies()
    rendered: list[tuple[Path, str]] = []
    for process_dir in model_dirs(args.models_dir):
        text = render(
            process_dir,
            base_url=args.base_url,
            version=args.version,
            doi=args.doi,
            date_released=date_released,
        )
        problems += validate(text, f"{process_dir.name}/{CITATION_FILE}")
        rendered.append((process_dir, text))
    if problems:
        raise SystemExit("\n".join(problems))

    if args.check:
        print(f"CITATION.cff valid: {len(rendered)} model(s)")
        return

    if args.assets_dir:
        args.assets_dir.mkdir(parents=True, exist_ok=True)
    for process_dir, text in rendered:
        target = process_dir / CITATION_FILE
        target.write_text(text, encoding="utf-8")
        print(f"wrote {target}")
        if args.assets_dir:
            asset = args.assets_dir / f"{process_dir.name}.cff"
            asset.write_text(text, encoding="utf-8")
            print(f"wrote {asset}")


if __name__ == "__main__":
    main()
