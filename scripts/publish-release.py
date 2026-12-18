#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "cffconvert==2.0.0", "geopandas", "jinja2", "jsonschema", "pyogrio", "pyyaml",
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
project's existing concept record (``--concept-doi``, default: the ``doi``
of the root ``CITATION.cff``) through Zenodo's InvenioRDM API, reserves the
version DOI before uploading, renders every process graph and model README
with the record's file URL as the base URL, uploads all files, and publishes
the version last so a partially uploaded record never goes live. The concept
DOI therefore always resolves to the latest release. If Zenodo reports the
concept record as deleted (HTTP 410 with a tombstone), there is no version to
add to, so the script creates a new root record; the summary and the
``concept_doi`` step output carry the new concept DOI to put in
``CITATION.cff``.

The Zenodo API calls are in ``scripts/zenodo.py``.

The token needs the ``deposit:write`` and ``deposit:actions`` scopes and is
read from ``ZENODO_ACCESS_TOKEN`` by default.

Usage:
    uv run scripts/publish-release.py --version v0.2

The record's title, description (the ``abstract``), creators (the ``authors``),
license, keywords and resource type (``type``) come from ``CITATION.cff`` at
the repository root (``scripts/project_citation.py``); the version is a
separate metadata field, and the description links the source code and that
version's documentation.

