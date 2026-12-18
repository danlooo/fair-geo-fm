"""The project's citation metadata, read from ``CITATION.cff`` at the repository root.

``CITATION.cff`` (Citation File Format 1.2.0) is the single source of the
project's title, abstract, authors, license, keywords and concept DOI: the
Zenodo record (``publish-release.py``), the per-model ``CITATION.cff`` files
(``citation.py``), the rendered graphs and READMEs (``process_graphs.py``) and
the site (``prepare-docs.mjs``) read it; the CI passes none of it. Its ``doi``
is the concept DOI, which every release is added to as a new version and which
therefore resolves to the latest release.

``concept_doi()`` reads the ``doi`` line without PyYAML, so scripts that only
render graphs (``build-process-graph.py``) need no YAML parser.
"""

from __future__ import annotations

import re
from functools import cache
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PATH = REPO_ROOT / "CITATION.cff"
DOI_LINE = re.compile(r"""^doi:\s*["']?([^"'\s#]+)""", re.M)
# Files that must show the concept DOI (static Markdown, which cannot read
# CITATION.cff). build-citation.py --check fails when one does not.
DOI_COPIES = ("README.md", "guide/background.md")


@cache
def concept_doi() -> str:
    """The concept DOI, the top-level ``doi`` of ``CITATION.cff``."""
    match = DOI_LINE.search(PATH.read_text(encoding="utf-8"))
    if not match:
        raise SystemExit(f"{PATH}: no top-level doi (the Zenodo concept DOI)")
    return match[1]


@cache
def load() -> dict:
    """``CITATION.cff`` as a mapping, checked for the fields the release needs."""
    import yaml

    cff = yaml.safe_load(PATH.read_text(encoding="utf-8"))
    missing = [
        key
        for key in ("title", "abstract", "authors", "doi", "license", "keywords", "repository-code")
        if not cff.get(key)
    ]
    if missing:
        raise SystemExit(f"{PATH}: missing {', '.join(missing)}")
    return cff


def authors() -> list[dict]:
    """The authors as CFF persons or entities."""
    return load()["authors"]


def stale_doi_copies() -> list[str]:
    """Problems for each file of ``DOI_COPIES`` that does not show the concept DOI."""
    doi = concept_doi()
    return [
        f"{name}: does not mention the concept DOI {doi} of CITATION.cff"
        for name in DOI_COPIES
        if doi not in (REPO_ROOT / name).read_text(encoding="utf-8")
    ]
