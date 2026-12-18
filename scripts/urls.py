"""Where the repository's files are published.

Publication URLs are themselves Jinja2 templates so a plain GitHub Pages
deployment and a Zenodo release produce the same layout from one base URL:

    normal publish   https://danlooo.github.io/fair-geo-fm/main
    Zenodo release   https://zenodo.org/records/<record-id>/files
"""

from __future__ import annotations

import re

import jinja2

import project_citation

# Root of the documentation site. Kept in sync with
# docs/.vitepress/config.mjs (base: "/fair-geo-fm/") and with
# scripts/docs/env.mjs.
SITE_BASE_URL = "https://danlooo.github.io/fair-geo-fm"
# Where ``_site.yml`` serves the default branch.
DEFAULT_BASE_URL = f"{SITE_BASE_URL}/main"
# External STAC browser. Its /external/ route takes the target URL without the
# scheme, so model pages can link the Item in the browser instead of raw JSON.
STAC_BROWSER_BASE = "https://browser.moregeo.it/external/"
# Concept (root) DOI of the fair-geo-fm record. Every release is published as a
# new version of this record, so the concept DOI always resolves to the latest
# version. The doi of CITATION.cff (scripts/project_citation.py).
CONCEPT_DOI = project_citation.concept_doi()


RUNTIME_URL_TEMPLATE = jinja2.Template(
    "{{ base_url }}/runtimes/{{ runtime }}.zip#feature_deps"
)
# Model weights that are too large for the repository but are published with
# each release, such as an exported ONNX encoder. The archive extracts to the
# alias in `weights_archive_path` inside the UDF working directory.
WEIGHTS_URL_TEMPLATE = jinja2.Template(
    "{{ base_url }}/weights/{{ archive }}.zip#{{ path }}"
)
PROCESS_GRAPH_URL_TEMPLATE = jinja2.Template(
    "{{ base_url }}/models/{{ model }}/process_graph.json"
)
README_URL_TEMPLATE = jinja2.Template(
    "{{ base_url }}/models/{{ model }}/README.md"
)


def weights_archive_url(
    base_url: str, archive: str, path: str = "weights"
) -> str:
    return WEIGHTS_URL_TEMPLATE.render(
        base_url=base_url.rstrip("/"), archive=archive, path=path
    )


def process_graph_url(base_url: str, model: str) -> str:
    return PROCESS_GRAPH_URL_TEMPLATE.render(
        base_url=base_url.rstrip("/"), model=model
    )


def runtime_url(base_url: str, runtime: str) -> str:
    return RUNTIME_URL_TEMPLATE.render(
        base_url=base_url.rstrip("/"), runtime=runtime
    )


def readme_url(base_url: str, model: str) -> str:
    return README_URL_TEMPLATE.render(
        base_url=base_url.rstrip("/"), model=model
    )


def stac_browser_url(url: str) -> str:
    """Wrap a STAC file URL in the external STAC browser's /external/ route.

    ``https://host/path`` becomes ``https://browser.../external/host/path``, so
    readers land in the browser instead of downloading raw JSON.
    """
    return (
        f"{STAC_BROWSER_BASE}"
        f"{url.removeprefix('https://').removeprefix('http://')}"
    )


ZENODO_FILES_URL = re.compile(
    r"^(?P<site>https?://[^/]+)/records/(?P<id>[^/]+)/files/?$"
)


def stac_document_url(base_url: str, path: str) -> str:
    """URL a browser-based reader can fetch for the STAC document ``path``.

    On the staging site the document is an ordinary file below ``stac/``. On a
    Zenodo record the plain file route sends no ``Access-Control-Allow-Origin``
    header, so STAC Browser cannot read it; the API's ``/content`` route can.
    """
    base_url = base_url.rstrip("/")
    if match := ZENODO_FILES_URL.match(base_url):
        return (
            f"{match['site']}/api/records/{match['id']}/files/stac/"
            f"{path}/content"
        )
    return f"{base_url}/stac/{path}"
