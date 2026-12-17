#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "jinja2",
#     "netcdf4",
#     "numpy",
#     "openeo>=0.42.0",
#     "requests",
#     "xarray",
# ]
# ///
"""Run every model's documented openEO example on CDSE as a release smoke test.

For each ``models/*/`` directory the process graph is rendered from its
template, the example values from ``config.json`` are substituted for the
process parameters, and the graph is submitted as a batch job to
``openeo.dataspace.copernicus.eu``. The job result is downloaded and checked
for the expected embedding dimensions and some finite values, so a release
cannot publish a model whose example does not run.

Authentication uses the OIDC client credentials flow, which is the only
non-interactive option offered by CDSE (``/credentials/basic`` is not
available). Provide the client id and secret through the environment:

    OPENEO_AUTH_CLIENT_ID
    OPENEO_AUTH_CLIENT_SECRET
    OPENEO_AUTH_PROVIDER_ID   (optional; CDSE is the only provider)

Use a CDSE service account (or a Sentinel Hub dashboard OAuth client) as
described in
<https://documentation.dataspace.copernicus.eu/APIs/openEO/authentication/client_credentials.html>.
The service account has its own job list and processing credits, so ask CDSE
support to link them to the project account.

The graph is submitted inline instead of through its ``namespace`` URL for a
release: a draft Zenodo record is private and its files cannot be fetched by
the CDSE back-end. ``--base-url`` therefore only controls the public runtime
archive URL rendered into ``udf-dependency-archives``; the staging site
(``https://danlooo.github.io/fair-geo-fm/main``) is reachable during the
release workflow.

``--client`` tests the usage examples a model page documents instead of the
inline graph. The snippets are read from the page rendered by ``model.md.j2``,
so a broken documented example fails the test:

- ``web``: submit the Web editor's process-graph JSON, which resolves the
  model through its ``namespace`` URL (the ``remote-process-definition``
  extension that CDSE supports).
- ``python``: run the page's Python snippet with the official Python client in
  a subprocess.
- ``r``: run the page's R snippet with ``Rscript`` and the official R client.

``--benchmark`` (with ``--client``) tests every benchmark page's usage
examples for the selected models instead: the model's embeddings followed by
the benchmark's classifier (or regressor) process, rendered from
``benchmarks/usage.md.j2``. The result must hold exactly one band per
benchmark task: ``<task>_probability`` with probabilities between 0 and 1, or
for a regression ``<task>_prediction`` with finite values. The benchmark itself already runs
every model in CI (``_benchmark.yml``), so one model is enough here.

``--guide`` (with ``--client``) tests the guide's "Reduce costs" examples
instead (``guide/optimization.md.j2``): a job that saves TESSERA v1 embeddings
as NetCDF, then a second job that loads them with ``load_stac`` and reduces
the bands. The Web editor tab has two process graphs; the second one's
``<results url>`` is replaced with the first job's signed results URL (its
``canonical`` link), as users are told to do. The
analysis must be a NetCDF result with finite values.

Only the interactive login is adapted for the non-interactive CI run: the
Python snippet's ``authenticate_oidc()`` picks up the client-credentials flow
from ``OPENEO_AUTH_METHOD``, and the R snippet's bare ``login()`` is replaced
with the equivalent ``login(config = list(grant_type = "client_credentials"...))``
because the R client has no environment-driven client-credentials mode.
Everything else runs exactly as documented.

The ``web``, ``python`` and ``r`` examples resolve the graph over the network,
so ``--base-url`` must point at a publication target that is readable by the
client and the back-end. Use the staging site (the default) for a release test;
a draft Zenodo record is private, and staging is overwritten on every deploy,
so this checks the deployed example rather than the working-tree template.

Failed jobs are kept (their logs and results remain on CDSE for inspection);
successful inline jobs are deleted unless ``--keep-jobs`` is given. Jobs
created by the Python and R snippets are left on CDSE, because the snippets do
not expose their job ids.

``--stats-file`` appends one row per CDSE job with its id, wall time, processing
time, credits, CPU and memory usage. The inline model and Web editor jobs are
described before they are deleted; the Python and R jobs are found by
comparing the account's job list around the snippet run.

Usage:
    OPENEO_AUTH_CLIENT_ID=... OPENEO_AUTH_CLIENT_SECRET=... \\
        uv run scripts/test-models.py

    uv run scripts/test-models.py --model tessera_v1 --keep-jobs

    uv run scripts/test-models.py --model alphaearth \\
        --client web --client python --client r

    uv run scripts/test-models.py --model tessera_v1 --benchmark \\
        --client web --client python --client r

    uv run scripts/test-models.py --guide \\
        --client web --client python --client r
"""

from __future__ import annotations

