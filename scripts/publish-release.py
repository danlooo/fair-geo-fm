#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "cffconvert==2.0.0", "geopandas", "jinja2", "pyogrio", "pyyaml",
#     "requests", "shapely",
# ]
# ///
"""Upload a model release (process graphs and runtimes) to Zenodo.

Zenodo records can hold many files, which is what the published layout needs:

    https://zenodo.org/records/<record-id>/files/models/tessera_v2/process_graph.json
    https://zenodo.org/records/<record-id>/files/models/tessera_v2/udf.py
    https://zenodo.org/records/<record-id>/files/models/tessera_v2/README.md
    https://zenodo.org/records/<record-id>/files/models/tessera_v2/CITATION.cff
    https://zenodo.org/records/<record-id>/files/benchmarks/<id>/process_graph.json
    https://zenodo.org/records/<record-id>/files/runtimes/py311-onnx.zip
    https://zenodo.org/records/<record-id>/files/weights/terramind_v1_tiny.zip
    https://zenodo.org/records/<record-id>/files/stac/catalog.json
    https://zenodo.org/records/<record-id>/files/danlooo/fair-geo-fm-v0.2.zip

The last file is the complete source tree exported with ``git archive`` from
the ref being released. It is uploaded under the same path Zenodo's GitHub
integration would use, so the record is self-contained and citable.

That rules out Zenodo's automatic GitHub integration, which only archives a
repository snapshot under its own paths. This script opens a new version of the
project's existing concept record (``--concept-doi``, default
``10.5281/zenodo.24275707``) through Zenodo's InvenioRDM API, reserves the
version DOI before uploading, renders every process graph and model README
with the record's file URL as the base URL, uploads all files, and publishes
the version last so a partially uploaded record never goes live. The concept
DOI therefore always resolves to the latest release. If Zenodo reports the
concept record as deleted (HTTP 410 with a tombstone), there is no version to
add to, so the script creates a new root record; the summary and the
``concept_doi`` step output carry the new concept DOI to configure.

The old deposition bucket API (``PUT /api/files/<bucket>/<key>``) is no longer
served by Zenodo; files are uploaded to the draft record instead, as documented
at <https://inveniordm.docs.cern.ch/reference/rest_api_drafts_records/>.

The token needs the ``deposit:write`` and ``deposit:actions`` scopes and is
read from ``ZENODO_ACCESS_TOKEN`` by default.

Usage:
    uv run scripts/publish-release.py --version v0.2 \\
        --creators-json '[{"name":"Loos, Daniel","orcid":"0000-0002-4024-4443"}]'

The title defaults to ``fair-geo-fm`` (the version is metadata, not part of
the title) and the description to an HTML blurb linking the project, openEO,
and the documentation site for that version.

Runtime archives (``runtimes/*/dependencies.zip``) must already be built, e.g.
with ``scripts/create-python-dependency-archive.py``.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
from datetime import date
from pathlib import Path
from typing import Callable

import requests

import benchmark_classifier
import citation
from process_graphs import (
    CONCEPT_DOI,
    SITE_BASE_URL,
    render,
    render_readme,
    validate_model_config,
    validate_parameter_usage,
    validate_sar_backscatter,
    validate_runtime_reference,
    validate_weights_reference,
    weights_archive_name,
    weights_archive_path,
    weights_archive_url,
)
from stac_catalog import build_catalog, write_catalog

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CREATORS = citation.DEFAULT_CREATORS
# Concept (root) DOI of the fair-geo-fm record. Every release is published as a
# new version of this record, so this DOI always resolves to the latest version.
# Defined in scripts/process_graphs.py, which also renders the model READMEs.
DEFAULT_CONCEPT_DOI = CONCEPT_DOI
# Zenodo serves ``application/json`` in its retired deposition shape by
# default; this media type selects the native InvenioRDM representation.
INVENIO_ACCEPT = "application/vnd.inveniordm.v1+json"


# Zenodo's reverse proxy occasionally returns a 5xx on an otherwise valid
# request; a 504 on a 20 kB upload aborted the v0.3 release. Retry those and
# connection failures with exponential backoff before giving up. Only
# idempotent methods are retried: a POST that the backend already processed
# (e.g. draft file initialization) would be rejected on a second attempt.
# Drafts can be resumed with ``--deposition-id`` instead.
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
RETRY_METHODS = frozenset({"GET", "HEAD", "PUT", "DELETE"})
RETRY_ATTEMPTS = 5
RETRY_BACKOFF_SECONDS = 3


class ApiError(Exception):
    """A non-2xx response from the Zenodo API."""

    def __init__(self, method: str, url: str, status: int, body: str):
        super().__init__(f"{method} {url} failed: {status}\n{body}")
        self.method = method
        self.url = url
        self.status = status
        self.body = body


def _rewind(data: object | None) -> None:
    """Rewind a streamed request body so a retry sends the same bytes."""
    if hasattr(data, "seek"):
        try:
            data.seek(0)
        except (OSError, ValueError):
            pass


def api_request(
    session: requests.Session,
    method: str,
    url: str,
    *,
    json_body: dict | list | None = None,
    data: object | None = None,
    content_type: str | None = None,
    accept: str = "application/json",
    timeout: int = 300,
) -> dict:
    """Call the Zenodo API and return the decoded JSON response.

    Transient failures (connection errors and 429/5xx responses) are retried;
    a file-like ``data`` body is rewound before each attempt.
    """
    headers = {"Accept": accept}
    if content_type:
        headers["Content-Type"] = content_type
    retryable = method.upper() in RETRY_METHODS

    delay = RETRY_BACKOFF_SECONDS
    last_error: Exception | None = None
    for attempt in range(1, RETRY_ATTEMPTS + 1):
        _rewind(data)
        try:
            response = session.request(
                method, url, json=json_body, data=data, headers=headers,
                timeout=timeout,
            )
        except (requests.ConnectionError, requests.Timeout) as error:
            last_error = error
            if not retryable or attempt == RETRY_ATTEMPTS:
                raise ApiError(
                    method, url, 0, f"{type(error).__name__}: {error}"
                ) from error
        else:
            if response.ok:
                if not response.content:
                    return {}
                try:
                    return response.json()
                except ValueError:
                    return {}
            last_error = ApiError(
                method, url, response.status_code, response.text
            )
            if (
                not retryable
                or response.status_code not in RETRY_STATUSES
                or attempt == RETRY_ATTEMPTS
            ):
                raise last_error
        print(
            f"{method} {url} failed ({last_error}); retrying in {delay}s "
            f"(attempt {attempt + 1}/{RETRY_ATTEMPTS})",
            file=sys.stderr,
        )
        time.sleep(delay)
        delay = min(delay * 2, 60)
    raise last_error  # unreachable: the loop raises on the final attempt


def draft_doi(draft: dict) -> str | None:
    """The DOI reserved for a draft, if any.

    Handles both the native InvenioRDM representation and Zenodo's legacy
    ``application/json`` shape, which exposes the DOI at the top level.
    """
    doi = (draft.get("pids") or {}).get("doi") or {}
    identifier = doi.get("identifier") if isinstance(doi, dict) else None
    return identifier or draft.get("doi") or (draft.get("metadata") or {}).get("doi")


def normalize_doi(doi: str) -> str:
    """Strip a resolver prefix and trailing slash from a DOI."""
    cleaned = doi.strip().rstrip("/")
    for prefix in ("https://doi.org/", "http://doi.org/", "doi:"):
        if cleaned.lower().startswith(prefix):
            cleaned = cleaned[len(prefix):]
            break
    return cleaned


def concept_record_id(doi: str) -> str:
    """The Zenodo record id in a concept DOI.

    ``10.5281/zenodo.24275707`` -> ``24275707``. Requesting that id from the
    InvenioRDM API redirects to the latest published version of the concept.
    """
    recid = doi.rstrip("/").rsplit("/", 1)[-1].rsplit(".", 1)[-1]
    if not recid.isdigit():
        raise SystemExit(
            f"--concept-doi must be a Zenodo concept DOI such as "
            f"{DEFAULT_CONCEPT_DOI}, got {doi!r}"
        )
    return recid


def release_title() -> str:
    """Zenodo record title; the version is a separate metadata field."""
    return "fair-geo-fm"


def release_description(version: str) -> str:
    """Zenodo record description as HTML, linking the project and its docs."""
    site = f"https://danlooo.github.io/fair-geo-fm/{version}"
    return (
        '<p><a href="https://github.com/danlooo/fair-geo-fm">'
        "FAIR geospatial foundation models</a>, ready to use in "
        '<a href="https://openeo.org">openEO</a>. '
        "This dataset contains openEO process graphs, runtimes and code used at "
        f'<a href="{site}">{site}</a>.</p>'
    )


def creators_metadata(creators: list[dict]) -> list[dict]:
    """Translate ``[{name: "Loos, Daniel", orcid: "..."}]`` to the InvenioRDM shape.

    ``orcid`` is optional and becomes a creator identifier, so Zenodo links the
    record to the ORCID profile.
    """
    translated = []
    for creator in creators:
        if "person_or_org" in creator:
            translated.append(creator)
            continue
        person = {"type": "personal", "name": creator["name"]}
        if ", " in creator["name"]:
            family_name, given_name = creator["name"].split(", ", 1)
            person["family_name"] = family_name
            person["given_name"] = given_name
        if creator.get("orcid"):
            person["identifiers"] = [
                {"identifier": creator["orcid"], "scheme": "orcid"}
            ]
        translated.append({"person_or_org": person})
    return translated


def metadata_input(meta: dict) -> dict:
    """Convert a native draft's metadata into an updateable request body."""
    payload = {
        "title": meta.get("title"),
        "publication_date": meta.get("publication_date"),
        "resource_type": {"id": (meta.get("resource_type") or {}).get("id")},
        "creators": meta.get("creators") or [],
        "publisher": meta.get("publisher") or "Zenodo",
    }
    for key in ("version", "description"):
        if meta.get(key) is not None:
            payload[key] = meta[key]
    subjects = [
        {"subject": subject["subject"]}
        for subject in meta.get("subjects") or []
        if isinstance(subject, dict) and subject.get("subject")
    ]
    if subjects:
        payload["subjects"] = subjects
    rights = [
        {"id": right["id"]}
        for right in meta.get("rights") or []
        if isinstance(right, dict) and right.get("id")
    ]
    if rights:
        payload["rights"] = rights
    return payload


