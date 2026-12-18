"""Run openEO batch jobs on CDSE: connect, wait, download, describe.

Shared by ``test-models.py``, ``benchmark.py`` and ``render-previews.py``, so
the benchmark and the previews run on exactly the code path the release smoke
test exercises. Importers list ``openeo`` and ``requests`` in their PEP 723
headers.
"""

from __future__ import annotations

import os
import time
from datetime import datetime
from pathlib import Path

import openeo
import requests

DEFAULT_BACKEND = "https://openeo.dataspace.copernicus.eu"
TERMINAL_STATUSES = {"finished", "error", "canceled"}

# The Sentinel-2 baseline ("Baseline Sentinel 2" on the site) that the
# benchmark and the home page previews compare the models with.
BASELINE_ID = "s2_baseline"
BASELINE_NAME = "Baseline Sentinel 2"
# SCL classes masked before compositing: no data, saturated, cloud shadow,
# cloud medium/high probability, thin cirrus, snow.
BASELINE_MASKED_SCL = [0, 1, 3, 8, 9, 10, 11]


def load_masked_sentinel2(connection, spatial_extent, temporal_extent, bands: list[str]):
    """Sentinel-2 L2A ``bands`` with the ``BASELINE_MASKED_SCL`` classes masked."""
    cube = connection.load_collection(
        "SENTINEL2_L2A",
        spatial_extent=spatial_extent,
        temporal_extent=temporal_extent,
        bands=[*bands, "SCL"],
        max_cloud_cover=80,
    )
    scl = cube.band("SCL")
    cloudy = scl == BASELINE_MASKED_SCL[0]
    for value in BASELINE_MASKED_SCL[1:]:
        cloudy = cloudy | (scl == value)
    return cube.filter_bands(bands).mask(cloudy)


# The matrix runs all models in parallel against the same service account, so
# the backend answers some calls with ``429 Too Many Requests``. The client's
# default retry policy does not cover that: urllib3 only retries idempotent
# methods, and starting a job is a POST. Allow every method and honour the
# ``Retry-After`` header the backend sends.
RATE_LIMIT_RETRY = {
    "total": 5,
    "backoff_factor": 2.0,
    "status_forcelist": [429, 502, 503, 504],
    "allowed_methods": None,
}


def connect(backend: str):
    """Return an authenticated connection using client credentials."""
    client_id = os.environ.get("OPENEO_AUTH_CLIENT_ID")
    client_secret = os.environ.get("OPENEO_AUTH_CLIENT_SECRET")
    if not client_id or not client_secret:
        raise SystemExit(
            "OPENEO_AUTH_CLIENT_ID and OPENEO_AUTH_CLIENT_SECRET must be set"
        )

    connection = openeo.connect(backend, retry=RATE_LIMIT_RETRY)
    arguments = {"client_id": client_id, "client_secret": client_secret}
    if provider_id := os.environ.get("OPENEO_AUTH_PROVIDER_ID"):
        arguments["provider_id"] = provider_id
    connection.authenticate_oidc_client_credentials(**arguments)

    account = connection.describe_account()
    print(f"authenticated as {account.get('user_id', 'unknown user')}")
    return connection


def poll_status(job, attempts: int = 6, delay: float = 30.0) -> str:
    """The job's status, retrying transient server errors.

    CDSE sometimes answers ``GET /jobs/{id}`` with a 5xx while its job
    database is unavailable ("For transient errors it might be enough to
    retry"), which once failed every job of a benchmark at the same moment.
    ``RATE_LIMIT_RETRY`` leaves out 500 because it also covers POSTs, where
    a retry could start a second job; polling is safe to repeat.
    """
    for attempt in range(1, attempts + 1):
        try:
            return job.status()
        except (openeo.rest.OpenEoApiError, requests.exceptions.RequestException) as error:
            status_code = getattr(error, "http_status_code", None)
            if attempt == attempts or (status_code is not None and status_code < 500):
                raise
            pause = delay * 2 ** (attempt - 1)
            print(
                f"  job {job.job_id}: status poll {attempt}/{attempts} failed: "
                f"{error}; retrying in {pause:.0f}s"
            )
            time.sleep(pause)


