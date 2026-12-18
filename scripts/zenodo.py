"""A minimal client for Zenodo's InvenioRDM API: drafts, versions, DOIs, files.

The old deposition bucket API (``PUT /api/files/<bucket>/<key>``) is no longer
served by Zenodo; files are uploaded to the draft record instead, as documented
at <https://inveniordm.docs.cern.ch/reference/rest_api_drafts_records/>.

Used by ``publish-release.py``; not a standalone script.
"""

from __future__ import annotations

import os
import sys
import time
import urllib.parse
from pathlib import Path

import requests

from urls import CONCEPT_DOI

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


def session(token: str) -> requests.Session:
    """An authenticated session that names this repository as the client."""
    client = requests.Session()
    client.headers.update({
        "Authorization": f"Bearer {token}",
        "User-Agent": (
            "fair-geo-fm-publish-release/1.0 "
            f"(+https://github.com/{os.environ.get('GITHUB_REPOSITORY', 'danlooo/fair-geo-fm')})"
        ),
    })
    return client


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


def parent_doi(record: dict) -> str:
    """The concept DOI a record belongs to, or ``""``."""
    return (
        (((record.get("parent") or {}).get("pids") or {}).get("doi") or {})
        .get("identifier")
        or ""
    )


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
            f"{CONCEPT_DOI}, got {doi!r}"
        )
    return recid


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


def resume_draft(
    session: requests.Session, api: str, record_id: int
) -> tuple[dict, str | None]:
    """An existing unpublished draft and its reserved DOI.

    Zenodo refuses to register a DOI without a publisher, so a draft created
    before that field was set gets it added first.
    """
    try:
        draft = api_request(
            session, "GET", f"{api}/records/{record_id}/draft",
            accept=INVENIO_ACCEPT,
        )
    except ApiError as error:
        if error.status != 404:
            raise
        draft = {}
    if draft.get("metadata") and not draft["metadata"].get("publisher"):
        draft = api_request(
            session, "PUT", f"{api}/records/{record_id}/draft",
            json_body={"metadata": metadata_input(draft["metadata"])},
            accept=INVENIO_ACCEPT,
        )
    doi = draft_doi(draft)
    if not doi:
        # A draft created through the retired deposition API can still be
        # read there, and carries its reserved DOI in its metadata.
        legacy = api_request(
            session, "GET", f"{api}/deposit/depositions/{record_id}",
            accept="application/json",
        )
        doi = ((legacy.get("metadata") or {}).get("prereserve_doi") or {}).get("doi")
    return draft, doi


def open_version(
    session: requests.Session,
    api: str,
    concept_doi: str,
    version: str,
    metadata: dict,
) -> tuple[dict, bool]:
    """A new draft version of ``concept_doi`` carrying ``metadata``.

    Adds the release to the existing concept record rather than creating a
    new root record; ``/api/records/<concept-id>`` redirects to the latest
    published version. A deleted concept record (HTTP 410 tombstone) has no
    version to add to, so a new root record is created instead. Returns the
    draft and whether it is a new root record.
    """
    concept_id = concept_record_id(concept_doi)
    try:
        latest = api_request(
            session, "GET", f"{api}/records/{concept_id}", accept=INVENIO_ACCEPT,
        )
    except ApiError as error:
        if error.status != 410:
            raise
        print(f"{concept_doi} was deleted (410); creating a new root record")
        draft = api_request(
            session, "POST", f"{api}/records",
            json_body={
                "metadata": metadata,
                "files": {"enabled": True},
                "access": {"record": "public", "files": "public"},
            },
            accept=INVENIO_ACCEPT,
        )
        return draft, True

    latest_version = (latest.get("metadata") or {}).get("version")
    parent_id = str((latest.get("parent") or {}).get("id") or concept_id)
    latest_concept = parent_doi(latest)
    if latest_concept and normalize_doi(latest_concept) != normalize_doi(concept_doi):
        raise SystemExit(
            f"record {latest.get('id')} belongs to concept DOI "
            f"{latest_concept}, not {concept_doi}; refusing to create a version"
        )
    if latest_version == version:
        raise SystemExit(
            f"{concept_doi} already has {version} as its latest version; "
            "create a new GitHub release instead of re-running this one"
        )
    print(
        f"opening a new version of {concept_doi} after record "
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
            f"could not open a new version of {concept_doi}: {error}{hint}"
        )
    created_parent = str((draft.get("parent") or {}).get("id") or "")
    if created_parent and created_parent != parent_id:
        raise SystemExit(
            "refusing to publish: Zenodo created the draft under "
            f"concept record {created_parent}, expected {parent_id}"
        )
    # A new-version draft drops version and publication_date, so write this
    # release's metadata onto the draft before uploading.
    draft = api_request(
        session, "PUT", f"{api}/records/{draft['id']}/draft",
        json_body={"metadata": metadata},
        accept=INVENIO_ACCEPT,
    )
    return draft, False


def reserve_doi(
    session: requests.Session, api: str, draft: dict
) -> tuple[dict, str | None]:
    """The draft with its DOI reserved, and that DOI."""
    doi = draft_doi(draft)
    if doi:
        return draft, doi
    try:
        draft = api_request(
            session, "POST", f"{api}/records/{draft['id']}/draft/pids/doi",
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
    return draft, draft_doi(draft)


def publish(session: requests.Session, api: str, record_id: str) -> dict:
    """Publish the draft; returns the published record."""
    return api_request(
        session, "POST", f"{api}/records/{record_id}/draft/actions/publish",
        accept=INVENIO_ACCEPT,
    )


def delete_draft(session: requests.Session, api: str, record_id: str) -> None:
    api_request(session, "DELETE", f"{api}/records/{record_id}/draft")


def site_url(api: str) -> str:
    """The Zenodo web root for an API base URL."""
    return api[: -len("/api")] if api.endswith("/api") else api


def record_url(api: str, record_id: str) -> str:
    """The record's web page."""
    return f"{site_url(api)}/records/{record_id}"


def record_files_url(api: str, record_id: str) -> str:
    """Base URL of a record's files, used as the rendered process-graph base."""
    return f"{record_url(api, record_id)}/files"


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