import argparse
import copy
import csv
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from datetime import datetime
from pathlib import Path

import numpy as np
import openeo
import requests
import xarray as xr
import benchmark_classifier
from process_graphs import DEFAULT_BASE_URL, SITE_BASE_URL, render, render_readme

DEFAULT_BACKEND = "https://openeo.dataspace.copernicus.eu"
REPO_ROOT = Path(__file__).resolve().parent.parent
TERMINAL_STATUSES = {"finished", "error", "canceled"}
SPATIAL_DIMENSIONS = ("x", "y", "lon", "lat")
# Client names and the Markdown code-fence language of their documented example.
CLIENTS = {"web": "json", "python": "python", "r": "r"}
# Columns of the per-job statistics CSV written with ``--stats-file``.
# Every column holds one fact: ``job_name`` is the test group (``model`` or
# ``client``) and ``subjob_name`` the model directory or client within it, so
# the pair ``model``/``alphaearth`` and ``client``/``web`` replace the
# composite labels the table used to carry. ``github_actions_job_id`` is the
# Actions job id (``GITHUB_JOB``) that ran the test. ``job_time`` and
# ``cdse_time`` are in seconds; ``used_cpu`` and ``used_ram`` keep the unit the
# back-end reports next to the value.
STATS_COLUMNS = [
    "cdse_job_id",
    "github_actions_job_id",
    "job_name",
    "subjob_name",
    "job_time",
    "cdse_time",
    "used_credits",
    "used_cpu",
    "used_cpu_unit",
    "used_ram",
    "used_ram_unit",
]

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


def discover_models(repo_root: Path, selected: list[str] | None) -> list[Path]:
    """Model directories that have both a config and a graph template."""
    models = [
        path
        for path in sorted((repo_root / "models").iterdir())
        if path.is_dir()
        and (path / "config.json").is_file()
        and (path / "process_graph.json.j2").is_file()
    ]
    if selected:
        known = {path.name for path in models}
        unknown = sorted(set(selected) - known)
        if unknown:
            raise SystemExit(f"unknown model(s): {', '.join(unknown)}")
        models = [path for path in models if path.name in selected]
    if not models:
        raise SystemExit("no model directories with a process graph template found")
    return models


def parameter_values(config: dict) -> dict:
    """The example values the documentation shows for a model.

    Required parameters carry an ``example``; optional ones a
    ``default_value``. The values are published in the process graph's
    parameter schemas as well, but reading them from ``config.json`` keeps the
    smoke test on the same values a user copies from the model page.
    """
    values = {}
    for parameter in config.get("parameters", []):
        name = parameter["name"]
        if "example" in parameter:
            values[name] = parameter["example"]
        elif "default_value" in parameter:
            values[name] = parameter["default_value"]
        elif parameter.get("required"):
            raise ValueError(f"required parameter {name!r} has no example")
    return values


def substitute_parameters(node, values: dict):
    """Replace ``from_parameter`` nodes for the process's own parameters.

    ``from_parameter`` is also used inside callback process graphs, where it
    refers to the callback's ``x``/``value``/``data`` argument rather than a
    process parameter. Only names present in ``values`` are substituted, so
    those callback references are left untouched.
    """
    if isinstance(node, dict):
        if set(node) == {"from_parameter"} and node["from_parameter"] in values:
            return copy.deepcopy(values[node["from_parameter"]])
        return {key: substitute_parameters(value, values) for key, value in node.items()}
    if isinstance(node, list):
        return [substitute_parameters(value, values) for value in node]
    return node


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


def append_statistics(stats_file: Path | None, rows: list[dict]) -> None:
    """Append rows to the statistics CSV, writing the header once."""
    if stats_file is None or not rows:
        return
    stats_file.parent.mkdir(parents=True, exist_ok=True)
    write_header = not stats_file.exists() or stats_file.stat().st_size == 0
    with stats_file.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=STATS_COLUMNS)
        if write_header:
            writer.writeheader()
        writer.writerows(rows)


def list_untitled_job_ids(connection) -> set[str]:
    """Ids of untitled jobs for the service account, newest 100 jobs.

    The snippets create their job without a title, while the model and Web
    editor tests title theirs (`ci_test_*`, `ci_client_web_*`). Filtering on
    that keeps a concurrent model job out of a snippet's before/after diff.
    """
    try:
        return {
            job["id"]
            for job in connection.list_jobs(limit=100)
            if not job.get("title")
        }
    except Exception as error:  # noqa: BLE001 - statistics must not fail the test
        print(f"  could not list jobs for statistics: {error}")
        return set()