def wait_for_job(job, timeout_seconds: float, poll_interval: float) -> None:
    """Start a job and wait until it reaches a terminal state."""
    started = time.monotonic()
    job.start()
    last_status = None
    while True:
        status = poll_status(job)
        if status != last_status:
            elapsed = int(time.monotonic() - started)
            print(f"  job {job.job_id}: {status} after {elapsed}s")
            last_status = status
        if status in TERMINAL_STATUSES:
            break
        if time.monotonic() - started > timeout_seconds:
            raise TimeoutError(
                f"job {job.job_id} did not finish within {timeout_seconds / 60:.0f} minutes"
            )
        time.sleep(poll_interval)

    if status != "finished":
        print(f"  job {job.job_id} did not finish; fetching its logs")
        try:
            entries = job.logs(audience="all")
        except Exception as error:  # noqa: BLE001 - logs are diagnostic only
            print(f"  could not fetch job logs with audience=all: {error}")
            try:
                entries = job.logs()
            except Exception as fallback_error:  # noqa: BLE001
                print(f"  could not fetch job logs: {fallback_error}")
                entries = []
        for entry in entries:
            print(f"  log: {entry}")
        message = f"job {job.job_id} finished with status {status!r}"
        cause = job_failure_cause(entries)
        if cause:
            message += f": {cause}"
        raise RuntimeError(message)


# The prefixes of the openEO batch job's final error on CDSE, which say nothing
# about the cause.
_FAILURE_PREFIXES = (
    "OpenEO batch job failed: ",
    "Python exception while evaluating processing graph: ",
)


def job_failure_cause(entries, max_length: int = 300) -> str:
    """The cause of a failed job, from its log entries, for error messages.

    The back-end's last ``OpenEO batch job failed`` entry names it (e.g. a
    ``MemoryError`` or a missing file), else the last error entry. On one
    line, without the generic prefixes and cut to ``max_length``, so that it
    fits in a result file; the full logs are printed above.
    """
    errors = [
        str(entry.get("message") or "")
        for entry in entries
        if isinstance(entry, dict) and entry.get("level") == "error"
    ]
    final = [message for message in errors if message.startswith(_FAILURE_PREFIXES[0])]
    message = (final or errors or [""])[-1]
    for prefix in _FAILURE_PREFIXES:
        message = message.removeprefix(prefix)
    message = " ".join(message.split())
    if len(message) > max_length:
        message = message[: max_length - 1] + "…"
    return message


def _parse_timestamp(value: str | None) -> datetime | None:
    """Parse an RFC 3339 timestamp from the openEO API."""
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def job_statistics(
    job, job_name: str, subjob_name: str, wall_time: float | None = None
) -> dict:
    """One CSV row with the time and resources a CDSE job used.

    ``job_name`` is the test group (``model`` or ``client``) and
    ``subjob_name`` the model directory or client that ran, so each cell holds
    one fact. ``github_actions_job_id`` is the Actions job id from
    ``GITHUB_JOB`` (empty outside Actions). ``job_time`` is the wall time from
    submission to the last status update, so it includes queueing.
    ``cdse_time`` is the back-end's ``usage.duration``, which excludes queueing
    and starting. Both are seconds. ``used_credits`` is the job's ``costs`` in
    the back-end's billing currency (credits on CDSE). The CPU and memory
    values keep the unit CDSE reports.
    """
    try:
        data = job.describe()
    except Exception as error:  # noqa: BLE001 - statistics must not fail the test
        print(f"  could not describe job {job.job_id} for statistics: {error}")
        data = {}

    created = _parse_timestamp(data.get("created"))
    updated = _parse_timestamp(data.get("updated"))
    if created and updated:
        job_time = (updated - created).total_seconds()
    else:
        job_time = wall_time

    usage = data.get("usage") or {}
    cpu = usage.get("cpu") or {}
    memory = usage.get("memory") or {}
    duration = usage.get("duration") or {}

    return {
        "cdse_job_id": job.job_id,
        "github_actions_job_id": os.environ.get("GITHUB_JOB", ""),
        "job_name": job_name,
        "subjob_name": subjob_name,
        "job_time": round(job_time, 1) if job_time is not None else "",
        "cdse_time": duration.get("value", ""),
        "used_credits": data.get("costs") if data.get("costs") is not None else "",
        "used_cpu": cpu.get("value", ""),
        "used_cpu_unit": cpu.get("unit", ""),
        "used_ram": memory.get("value", ""),
        "used_ram_unit": memory.get("unit", ""),
    }


def download_results(job, download_dir: Path, attempts: int = 4, delay: float = 30.0):
    """Download the job results, retrying transient connection failures.

    Large results are fetched in ranges, but a connection that breaks while a
    response body is streamed surfaces as ``ChunkedEncodingError``/
    ``IncompleteRead`` and is not retried by urllib3 (only failures at request
    time are). Retry here; the client truncates the target file on each
    attempt, so a partial download is not resumed or appended to.
    """
    for attempt in range(1, attempts + 1):
        try:
            return job.get_results().download_files(target=download_dir)
        except requests.exceptions.RequestException as error:
            if attempt == attempts:
                raise
            pause = delay * 2 ** (attempt - 1)
            print(
                f"  download attempt {attempt}/{attempts} failed: {error}; "
                f"retrying in {pause:.0f}s"
            )
            time.sleep(pause)
