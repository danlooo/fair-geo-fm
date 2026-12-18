"""Model documentation pages.

They are rendered from the shared ``models/model.md.j2`` template with the
same base URL as the process graphs so the copy-paste examples point at the graph
of the same publication target. For a Zenodo release the files live under the
record URL while the page itself stays on the documentation site, so
``render_readme`` takes the documentation base URL separately. The page header
also advertises the release it documents through ``release_version``,
``release_url`` and ``doi``, so every release page links its own version record
and DOI instead of a hardcoded one. A preview render has no DOI and therefore
no header.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import jinja2
from model_config import model_config, model_tags
from process_graphs import template_env
from urls import (
    CONCEPT_DOI,
    SITE_BASE_URL,
    process_graph_url,
    readme_url,
    stac_browser_url,
    stac_document_url,
)

REPO_ROOT = Path(__file__).resolve().parent.parent

_R_IDENTIFIER = re.compile(r"^[A-Za-z.][A-Za-z0-9._]*$")


def example_literals(value: object) -> dict[str, str]:
    """Render one JSON example value as a literal for every usage language.

    ``config.json`` stores a parameter's example once, as plain JSON, so the
    documentation template can show the same value in the Web editor (JSON),
    Python and R snippets. JSON object/array syntax is also valid Python; R
    needs its own ``list(...)`` form, hence the derivation.
    """
    return {
        "example_json": json.dumps(
            value, ensure_ascii=False, separators=(", ", ": ")
        ),
        "example_python": _python_literal(value),
        "example_r": _r_literal(value),
    }


def _python_literal(value: object) -> str:
    if isinstance(value, dict):
        return "{" + ", ".join(
            f"{_python_literal(key)}: {_python_literal(item)}"
            for key, item in value.items()
        ) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(_python_literal(item) for item in value) + "]"
    if isinstance(value, bool):
        return "True" if value else "False"
    if value is None:
        return "None"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    return repr(value)


def _r_literal(value: object) -> str:
    if isinstance(value, dict):
        return "list(" + ", ".join(
            f"{_r_name(key)} = {_r_literal(item)}"
            for key, item in value.items()
        ) + ")"
    if isinstance(value, list):
        return "list(" + ", ".join(_r_literal(item) for item in value) + ")"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if value is None:
        return "NULL"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    return repr(value)


def _r_name(key: str) -> str:
    return key if _R_IDENTIFIER.match(key) else f"`{key}`"


def latest_release(repo_root: Path) -> str:
    """The newest ``v*`` tag in ``repo_root``, or ``""`` when there is none.

    The tag is only used to label a rendered page that is not itself a release
    (the staging build). A shallow CI checkout may not fetch tags at all; the
    caller then falls back to the branch name.
    """
    try:
        output = subprocess.run(
            ["git", "tag", "--list", "v*", "--sort=version:refname"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return ""
    tags = [line for line in output.splitlines() if line.strip()]
    return tags[-1] if tags else ""


def page_values(
    process_dir: Path,
    base_url: str,
    docs_base_url: str,
    release: bool = False,
    release_version: str | None = None,
    doi: str | None = None,
    site: bool = False,
    site_base_url: str = SITE_BASE_URL,
) -> dict:
    """The variables of a model's page (``models/model.md.j2``).

    ``base_url`` locates the model's published files (the process graph),
    ``docs_base_url`` the version's documentation page. The page title,
    description, parameters, publication and links come from the model's
    ``config.json``, passed as ``config``; the badge tags are derived from its
    properties by ``model_tags``.
    ``release_version`` and
    ``doi`` describe the release the page advertises (its header links both):
    they default to the newest ``v*`` tag and to the concept DOI for a release
    render. A preview render (``release=False``) has no DOI, so the template's
    ``{% if doi %}`` gate omits the header; only tagged releases advertise one.
    ``release`` is exposed to templates that gate development notices on it; it
    defaults to the branch (preview) rendering. ``site`` is true for the
    documentation site (``scripts/site-data.py``), which has Vue components.
    The page also links the generated STAC catalog and collection (raw JSON)
    and the Item through the external STAC browser; all live under
    ``base_url``/stac, and the Item id is the model id.
    """
    process_dir = process_dir.resolve()
    model = process_dir.name
    advertised = release_version or latest_release(process_dir.parent.parent) or "main"
    # The STAC tree lives next to the model files in the same publication
    # target, so the page's STAC links follow the process-graph base URL.
    stac_base = f"{base_url.rstrip('/')}/stac"
    # ``warning``, ``dimensions_label``, ``multimodal``,
    # ``sar_backscatter_coefficient`` and ``sar_backscatter_elevation_model``
    # are optional in config.json, but the page
    # template reads them under StrictUndefined; default them so models without
    # one still render.
    config = {
        "warning": "",
        "dimensions_label": "",
        "multimodal": False,
        "sar_backscatter_coefficient": "",
        "sar_backscatter_elevation_model": "",
        **model_config(process_dir),
    }
    # The badges are derived from the properties, never hand-maintained, and
    # are the same list the catalogue card shows.
    config["tags"] = model_tags(config)
    return {
        "base_url": base_url.rstrip("/"),
        # The parsed config.json is the model's single source of truth; the
        # page title, description, input parameters, publication and links
        # come from it rather than being duplicated in the template. The badge
        # tags are derived from it just above.
        "config": config,
        # The usage examples show the required parameters only, filled with
        # the per-language example literals from config.json, so the page
        # stays in sync with the parameter table.
        "required_parameters": [
            {**parameter, **example_literals(parameter.get("example"))}
            for parameter in config.get("parameters", [])
            if parameter.get("required")
        ],
        "model": model,
        "release": release,
        # A README served from Zenodo has no Vue components; the site embeds
        # the process graph.
        "site": site,
        # The coverage map (CoverageMap.vue) of a frozen embedding product
        # whose config.json names a coverage source; a Vue component too.
        "coverage_map": site and bool(config.get("coverage")),
        # Models that compute embeddings from their inputs cover wherever
        # those have observations; the page says so instead of a map.
        "coverage_note": config.get("type") == "weights" and not config.get("coverage"),
        # The benchmark chart (BenchmarkScatter.vue) is a Vue component too,
        # and its results live on the site only (scripts/prepare-docs.mjs
        # replaces this).
        "benchmarks": {"has_points": False, "data": ""},
        "process_graph_url": process_graph_url(base_url, model),
        "docs_url": f"{docs_base_url.rstrip('/')}/models/{model}/",
        "release_version": advertised,
        "release_url": f"{site_base_url.rstrip('/')}/{advertised}/models/{model}/",
        "stac_catalog_url": f"{stac_base}/catalog.json",
        "stac_collection_url": (
            f"{stac_base}/collections/fair-geo-fm-models/collection.json"
        ),
        # The browser must fetch the Item from a CORS-enabled URL on Zenodo;
        # the raw catalog/collection links above stay plain downloadable files.
        "stac_item_url": stac_browser_url(
            stac_document_url(
                base_url,
                f"collections/fair-geo-fm-models/items/{model}.json",
            )
        ),
        # Only a release has a DOI; a preview build gets no release header.
        "doi": CONCEPT_DOI if doi is None and release else (doi or ""),
    }


def markdown_env() -> jinja2.Environment:
    """The environment of every Markdown template: the model READMEs and the
    documentation site's pages (``scripts/render-pages.py``).

    A line that holds only a block tag leaves nothing behind, so a hidden
    table row leaves no gap in its table (``trim_blocks``, ``lstrip_blocks``).
    An inline tag that ends a line keeps the newline with ``+%}``.
    Templates include others by their path in the repository.
    """
    return template_env(
        loader=jinja2.FileSystemLoader(REPO_ROOT),
        trim_blocks=True,
        lstrip_blocks=True,
    )


def render_readme(
    process_dir: Path,
    base_url: str,
    docs_base_url: str,
    release: bool = False,
    release_version: str | None = None,
    doi: str | None = None,
    site: bool = False,
) -> tuple[str, str]:
    """Render a model's documentation page for ``base_url`` from the shared
    ``model.md.j2`` in the parent directory, with ``page_values``.

    Returns ``(text, readme_url)``. Unknown template variables are an error.
    """
    process_dir = process_dir.resolve()
    template_path = process_dir.parent / "model.md.j2"
    if not template_path.is_file():
        raise SystemExit(
            f"{template_path} not found; model pages are rendered from model.md.j2"
        )
    text = markdown_env().from_string(template_path.read_text(encoding="utf-8")).render(
        page_values(process_dir, base_url, docs_base_url, release, release_version, doi, site)
    )
    return text, readme_url(base_url, process_dir.name)