def append_new_job_statistics(
    connection, before: set[str], stats_file: Path | None, client: str
) -> None:
    """Collect statistics for jobs a snippet created while it ran.

    The documented Python and R examples do not expose the id of the job they
    create, so compare the account's untitled jobs before and after the
    snippet. The client under test names the row (``client``/``python`` or
    ``client``/``r``); the client matrix runs one snippet at a time, so a job
    seen by one snippet is the one that snippet created. A job deleted by its
    owner in between is skipped. The final merge still deduplicates by job id.
    """
    rows = []
    for job_id in sorted(list_untitled_job_ids(connection) - before):
        try:
            rows.append(job_statistics(connection.job(job_id), "client", client))
        except Exception as error:  # noqa: BLE001
            print(f"  could not read statistics for job {job_id}: {error}")
    append_statistics(stats_file, rows)


def embedding_count(dataset) -> tuple[int, str]:
    """Number of embeddings in a CDSE NetCDF result.

    The raster writer may expose the embedding axis as a ``bands``/``band``
    dimension, as a coordinate, or (as the CDSE NetCDF writer does for these
    graphs) as one data variable per embedding with only ``t``/``y``/``x``
    dimensions. Accept all three representations.
    """
    for name in ("bands", "band"):
        if name in dataset.sizes:
            return dataset.sizes[name], f"{name!r} dimension"
        if name in dataset.coords:
            return dataset.coords[name].size, f"{name!r} coordinate"

    spatial = [
        variable
        for variable in dataset.data_vars.values()
        if sum(name in variable.dims for name in SPATIAL_DIMENSIONS) >= 2
        and variable.dtype.kind in "fiu"
    ]
    if spatial:
        return len(spatial), "one data variable per embedding"
    raise RuntimeError(
        f"cannot determine the embedding count; dims={dict(dataset.sizes)}, "
        f"data variables={list(dataset.data_vars)[:10]}"
    )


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


def download_and_verify(
    job, download_dir: Path, config: dict, *, download_attempts: int = 4
) -> Path:
    """Download the result and check the embedding shape and values."""
    download_dir.mkdir(parents=True, exist_ok=True)
    files = download_results(job, download_dir, attempts=download_attempts)
    result = next(
        (
            path
            for path in files
            if path.suffix.lower() in {".nc", ".nc4", ".netcdf"}
        ),
        None,
    )
    if result is None:
        raise RuntimeError(
            "no NetCDF result found; downloaded: "
            + ", ".join(str(path) for path in files)
        )

    verify_dataset(result, config)
    return result


def verify_dataset(result: Path, config: dict) -> None:
    """Check a downloaded NetCDF result for the expected shape and values."""
    expected = set(config.get("dimensions") or [])
    with xr.open_dataset(result) as dataset:
        sizes = dict(dataset.sizes)
        embeddings, source = embedding_count(dataset)
        print(f"  result: {result} dims={sizes}")
        print(
            f"  embeddings: {embeddings} ({source}); "
            f"data variables: {len(dataset.data_vars)} "
            f"{list(dataset.data_vars)[:5]}"
        )

        if expected and embeddings not in expected:
            raise RuntimeError(
                f"{embeddings} embeddings ({source}), expected one of "
                f"{sorted(expected)}; dims={sizes}, "
                f"data variables={list(dataset.data_vars)[:10]}"
            )

        spatial_dims = [name for name in SPATIAL_DIMENSIONS if name in sizes]
        if len(spatial_dims) < 2:
            raise RuntimeError(
                f"result has no spatial dimensions ({', '.join(SPATIAL_DIMENSIONS)}): "
                f"{sizes}"
            )
        if any(sizes[name] == 0 for name in spatial_dims):
            raise RuntimeError(f"result has an empty spatial dimension: {sizes}")

        for variable in dataset.data_vars.values():
            # Metadata variables such as ``crs`` or ``spatial_ref`` may be
            # strings; only numeric arrays can carry embedding values.
            if variable.dtype.kind not in "fiu":
                continue
            subset = variable.isel(
                {
                    name: slice(0, 16)
                    for name in variable.dims
                    if name in ("t", "band", "bands", *SPATIAL_DIMENSIONS)
                }
            )
            if np.isfinite(np.asarray(subset.values)).any():
                break
        else:
            raise RuntimeError("result contains no finite values")

    print(f"  verified {result}")