def source_archive_key(version: str) -> str:
    """Zenodo file key for the source archive, e.g. ``danlooo/fair-geo-fm-v0.2.zip``."""
    slug = os.environ.get("GITHUB_REPOSITORY", "danlooo/fair-geo-fm")
    # Tags may contain slashes; keep the archive a single directory below the
    # record root, like GitHub's own source archives.
    safe_version = version.replace("/", "-")
    return f"{slug}-{safe_version}.zip"


def stage_source_archive(version: str, staging: Path) -> tuple[str, Path]:
    """Export the tracked sources at HEAD as a zip for the Zenodo record.

    ``git archive`` only includes committed files, so the archive matches the
    release ref the workflow checked out and excludes build output such as
    ``node_modules`` or ``runtimes/*/dependencies.zip``.
    """
    key = source_archive_key(version)
    prefix = f"{Path(key).stem}/"
    result = subprocess.run(
        ["git", "archive", "--format=zip", f"--prefix={prefix}", "HEAD"],
        cwd=REPO_ROOT, capture_output=True,
    )
    if result.returncode != 0:
        raise SystemExit(
            "git archive failed; the source archive must be exported from a "
            f"git checkout:\n{result.stderr.decode('utf-8', 'replace')}"
        )
    target = staging / key
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(result.stdout)
    print(f"exported source archive {key} -> {target.relative_to(staging)}")
    return key, target