Runtime archives (``runtimes/*/dependencies.zip``) must already be built, e.g.
with ``scripts/create-python-dependency-archive.py``.
"""

from __future__ import annotations

import argparse
import html
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path
from typing import Callable

import benchmark_classifier
import citation
import project_citation
import zenodo
from model_config import (
    validate_model_config,
    weights_archive_name,
    weights_archive_path,
)
from model_page import render_readme
from process_graphs import (
    render,
    validate_parameter_usage,
    validate_runtime_reference,
    validate_sar_backscatter,
    validate_weights_reference,
)
from stac_catalog import build_catalog, write_catalog
from urls import CONCEPT_DOI, SITE_BASE_URL, weights_archive_url

REPO_ROOT = Path(__file__).resolve().parent.parent


def release_metadata(cff: dict, version: str) -> dict:
    """The Zenodo record metadata of ``version``, from ``CITATION.cff``."""
    return {
        "title": cff["title"],
        "version": version,
        "description": release_description(cff, version),
        "creators": creators_metadata(cff["authors"]),
        "publication_date": date.today().isoformat(),
        # CFF types (software, dataset) are Zenodo resource type ids too.
        "resource_type": {"id": cff.get("type", "software")},
        "publisher": "Zenodo",
        # Zenodo requires a license for open records and uses ``subjects`` for
        # keyword strings.
        "rights": license_ids(cff),
        "subjects": [{"subject": keyword} for keyword in cff["keywords"]],
    }


def release_description(cff: dict, version: str) -> str:
    """Zenodo record description as HTML: the CFF ``abstract``, then links to
    the source code and the version's documentation."""
    site = f"{SITE_BASE_URL}/{version}/"
    code = cff["repository-code"]
    return (
        f"<p>{html.escape(cff['abstract'])}</p>"
        f'<p>Source code: <a href="{code}">{code}</a>. '
        f'Documentation of this version: <a href="{site}">{site}</a>.</p>'
    )


def license_ids(cff: dict) -> list[dict]:
    """Zenodo rights of the CFF ``license``: SPDX ids, lowercased as Zenodo's
    license vocabulary spells them (``CC0-1.0`` -> ``cc0-1.0``)."""
    licenses = cff["license"] if isinstance(cff["license"], list) else [cff["license"]]
    return [{"id": license.lower()} for license in licenses]


def creators_metadata(authors: list[dict]) -> list[dict]:
    """Translate CFF authors to InvenioRDM creators.

    A person (``family-names``, ``given-names``) becomes a personal creator,
    an entity (``name``) an organizational one. ``orcid`` (a URL in CFF)
    becomes a creator identifier, so Zenodo links the record to the ORCID
    profile; ``affiliation`` is optional.
    """
    translated = []
    for author in authors:
        if author.get("family-names"):
            family, given = author["family-names"], author.get("given-names", "")
            person = {
                "type": "personal",
                "name": f"{family}, {given}" if given else family,
                "family_name": family,
            }
            if given:
                person["given_name"] = given
        else:
            person = {"type": "organizational", "name": author["name"]}
        if author.get("orcid"):
            orcid = author["orcid"].removeprefix("https://orcid.org/")
            person["identifiers"] = [{"identifier": orcid, "scheme": "orcid"}]
        entry = {"person_or_org": person}
        if author.get("affiliation"):
            entry["affiliations"] = [{"name": author["affiliation"]}]
        translated.append(entry)
    return translated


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
    stac_link_href: Callable[[str], str] | None = None,
) -> list[tuple[str, Path]]:
    """Render graphs and collect code/runtime/source/STAC files as (key, path).

    The graph is rendered for the record's file base and records the release
    tag and record page it belongs to (``version`` / ``zenodo_url``), so a
    stored job can be traced back to its citable record. The STAC catalog is
    built last, so its Items can point at every staged asset.
    ``stac_link_href`` maps a catalog-relative path to the CORS-enabled API URL
    its document is published at (see ``zenodo.api_file_content_url``).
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
        # scripts/citation.py and full.yml).
        cff_text = citation.render(
            process_dir,
            base_url=base_url,
            version=version,
            doi=doi,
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


def release_summary(
    file_urls: list[str],
    *,
    record_id: str,
    doi: str,
    concept_doi: str,
    created_new_root: bool,
    record_url: str,
    dry_run: bool,
) -> list[str]:
    """The run summary's lines: the record, its DOIs and every file."""
    summary = [
        "### Zenodo release",
        "",
        f"- record id: `{record_id}`",
        f"- DOI: <https://doi.org/{doi}>",
    ]
    if concept_doi:
        summary.append(f"- concept DOI: <https://doi.org/{concept_doi}>")
    if created_new_root:
        summary.append(
            "- the previous concept DOI was deleted; set the new concept DOI "
            "as `doi` in `CITATION.cff` and in `README.md` and "
            "`guide/background.md` (`build-citation.py --check` lists them)"
        )
    return summary + [
        f"- record: {record_url}",
        f"- dry run: `{dry_run}`",
        "",
        "\n".join(f"- [{url}]({url})" for url in file_urls),
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--version", required=True, help="version string, e.g. the release tag")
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
        default=os.environ.get("ZENODO_CONCEPT_DOI", CONCEPT_DOI),
        help=(
            "concept (root) DOI to add a new version to "
            f"(default: {CONCEPT_DOI} from CITATION.cff; override for the sandbox)"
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

    metadata = release_metadata(project_citation.load(), args.version)
    api = args.api_url.rstrip("/")
    session = zenodo.session(token)
    try:
        if args.deposition_id:
            draft, doi = zenodo.resume_draft(session, api, args.deposition_id)
            created_new_root = False
        else:
            draft, created_new_root = zenodo.open_version(
                session, api, args.concept_doi, args.version, metadata
            )
            draft, doi = zenodo.reserve_doi(session, api, draft)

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
        base_url = zenodo.record_files_url(api, record_id)
        staging = Path(tempfile.mkdtemp(prefix="zenodo-release-"))
        try:
            staged = stage_files(
                base_url,
                staging,
                args.version,
                doi,
                stac_link_href=lambda path: zenodo.api_file_content_url(
                    api, record_id, f"stac/{path}"
                ),
            )
            zenodo.upload_files(session, api, record_id, staged)
        finally:
            shutil.rmtree(staging, ignore_errors=True)

        concept_doi = ""
        if args.dry_run:
            zenodo.delete_draft(session, api, record_id)
            print(f"dry run: deleted draft record {record_id}")
            published_doi = doi
            record_url = zenodo.record_url(api, record_id)
        else:
            published = zenodo.publish(session, api, record_id)
            published_doi = zenodo.draft_doi(published) or published.get("doi") or doi
            concept_doi = zenodo.parent_doi(published)
            record_url = (
                (published.get("links") or {}).get("self_html")
                or zenodo.record_url(api, record_id)
            )
            print(f"published {published_doi}")
            if created_new_root:
                print(f"new root DOI: {concept_doi or '(none returned)'}")

        write_summary(release_summary(
            [zenodo.file_url(api, record_id, key) for key, _source in staged],
            record_id=record_id,
            doi=published_doi,
            concept_doi=concept_doi,
            created_new_root=created_new_root,
            record_url=record_url,
            dry_run=args.dry_run,
        ))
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
    except zenodo.ApiError as error:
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