def test_model(
    connection,
    process_dir: Path,
    *,
    base_url: str,
    version: str,
    timeout_seconds: float,
    poll_interval: float,
    download_dir: Path,
    keep_jobs: bool,
    download_attempts: int = 4,
    stats_file: Path | None = None,
) -> Path:
    """Render, submit and verify one model's documented example."""
    config = json.loads((process_dir / "config.json").read_text(encoding="utf-8"))
    values = parameter_values(config)
    _text, graph, graph_url, archive_url = render(process_dir, base_url, version=version)

    process_graph = substitute_parameters(graph["process_graph"], values)
    if '"from_parameter"' in json.dumps(process_graph):
        # Callback parameters such as run_udf's ``data`` are expected here, but
        # a leftover process parameter would mean the example never supplied it.
        remaining = json.dumps(process_graph).count('"from_parameter"')
        print(f"  {remaining} callback parameter reference(s) left in the graph")

    print(f"  graph: {graph_url}")
    print(f"  runtime archive: {archive_url or '(none)'}")

    job = connection.create_job(
        {"process_graph": process_graph},
        title=f"ci_test_{process_dir.name}",
        description=f"Smoke test of the documented {process_dir.name} example",
        job_options=graph.get("default_job_options") or None,
    )
    print(f"  created job {job.job_id}")
    submitted = time.monotonic()

    succeeded = False
    try:
        wait_for_job(job, timeout_seconds, poll_interval)
        result = download_and_verify(
            job, download_dir, config, download_attempts=download_attempts
        )
        succeeded = True
        return result
    finally:
        # Collect before deleting: a deleted job no longer reports its usage.
        append_statistics(
            stats_file,
            [
                job_statistics(
                    job,
                    "model",
                    process_dir.name,
                    wall_time=time.monotonic() - submitted,
                )
            ],
        )
        # Keep failed jobs so their logs and results can be inspected with the
        # service-account credentials after the CI run.
        if keep_jobs or not succeeded:
            reason = "requested" if keep_jobs else "failure"
            print(f"  keeping job {job.job_id} ({reason})")
        else:
            try:
                job.delete()
            except Exception as error:  # noqa: BLE001 - cleanup must not mask the result
                print(f"  could not delete job {job.job_id}: {error}")


def usage_examples(process_dir: Path, base_url: str) -> dict[str, str]:
    """The documented example snippet for every client, from ``model.md.j2``.

    The model page is rendered exactly as the documentation publishes it, and
    the code blocks are read from its ``## Usage`` tabs. Testing the rendered
    page rather than rebuilding the snippets here keeps the test tied to what
    users copy, so a template change that breaks an example fails this test.
    """
    page, _ = render_readme(process_dir, base_url, SITE_BASE_URL)
    if "## Usage" not in page:
        raise RuntimeError(
            f"{process_dir.name}: the rendered model page has no Usage section"
        )
    usage = page.split("## Usage", 1)[1].split("\n## ", 1)[0]
    fences = dict(re.findall(r"```(\w+)\n(.*?)```", usage, re.DOTALL))

    examples = {}
    for client, language in CLIENTS.items():
        if language not in fences:
            raise RuntimeError(
                f"{process_dir.name}: the {client} example has no "
                f"'{language}' code block in the Usage section"
            )
        examples[client] = fences[language]
    return examples


R_CLIENT_CREDENTIALS_LOGIN = """\
login(config = list(
  grant_type = "client_credentials",
  client_id = Sys.getenv("OPENEO_AUTH_CLIENT_ID"),
  secret = Sys.getenv("OPENEO_AUTH_CLIENT_SECRET")
))"""


def authenticate_r_snippet(code: str) -> str:
    """Replace the R example's interactive login with client credentials.

    The documented example calls ``login()``, which opens a browser or prints
    a device code and therefore cannot finish in CI. The R client has no
    environment-driven client-credentials mode, so this substitution is the
    only change made to the snippet; every other line runs as documented. If
    the template ever stops containing exactly one bare ``login()``, fail
    instead of silently testing something else.
    """
    adapted, count = re.subn(
        r"(?m)^[ \t]*login\(\)[ \t]*$", R_CLIENT_CREDENTIALS_LOGIN, code
    )
    if count != 1:
        raise RuntimeError(
            "the R example no longer contains exactly one bare login() line; "
            "update authenticate_r_snippet() in scripts/test-models.py"
        )
    return adapted