def stage_files(
    base_url: str,
    staging: Path,
    version: str,
    doi: str,
    *,
    creators: list[dict] | None = None,
    stac_link_href: Callable[[str], str] | None = None,
) -> list[tuple[str, Path]]:
    """Render graphs and collect code/runtime/source/STAC files as (key, path).

    The graph is rendered for the record's file base and records the release
    tag and record page it belongs to (``version`` / ``zenodo_url``), so a
    stored job can be traced back to its citable record. The STAC catalog is
    built last, so its Items can point at every staged asset.
    ``stac_link_href`` maps a catalog-relative path to the CORS-enabled API URL
    its document is published at (see ``api_file_content_url``).
    """
    staged: list[tuple[str, Path]] = []
    rendered: dict[str, tuple[str, dict, str, str]] = {}
    record_url = base_url.removesuffix("/files")

    models = REPO_ROOT / "models"
    for process_dir in sorted(path for path in models.iterdir() if path.is_dir()):
        template = process_dir / "process_graph.json.j2"
        if not template.is_file():
            continue
        text, graph, graph_url, archive_url = render(
            process_dir, base_url, version=version, zenodo_url=record_url
        )
        rendered[process_dir.name] = (text, graph, graph_url, archive_url)
        weights_archive = weights_archive_name(process_dir)
        expected_weights_url = (
            weights_archive_url(
                base_url, weights_archive, weights_archive_path(process_dir)
            )
            if weights_archive
            else None
        )
        problems = (
            validate_model_config(process_dir)
            + validate_runtime_reference(process_dir, graph, archive_url)
            + validate_weights_reference(
                process_dir, graph, expected_weights_url
            )
            + validate_parameter_usage(graph)
            + validate_sar_backscatter(process_dir, graph)
        )
        if problems:
            raise SystemExit("\n".join(problems))
        target = staging / "models" / process_dir.name / "process_graph.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        print(f"rendered {graph_url} -> {target.relative_to(staging)}")
        print(f"  runtime archive: {archive_url}")
        # The UDF source is embedded in the rendered graph, but the STAC Item
        # links it as a standalone asset so the model can be inspected without
        # parsing the graph. config.json/stac.json stay in the source archive.
        staged.append((target.relative_to(staging).as_posix(), target))
        udf = process_dir / "udf.py"
        if udf.is_file():
            udf_target = target.parent / "udf.py"
            udf_target.write_text(udf.read_text(encoding="utf-8"), encoding="utf-8")
            print(f"staged {udf_target.relative_to(staging)}")
            staged.append((udf_target.relative_to(staging).as_posix(), udf_target))

        # The page's copy-paste examples link to this record's graph, while its
        # documentation and DOI links describe this version on the Pages site.
        readme_text, readme_target_url = render_readme(
            process_dir,
            base_url,
            f"{SITE_BASE_URL}/{version}",
            release=True,
            release_version=version,
            doi=doi,
        )
        readme_target = target.parent / "README.md"
        readme_target.write_text(readme_text, encoding="utf-8")
        print(f"rendered {readme_target_url} -> {readme_target.relative_to(staging)}")
        staged.append((readme_target.relative_to(staging).as_posix(), readme_target))

        # The model's citation metadata, harvested by the NFDI4Earth Knowledge
        # Hub from the GitHub release asset of the same content (see
        # scripts/citation.py and publish-release.yml).
        cff_text = citation.render(
            process_dir,
            base_url=base_url,
            version=version,
            doi=doi,
            creators=creators,
            date_released=date.today().isoformat(),
        )
        problems = citation.validate(cff_text, f"{process_dir.name}/{citation.CITATION_FILE}")
        if problems:
            raise SystemExit("\n".join(problems))
        cff_target = target.parent / citation.CITATION_FILE
        cff_target.write_text(cff_text, encoding="utf-8")
        print(f"rendered {cff_target.relative_to(staging)}")
        staged.append((cff_target.relative_to(staging).as_posix(), cff_target))

    # Every benchmark's classifier process, which the benchmark pages of this
    # version run after any model's embeddings (scripts/benchmark_classifier.py).
    for benchmark_id in benchmark_classifier.benchmark_ids():
        text, graph, graph_url = benchmark_classifier.render(
            base_url, version=version, zenodo_url=record_url, benchmark_id=benchmark_id
        )
        problems = benchmark_classifier.validate(graph, base_url)
        if problems:
            raise SystemExit("\n".join(problems))
        target = staging / benchmark_classifier.published_path(
            benchmark_classifier.load_config(benchmark_id)
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        print(f"rendered {graph_url} -> {target.relative_to(staging)}")
        staged.append((target.relative_to(staging).as_posix(), target))

    runtimes = REPO_ROOT / "runtimes"
    for runtime_dir in sorted(path for path in runtimes.iterdir() if path.is_dir()):
        archive = runtime_dir / "dependencies.zip"
        if not archive.is_file():
            raise SystemExit(
                f"{archive} not found; build it with "
                f"scripts/create-python-dependency-archive.py before releasing"
            )
        staged.append((f"runtimes/{runtime_dir.name}.zip", archive))

    # Model archives (e.g. the TerraMind ONNX encoder) are published like the
    # runtime archives. Only archives a model declares are uploaded; the build
    # workflow exports them into weights/.
    weights_dir = REPO_ROOT / "weights"
    staged_weights: set[str] = set()
    for process_dir in sorted(path for path in models.iterdir() if path.is_dir()):
        name = weights_archive_name(process_dir)
        if not name or name in staged_weights:
            continue
        archive = weights_dir / f"{name}.zip"
        if not archive.is_file():
            raise SystemExit(
                f"{archive} not found; build it with the model's "
                f"scripts/export-*-onnx.py before releasing"
            )
        staged_weights.add(name)
        staged.append((f"weights/{name}.zip", archive))

    source_key, source_path = stage_source_archive(version, staging)
    staged.append((source_key, source_path))

    # The catalog is generated last so its Items can point at every staged
    # asset, including the release's own source archive. Asset URLs use the
    # record's file base; the documentation stays on the versioned Pages site.
    catalog = build_catalog(
        models,
        base_url=base_url,
        docs_base_url=f"{SITE_BASE_URL}/{version}",
        version=version,
        doi=doi,
        datetime_value=f"{date.today().isoformat()}T00:00:00Z",
        source_archive_key=source_key,
        zenodo_url=record_url,
        rendered=rendered,
        link_href=stac_link_href,
    )
    for catalog_path in write_catalog(catalog, staging / "stac"):
        print(f"wrote {catalog_path.relative_to(staging)}")
        staged.append((catalog_path.relative_to(staging).as_posix(), catalog_path))

    return staged


def site_url(api: str) -> str:
    """The Zenodo web root for an API base URL."""
    return api[: -len("/api")] if api.endswith("/api") else api


def record_files_url(api: str, record_id: str) -> str:
    """Base URL of a record's files, used as the rendered process-graph base."""
    return f"{site_url(api)}/records/{record_id}/files"


def file_url(api: str, record_id: str, key: str) -> str:
    """Public URL for a file in the (draft) record."""
    quoted = urllib.parse.quote(key, safe="/")
    return f"{record_files_url(api, record_id)}/{quoted}"


def api_file_content_url(api: str, record_id: str, key: str) -> str:
    """CORS-enabled URL for a record file's content.

    Zenodo's web route (``/records/<id>/files/...``) sends no
    ``Access-Control-Allow-Origin`` header, while the API route sends ``*``.
    Browser-based clients such as STAC Browser can therefore only follow the
    API URL, so released STAC documents link there.
    """
    quoted = urllib.parse.quote(key, safe="/")
    return f"{api}/records/{record_id}/files/{quoted}/content"


def upload_files(
    session: requests.Session,
    api: str,
    record_id: str,
    staged: list[tuple[str, Path]],
) -> None:
    """Initialize, upload and commit every staged file on the draft record."""
    files_url = f"{api}/records/{record_id}/draft/files"

    # A retry may target a draft that already has some of these files. Remove
    # them first so the upload can be initialized again.
    listing = api_request(session, "GET", files_url)
    existing = {entry["key"] for entry in listing.get("entries", [])}
    for key, _source in staged:
        if key in existing:
            quoted = urllib.parse.quote(key, safe="/")
            print(f"replacing existing draft file {key}")
            api_request(session, "DELETE", f"{files_url}/{quoted}")

    # One request initializes all keys; uploads then stream each file so large
    # runtime archives are never read into memory.
    api_request(
        session,
        "POST",
        files_url,
        json_body=[{"key": key} for key, _source in staged],
    )

    for key, source in staged:
        quoted = urllib.parse.quote(key, safe="/")
        content_url = f"{files_url}/{quoted}/content"
        size = source.stat().st_size
        print(f"uploading {key} ({size} bytes)")
        with source.open("rb") as handle:
            api_request(
                session,
                "PUT",
                content_url,
                data=handle,
                # InvenioRDM rejects uploads that announce any other media
                # type (415); the type a download is served with is derived
                # from the file key's extension, not from this header.
                content_type="application/octet-stream",
                timeout=1800,
            )
        api_request(session, "POST", f"{files_url}/{quoted}/commit")


def write_github_output(values: dict[str, str]) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as fh:
        for name, value in values.items():
            fh.write(f"{name}={value}\n")


def write_summary(lines: list[str]) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--title", default=None,
        help="Zenodo record title (default: 'fair-geo-fm')",
    )
    parser.add_argument("--version", required=True, help="version string, e.g. the release tag")
    parser.add_argument(
        "--description", default=None,
        help="Zenodo record description as HTML (default: project blurb linking the docs)",
    )
    parser.add_argument(
        "--creators-json", default=json.dumps(DEFAULT_CREATORS),
        help=(
            "Zenodo creators as JSON, e.g. "
            '\'[{"name": "Loos, Daniel", "orcid": "0000-0002-4024-4443"}]\''
        ),
    )
    parser.add_argument(
        "--api-url", default=os.environ.get("ZENODO_API_URL", "https://zenodo.org/api"),
        help="Zenodo API base (use https://sandbox.zenodo.org/api for a dry run)",
    )
    parser.add_argument(
        "--token-env", default="ZENODO_ACCESS_TOKEN",
        help="environment variable holding the Zenodo access token",
    )
    parser.add_argument(
        "--concept-doi",
        default=os.environ.get("ZENODO_CONCEPT_DOI", DEFAULT_CONCEPT_DOI),
        help=(
            "concept (root) DOI to add a new version to "
            f"(default: {DEFAULT_CONCEPT_DOI}; override for the sandbox)"
        ),
    )
    parser.add_argument(
        "--deposition-id", type=int,
        help=(
            "reuse an existing unpublished version draft instead of opening a "
            "new version of --concept-doi"
        ),
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="render and upload, then delete the draft instead of publishing",
    )
    args = parser.parse_args()

    token = os.environ.get(args.token_env)
    if not token:
        raise SystemExit(f"{args.token_env} is not set")

    try:
        creators = json.loads(args.creators_json)
    except json.JSONDecodeError as error:
        raise SystemExit(f"--creators-json is not valid JSON: {error}")
    if not isinstance(creators, list) or not creators:
        raise SystemExit("--creators-json must be a non-empty JSON list")

    description = args.description or release_description(args.version)
    title = args.title or release_title()

    metadata = {
        "title": title,
        "version": args.version,
        "description": description,
        "creators": creators_metadata(creators),
        "publication_date": date.today().isoformat(),
        "resource_type": {"id": "dataset"},
        "publisher": "Zenodo",
        # Zenodo requires a license for open records (legacy API defaulted to
        # CC0 for datasets) and uses ``subjects`` for keyword strings.
        "rights": [{"id": "cc0-1.0"}],
        "subjects": [
            {"subject": keyword}
            for keyword in ("openEO", "geospatial foundation models", "embeddings")
        ],
    }

    api = args.api_url.rstrip("/")
    session = requests.Session()
    session.headers.update({
        "Authorization": f"Bearer {token}",
        "User-Agent": (
            "fair-geo-fm-publish-release/1.0 "
            f"(+https://github.com/{os.environ.get('GITHUB_REPOSITORY', 'danlooo/fair-geo-fm')})"
        ),
    })

    created_new_root = False
    concept_doi = ""

    try:
        if args.deposition_id:
            try:
                draft = api_request(
                    session, "GET", f"{api}/records/{args.deposition_id}/draft",
                    accept=INVENIO_ACCEPT,
                )
            except ApiError as error:
                if error.status != 404:
                    raise
                draft = {}
            # Zenodo refuses to register a DOI without a publisher. Drafts
            # created before this field was set need it added before retrying.
            if draft.get("metadata") and not draft["metadata"].get("publisher"):
                draft = api_request(
                    session, "PUT", f"{api}/records/{args.deposition_id}/draft",
                    json_body={"metadata": metadata_input(draft["metadata"])},
                    accept=INVENIO_ACCEPT,
                )
            doi = draft_doi(draft)
            if not doi:
                # A draft created through the retired deposition API can still
                # be read there, and carries its reserved DOI in its metadata.
                legacy = api_request(
                    session, "GET", f"{api}/deposit/depositions/{args.deposition_id}",
                    accept="application/json",
                )
                doi = (
                    (legacy.get("metadata") or {}).get("prereserve_doi") or {}
                ).get("doi")
        else:
            # Add the release to the existing concept record rather than
            # creating a new root record. ``/api/records/<concept-id>``
            # redirects to the latest published version.
            concept_id = concept_record_id(args.concept_doi)
            try:
                latest = api_request(
                    session, "GET", f"{api}/records/{concept_id}",
                    accept=INVENIO_ACCEPT,
                )
            except ApiError as error:
                if error.status != 410:
                    raise
                # A deleted concept record (HTTP 410 tombstone) has no version
                # to add to, so start a new root record below.
                print(
                    f"{args.concept_doi} was deleted (410); creating a new "
                    "root record"
                )
                latest = None

            if latest is None:
                created_new_root = True
                draft = api_request(
                    session, "POST", f"{api}/records",
                    json_body={
                        "metadata": metadata,
                        "files": {"enabled": True},
                        "access": {"record": "public", "files": "public"},
                    },
                    accept=INVENIO_ACCEPT,
                )
            else:
                latest_version = (latest.get("metadata") or {}).get("version")
                parent = latest.get("parent") or {}
                parent_id = str(parent.get("id") or concept_id)
                parent_doi = (
                    ((parent.get("pids") or {}).get("doi") or {}).get("identifier")
                )
                if parent_doi and normalize_doi(parent_doi) != normalize_doi(
                    args.concept_doi
                ):
                    raise SystemExit(
                        f"record {latest.get('id')} belongs to concept DOI "
                        f"{parent_doi}, not {args.concept_doi}; refusing to create "
                        "a version"
                    )
                if latest_version == args.version:
                    raise SystemExit(
                        f"{args.concept_doi} already has {args.version} as its "
                        "latest version; create a new GitHub release instead of "
                        "re-running this one"
                    )
                print(
                    f"opening a new version of {args.concept_doi} after record "
                    f"{latest.get('id')} (version {latest_version or 'unknown'})"
                )
                try:
                    draft = api_request(
                        session, "POST", f"{api}/records/{latest['id']}/versions",
                        accept=INVENIO_ACCEPT,
                    )
                except ApiError as error:
                    hint = (
                        "\nIf a draft version already exists, rerun with "
                        "--deposition-id set to that draft's id."
                        if error.status in (400, 409)
                        else ""
                    )
                    raise SystemExit(
                        f"could not open a new version of {args.concept_doi}: "
                        f"{error}{hint}"
                    )
                created_parent = str((draft.get("parent") or {}).get("id") or "")
                if created_parent and created_parent != parent_id:
                    raise SystemExit(
                        "refusing to publish: Zenodo created the draft under "
                        f"concept record {created_parent}, expected {parent_id}"
                    )
                # A new-version draft drops version and publication_date, so
                # write this release's metadata onto the draft before uploading.
                draft = api_request(
                    session, "PUT", f"{api}/records/{draft['id']}/draft",
                    json_body={"metadata": metadata},
                    accept=INVENIO_ACCEPT,
                )
            doi = draft_doi(draft)
            if not doi:
                try:
                    draft = api_request(
                        session, "POST",
                        f"{api}/records/{draft['id']}/draft/pids/doi",
                        accept=INVENIO_ACCEPT,
                    )
                except ApiError as error:
                    # Zenodo may have reserved the DOI already; re-read it.
                    if error.status != 400 or "already exists" not in error.body:
                        raise
                    draft = api_request(
                        session, "GET", f"{api}/records/{draft['id']}/draft",
                        accept=INVENIO_ACCEPT,
                    )
                doi = draft_doi(draft)

        record_id = str(draft.get("id") or args.deposition_id)
        if not doi:
            raise SystemExit(
                "Zenodo did not return a pre-reserved DOI; refusing to publish "
                "a record without a citable identifier"
            )
        print(f"draft record {record_id}, reserved DOI {doi}")

        # Zenodo does not serve files under the DOI path (``doi.org/<doi>/...``
        # is treated as a different DOI), so render links against the record
        # itself. The DOI remains the citable identifier for the release.
        base_url = record_files_url(api, record_id)
        staging = Path(tempfile.mkdtemp(prefix="zenodo-release-"))
        try:
            staged = stage_files(
                base_url,
                staging,
                args.version,
                doi,
                creators=creators,
                stac_link_href=lambda path: api_file_content_url(
                    api, record_id, f"stac/{path}"
                ),
            )
            upload_files(session, api, record_id, staged)
        finally:
            shutil.rmtree(staging, ignore_errors=True)

        if args.dry_run:
            api_request(session, "DELETE", f"{api}/records/{record_id}/draft")
            print(f"dry run: deleted draft record {record_id}")
            published_doi = doi
            record_url = f"{site_url(api)}/records/{record_id}"
        else:
            published = api_request(
                session, "POST", f"{api}/records/{record_id}/draft/actions/publish",
                accept=INVENIO_ACCEPT,
            )
            published_doi = draft_doi(published) or published.get("doi") or doi
            concept_doi = (
                (((published.get("parent") or {}).get("pids") or {}).get("doi") or {})
                .get("identifier")
                or ""
            )
            record_url = (
                (published.get("links") or {}).get("self_html")
                or f"{site_url(api)}/records/{record_id}"
            )
            print(f"published {published_doi}")
            if created_new_root:
                print(f"new root DOI: {concept_doi or '(none returned)'}")

        files = "\n".join(
            f"- [{file_url(api, record_id, key)}]({file_url(api, record_id, key)})"
            for key, _source in staged
        )
        summary = [
            "### Zenodo release",
            "",
            f"- record id: `{record_id}`",
            f"- DOI: <https://doi.org/{published_doi}>",
        ]
        if concept_doi:
            summary.append(f"- concept DOI: <https://doi.org/{concept_doi}>")
        if created_new_root:
            summary.append(
                "- the previous concept DOI was deleted; update `CONCEPT_DOI` "
                "(`scripts/process_graphs.py`), `DOCS_ZENODO_CONCEPT_ID` "
                "(`scripts/prepare-docs.mjs`) and `ZENODO_CONCEPT_DOI` to the "
                "new concept DOI"
            )
        summary += [
            f"- record: {record_url}",
            f"- dry run: `{args.dry_run}`",
            "",
            files,
        ]
        write_summary(summary)
        write_github_output(
            {
                "doi": published_doi,
                "concept_doi": concept_doi,
                "deposition_id": record_id,
                "record_url": record_url,
                # Base URL the record's files (and process graphs) live under;
                # build-citation.py --base-url renders the release assets with it.
                "files_url": base_url,
            }
        )
    except ApiError as error:
        print(error, file=sys.stderr)
        # Surface the failure on the run page as well: Actions logs need a
        # signed-in download, so the summary is what a maintainer sees first.
        write_summary([
            "### Zenodo release failed",
            "",
            f"- `{error.method} {error.url}` returned {error.status}",
            "",
            "```",
            error.body[:2000],
            "```",
        ])
        raise SystemExit(1)


if __name__ == "__main__":
    main()