def run_snippet(
    client: str,
    code: str,
    *,
    connection,
    stats_file: Path | None,
    download_dir: Path,
    timeout_seconds: float,
) -> Path:
    """Run a documented Python or R example and return its NetCDF result."""
    if client == "python":
        interpreter = [sys.executable]
        suffix = ".py"
        # authenticate_oidc() switches to the client-credentials flow when this
        # is set, so the documented Python snippet runs unchanged.
        environment = {**os.environ, "OPENEO_AUTH_METHOD": "client_credentials"}
    elif client == "r":
        rscript = shutil.which("Rscript")
        if rscript is None:
            raise RuntimeError(
                "Rscript not found; install R with the openeo and jsonlite packages"
            )
        interpreter = [rscript, "--vanilla"]
        suffix = ".R"
        environment = os.environ.copy()
        code = authenticate_r_snippet(code)
    else:
        raise ValueError(f"{client!r} is not an interpreter-based client")

    download_dir.mkdir(parents=True, exist_ok=True)
    script = download_dir / f"example{suffix}"
    script.write_text(code, encoding="utf-8")
    print(f"  running {script}")
    # The snippet does not expose the job it creates, so watch the account's
    # untitled jobs around the run to find (and later describe) that job.
    before = list_untitled_job_ids(connection)
    try:
        completed = subprocess.run(
            [*interpreter, str(script)],
            cwd=download_dir,
            env=environment,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(
            f"the {client} example did not finish within "
            f"{timeout_seconds / 60:.0f} minutes"
        ) from None
    finally:
        append_new_job_statistics(connection, before, stats_file, client)
    if completed.stdout:
        print(completed.stdout)
    # The R client reports a failed request (e.g. a 403 from CDSE's firewall)
    # as a message and carries on, so show stderr even when the script exits 0.
    if completed.stderr and completed.returncode == 0:
        print(completed.stderr)
    if completed.returncode != 0:
        raise RuntimeError(
            f"the {client} example exited with {completed.returncode}:\n"
            f"{completed.stderr}"
        )

    # The R batch-job example downloads into a folder of its own.
    results = sorted(
        path
        for path in download_dir.rglob("*")
        if path.is_file() and path.suffix.lower() in {".nc", ".nc4", ".netcdf"}
    )
    if not results:
        raise RuntimeError(
            f"the {client} example produced no NetCDF file in {download_dir}"
        )
    if len(results) > 1:
        raise RuntimeError(
            "the example produced more than one NetCDF file: "
            + ", ".join(path.name for path in results)
        )
    return results[0]


def benchmark_examples(
    process_dir: Path, base_url: str, benchmark_id: str
) -> dict[str, str | list]:
    """The Benchmarks page's usage examples for one model, as published.

    The block is rendered from ``benchmarks/usage.md.j2`` the way
    ``prepare-docs.mjs`` renders it. The Web editor tab has two ``json``
    blocks: the process graph and the ``udf-dependency-archives`` list it tells
    users to set, so ``web`` maps to both, in that order.
    """
    usage = benchmark_classifier.render_usage(process_dir, base_url, benchmark_id=benchmark_id)
    fences = re.findall(r"```(\w+)\n(.*?)```", usage, re.DOTALL)
    examples: dict[str, str | list] = {}
    for client, language in CLIENTS.items():
        blocks = [code for fence, code in fences if fence == language]
        expected = 2 if client == "web" else 1
        if len(blocks) != expected:
            raise RuntimeError(
                f"{process_dir.name}: expected {expected} '{language}' code "
                f"block(s) in the benchmark usage, found {len(blocks)}"
            )
        examples[client] = blocks if client == "web" else blocks[0]
    return examples


def verify_classification(result: Path, benchmark_id: str) -> None:
    """One probability band per benchmark task, with values in [0, 1], or for
    a regression one prediction band per task."""
    bench = benchmark_classifier.load_config(benchmark_id)
    regression = benchmark_classifier.is_regression(bench)
    output = "prediction" if regression else "probability"
    expected = {f"{task['id']}_{output}" for task in bench["tasks"]}
    with xr.open_dataset(result) as dataset:
        bands = {
            name
            for name, variable in dataset.data_vars.items()
            if {"x", "y"} <= set(variable.dims)
        }
        if bands != expected:
            raise RuntimeError(
                f"{result.name}: expected the bands {sorted(expected)}, found {sorted(bands)}"
            )
        for band in sorted(bands):
            values = dataset[band].values
            finite = values[np.isfinite(values)]
            if finite.size == 0:
                raise RuntimeError(f"{result.name}: {band} has no finite values")
            if not regression and (finite.min() < 0 or finite.max() > 1):
                raise RuntimeError(
                    f"{result.name}: {band} is not a probability "
                    f"({finite.min()} to {finite.max()})"
                )
            print(f"  {band}: {finite.size} pixels, {finite.min():.3f} to {finite.max():.3f}")


# The guide section whose examples ``--guide`` tests, and the placeholder its
# second Web editor graph tells users to replace with the first job's signed
# results URL.
GUIDE_PAGE = REPO_ROOT / "guide" / "optimization.md.j2"
GUIDE_SECTION = "## Reduce costs"
GUIDE_RESULTS_URL_PLACEHOLDER = "<results url>"


def guide_examples() -> dict[str, str | list]:
    """The guide's "Reduce costs" examples for every client, as published.

    The section is plain Markdown in a template page, so it is read from the
    source file. The Web editor tab has two ``json`` blocks (the embeddings
    job and the analysis job), so ``web`` maps to both, in that order.
    """
    page = GUIDE_PAGE.read_text(encoding="utf-8")
    if GUIDE_SECTION not in page:
        raise RuntimeError(f"{GUIDE_PAGE.name}: no '{GUIDE_SECTION}' section")
    section = page.split(GUIDE_SECTION, 1)[1].split("\n## ", 1)[0]
    fences = re.findall(r"```(\w+)\n(.*?)```", section, re.DOTALL)
    examples: dict[str, str | list] = {}
    for client, language in CLIENTS.items():
        blocks = [code for fence, code in fences if fence == language]
        expected = 2 if client == "web" else 1
        if len(blocks) != expected:
            raise RuntimeError(
                f"{GUIDE_PAGE.name}: expected {expected} '{language}' code "
                f"block(s) in '{GUIDE_SECTION}', found {len(blocks)}"
            )
        examples[client] = blocks if client == "web" else blocks[0]
    if GUIDE_RESULTS_URL_PLACEHOLDER not in examples["web"][1]:
        raise RuntimeError(
            f"{GUIDE_PAGE.name}: the second Web editor graph has no "
            f"'{GUIDE_RESULTS_URL_PLACEHOLDER}' to replace"
        )
    return examples


def verify_analysis(result: Path) -> None:
    """A NetCDF result with a spatial variable holding finite values."""
    with xr.open_dataset(result) as dataset:
        print(f"  result: {result} dims={dict(dataset.sizes)}")
        for name, variable in dataset.data_vars.items():
            if variable.dtype.kind not in "fiu":
                continue
            if sum(dim in variable.dims for dim in SPATIAL_DIMENSIONS) < 2:
                continue
            if np.isfinite(np.asarray(variable.values)).any():
                print(f"  verified {name} in {result}")
                return
    raise RuntimeError(f"{result.name}: no spatial variable with finite values")


def run_guide_web_job(
    connection,
    graph: dict,
    label: str,
    *,
    timeout_seconds: float,
    poll_interval: float,
    stats_file: Path | None,
):
    """Create, run and describe one of the guide's Web editor jobs."""
    job = connection.create_job(
        graph,
        title=f"ci_guide_web_{label}",
        description=f"Test of the guide's Reduce costs Web editor example ({label})",
    )
    print(f"  created {label} job {job.job_id}")
    submitted = time.monotonic()
    try:
        wait_for_job(job, timeout_seconds, poll_interval)
    finally:
        append_statistics(
            stats_file,
            [job_statistics(job, "guide", f"web_{label}", wall_time=time.monotonic() - submitted)],
        )
    return job


def test_guide(
    connection,
    client: str,
    *,
    timeout_seconds: float,
    poll_interval: float,
    download_dir: Path,
    keep_jobs: bool,
    download_attempts: int = 4,
    stats_file: Path | None = None,
) -> Path:
    """Run one client's "Reduce costs" example and verify the analysis."""
    code = guide_examples()[client]
    if client != "web":
        result = run_snippet(
            client,
            code,
            connection=connection,
            stats_file=stats_file,
            download_dir=download_dir,
            timeout_seconds=timeout_seconds,
        )
        verify_analysis(result)
        return result

    jobs = []
    succeeded = False
    try:
        embeddings = run_guide_web_job(
            connection,
            json.loads(code[0]),
            "embeddings",
            timeout_seconds=timeout_seconds,
            poll_interval=poll_interval,
            stats_file=stats_file,
        )
        jobs.append(embeddings)
        canonical = [
            link["href"]
            for link in embeddings.get_results().get_metadata().get("links", [])
            if link.get("rel") == "canonical"
        ]
        if not canonical:
            raise RuntimeError(f"job {embeddings.job_id} has no signed results URL")
        analysis_graph = json.loads(
            code[1].replace(GUIDE_RESULTS_URL_PLACEHOLDER, canonical[0])
        )
        analysis = run_guide_web_job(
            connection,
            analysis_graph,
            "analysis",
            timeout_seconds=timeout_seconds,
            poll_interval=poll_interval,
            stats_file=stats_file,
        )
        jobs.append(analysis)
        download_dir.mkdir(parents=True, exist_ok=True)
        files = download_results(analysis, download_dir, attempts=download_attempts)
        netcdf = [path for path in files if path.suffix.lower() in {".nc", ".nc4"}]
        if len(netcdf) != 1:
            raise RuntimeError(f"expected one NetCDF result, got {files}")
        verify_analysis(netcdf[0])
        succeeded = True
        return netcdf[0]
    finally:
        for job in jobs:
            if keep_jobs or not succeeded:
                reason = "requested" if keep_jobs else "failure"
                print(f"  keeping job {job.job_id} ({reason})")
                continue
            try:
                job.delete()
            except Exception as error:  # noqa: BLE001 - cleanup must not mask the result
                print(f"  could not delete job {job.job_id}: {error}")


def test_client(
    connection,
    process_dir: Path,
    client: str,
    *,
    base_url: str,
    timeout_seconds: float,
    poll_interval: float,
    download_dir: Path,
    keep_jobs: bool,
    download_attempts: int = 4,
    stats_file: Path | None = None,
    benchmark: str | None = None,
) -> Path:
    """Run one client's documented example and verify its result.

    With ``benchmark`` (a benchmark id) the example is that benchmark page's
    classification of the model's embeddings instead of the model page's
    embeddings.
    """
    config = json.loads((process_dir / "config.json").read_text(encoding="utf-8"))
    if benchmark:
        code = benchmark_examples(process_dir, base_url, benchmark)[client]
    else:
        code = usage_examples(process_dir, base_url)[client]

    def verify(result: Path) -> None:
        if benchmark:
            verify_classification(result, benchmark)
        else:
            verify_dataset(result, config)

    if client != "web":
        result = run_snippet(
            client,
            code,
            connection=connection,
            stats_file=stats_file,
            download_dir=download_dir,
            timeout_seconds=timeout_seconds,
        )
        verify(result)
        return result

    # The Web editor POSTs its process-graph JSON as a job. The node's
    # ``namespace`` URL is resolved by the back-end through the
    # remote-process-definition extension. The benchmark example also tells
    # users to set python-memory (as the Python tab passes it) and
    # udf-dependency-archives in the job's advanced parameters.
    if benchmark:
        graph = json.loads(code[0])
        python_tab = benchmark_examples(process_dir, base_url, benchmark)["python"]
        job_options = {
            "python-memory": re.search(r'"python-memory": "(\w+)"', python_tab).group(1),
            "udf-dependency-archives": json.loads(code[1]),
        }
        kind = "benchmark"
    else:
        graph = json.loads(code)
        job_options = None
        kind = "client"
    job = connection.create_job(
        graph,
        title=f"ci_{kind}_web_{process_dir.name}",
        description=(
            f"Test of the documented Web editor {kind} example for {process_dir.name}"
        ),
        job_options=job_options,
    )
    print(f"  created job {job.job_id}")
    submitted = time.monotonic()
    succeeded = False
    try:
        wait_for_job(job, timeout_seconds, poll_interval)
        if benchmark:
            download_dir.mkdir(parents=True, exist_ok=True)
            files = download_results(job, download_dir, attempts=download_attempts)
            netcdf = [path for path in files if path.suffix.lower() in {".nc", ".nc4"}]
            if len(netcdf) != 1:
                raise RuntimeError(f"expected one NetCDF result, got {files}")
            result = netcdf[0]
            verify(result)
        else:
            result = download_and_verify(
                job, download_dir, config, download_attempts=download_attempts
            )
        succeeded = True
        return result
    finally:
        append_statistics(
            stats_file,
            [
                job_statistics(
                    job,
                    kind,
                    client,
                    wall_time=time.monotonic() - submitted,
                )
            ],
        )
        if keep_jobs or not succeeded:
            reason = "requested" if keep_jobs else "failure"
            print(f"  keeping job {job.job_id} ({reason})")
        else:
            try:
                job.delete()
            except Exception as error:  # noqa: BLE001 - cleanup must not mask the result
                print(f"  could not delete job {job.job_id}: {error}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--backend",
        default=os.environ.get("OPENEO_BACKEND", DEFAULT_BACKEND),
        help=f"openEO back-end URL (default: {DEFAULT_BACKEND})",
    )
    parser.add_argument(
        "--base-url",
        default=DEFAULT_BASE_URL,
        help=(
            "public URL of the rendered runtime archive and usage examples; "
            "must be reachable by the back-end and client (default: "
            f"{DEFAULT_BASE_URL})"
        ),
    )
    parser.add_argument(
        "--version",
        default=os.environ.get("GITHUB_REF_NAME", "main"),
        help="version label rendered into the graph (default: GITHUB_REF_NAME or main)",
    )
    parser.add_argument(
        "--model",
        action="append",
        dest="models",
        metavar="NAME",
        help="test only this model directory; may be repeated",
    )
    parser.add_argument(
        "--client",
        action="append",
        dest="clients",
        choices=sorted(CLIENTS),
        metavar="CLIENT",
        help=(
            "test the documented example of this client instead of the inline "
            "graph; may be repeated ("
            + ", ".join(sorted(CLIENTS))
            + ")"
        ),
    )
    parser.add_argument(
        "--benchmark",
        action="store_true",
        help=(
            "with --client: test the Benchmarks page's usage examples (the "
            "model's embeddings classified by the benchmark's classifier) of "
            "every benchmark, or of those named with --benchmark-id"
        ),
    )
    parser.add_argument(
        "--benchmark-id",
        action="append",
        dest="benchmark_ids",
        metavar="ID",
        help="with --benchmark: test only this benchmark; may be repeated",
    )
    parser.add_argument(
        "--guide",
        action="store_true",
        help=(
            "with --client: test the guide's Reduce costs examples (embeddings "
            "saved by one job, analysed by a second one) instead of a model's"
        ),
    )
    parser.add_argument(
        "--timeout-minutes",
        type=float,
        default=120,
        help="time to wait for one batch job (default: 120)",
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=30,
        help="seconds between job status polls (default: 30)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        help="keep downloaded results here instead of a temporary directory",
    )
    parser.add_argument(
        "--download-retries",
        type=int,
        default=4,
        help="attempts to download a job result before giving up (default: 4)",
    )
    parser.add_argument(
        "--keep-jobs",
        action="store_true",
        help="do not delete the CDSE jobs after the test",
    )
    parser.add_argument(
        "--stats-file",
        type=Path,
        help=(
            "append one CSV row per CDSE job with its time, credits, CPU and "
            "memory usage; the file is created if it does not exist"
        ),
    )
    args = parser.parse_args()
    if args.benchmark and not args.clients:
        parser.error("--benchmark tests documented examples; pass at least one --client")
    if args.guide and not args.clients:
        parser.error("--guide tests documented examples; pass at least one --client")
    if args.guide and (args.benchmark or args.models):
        parser.error("--guide tests the guide's examples; drop --benchmark and --model")

    models = discover_models(REPO_ROOT, args.models)
    connection = connect(args.backend)
    timeout_seconds = args.timeout_minutes * 60

    download_root = args.output_dir or Path(tempfile.mkdtemp(prefix="fair-geo-fm-test-"))
    download_root.mkdir(parents=True, exist_ok=True)

    failures = []
    tested = 0

    def run(label, function):
        nonlocal tested
        print(f"[{label}]")
        started = time.monotonic()
        tested += 1
        try:
            result = function()
            elapsed = time.monotonic() - started
            print(f"[{label}] ok after {elapsed:.1f}s: {result}")
        except Exception as error:  # noqa: BLE001 - run all, report at the end
            elapsed = time.monotonic() - started
            print(
                f"[{label}] FAILED after {elapsed:.1f}s: {error}",
                file=sys.stderr,
            )
            traceback.print_exc()
            failures.append(label)

    # Without --benchmark, one pass over the model page's examples (None).
    benchmarks: list[str | None] = [None]
    if args.benchmark:
        benchmarks = args.benchmark_ids or benchmark_classifier.benchmark_ids()

    # The guide's examples name their model themselves, so they run once per
    # client instead of once per model.
    if args.guide:
        models = []
        for client in args.clients:
            run(
                f"guide/{client}",
                lambda client=client: test_guide(
                    connection,
                    client,
                    timeout_seconds=timeout_seconds,
                    poll_interval=args.poll_interval,
                    download_dir=download_root / "guide" / client,
                    keep_jobs=args.keep_jobs,
                    download_attempts=args.download_retries,
                    stats_file=args.stats_file,
                ),
            )

    for process_dir in models:
        if args.clients:
            for client, benchmark in itertools.product(args.clients, benchmarks):
                if benchmark and process_dir.name in benchmark_classifier.load_config(
                    benchmark
                ).get("skip_models", {}):
                    print(f"{process_dir.name}: skipped on benchmark {benchmark}")
                    continue
                label = f"{process_dir.name}/{client}"
                if benchmark:
                    label = f"{process_dir.name}/benchmark/{benchmark}/{client}"
                run(
                    label,
                    lambda process_dir=process_dir, client=client, benchmark=benchmark: test_client(
                        connection,
                        process_dir,
                        client,
                        base_url=args.base_url,
                        timeout_seconds=timeout_seconds,
                        poll_interval=args.poll_interval,
                        download_dir=(
                            download_root / process_dir.name / (benchmark or "") / client
                        ),
                        keep_jobs=args.keep_jobs,
                        download_attempts=args.download_retries,
                        stats_file=args.stats_file,
                        benchmark=benchmark,
                    ),
                )
        else:
            run(
                process_dir.name,
                lambda process_dir=process_dir: test_model(
                    connection,
                    process_dir,
                    base_url=args.base_url,
                    version=args.version,
                    timeout_seconds=timeout_seconds,
                    poll_interval=args.poll_interval,
                    download_dir=download_root / process_dir.name,
                    keep_jobs=args.keep_jobs,
                    download_attempts=args.download_retries,
                    stats_file=args.stats_file,
                ),
            )

    if failures:
        raise SystemExit(f"model smoke test failed for: {', '.join(failures)}")
    print(f"all {tested} documented example(s) passed")


if __name__ == "__main__":
    main()
