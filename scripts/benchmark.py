#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "geopandas",
#     "jinja2",
#     "netcdf4",
#     "numpy",
#     "openeo>=0.42.0",
#     "pyogrio",
#     "pyproj",
#     "rasterio",
#     "requests",
#     "scikit-learn",
#     "scipy",
#     "xarray",
# ]
# ///
"""Benchmark every model's embeddings, with the whole modelling in openEO.

The area, year and tasks are described by ``benchmarks/<id>/config.json`` and
the labeled parcels (with their crop codes) in ``benchmarks/<id>/labels.geojson`` (see
``scripts/build-benchmark-labels.py``). A benchmark's ``type`` says what its
tasks are: in a ``binary_classification`` every task is a binary split of
those parcels by a label value (e.g. a crop code), in a ``regression`` every
task estimates a numeric target per parcel (e.g. building height).

For every source this script submits one CDSE batch job that does all of the
modelling:

1. the model's published process graph, rendered exactly as ``test-models.py``
   renders it, with the benchmark's area and year (or, for the Sentinel-2
   baseline, quarterly median reflectances as 40 bands);
2. the benchmark's classifier process (``benchmarks/process_graph.json.j2``,
   the one the Benchmarks page publishes, rendered with ``evaluate`` set):
   ``resample_spatial`` to the benchmark's UTM grid, then
   ``apply_neighborhood`` with the classifier UDF ``benchmarks/udf.py`` over
   one window covering the whole area. The UDF runs scikit-learn from the
   ``py311-sklearn`` runtime archive: it averages the embedding per parcel,
   cross-validates a logistic (classification) or ridge (regression)
   regression over spatial blocks ``label_draws`` times (each time training
   on ``train_fraction`` of every fold's training parcels, drawn per class or
   per quantile bin of the target) and fits a final model on all parcels;
3. ``save_result`` of the probability (or prediction) map and of one band per
   draw with each parcel's out-of-fold prediction.

The job options are the model's, plus the classifier's runtime archive, as
the published usage examples pass them (see ``scripts/benchmark_classifier.py``).

All jobs run in parallel. This script then reads the out-of-fold bands at the
parcels and computes, per task, the mean and standard deviation over the
draws of: for a classification (positive class = the task's
``positive_class``), accuracy, sensitivity (recall of the positive class),
specificity (recall of the negative class), balanced accuracy and ROC AUC;
for a regression, RMSE, R², Spearman's ρ and Pearson's r. All sources are
scored on the same parcels. ``results.json`` also records the credits, CPU, memory,
processing time and wall time each CDSE job used.

The CDSE jobs of the last ``--keep-runs`` runs (default 3) of every source on
the benchmark stay on the account, titled ``ci_benchmark_<benchmark>_<source>``,
so their full metadata (e.g. ``usage.max_executor_memory`` and
``usage.memory_requested``, which ``results.json`` does not record) and logs
stay available for later analyses. After the jobs of a run are done, older
jobs with those titles are deleted.

Authentication works as in ``test-models.py`` (OIDC client credentials):

    OPENEO_AUTH_CLIENT_ID
    OPENEO_AUTH_CLIENT_SECRET
    OPENEO_AUTH_PROVIDER_ID   (optional)

Usage:
    OPENEO_AUTH_CLIENT_ID=... OPENEO_AUTH_CLIENT_SECRET=... \\
        uv run scripts/benchmark.py --benchmark grasslands_nl \\
        --output-dir benchmark-output/grasslands_nl

    # Only some models (the baseline always runs unless --no-baseline)
    uv run scripts/benchmark.py --benchmark rotterdam_buildings_regression \\
        --model alphaearth --model tessera_v1

    # Re-evaluate rasters downloaded by an earlier run without using credits
    uv run scripts/benchmark.py --benchmark grasslands_nl \\
        --output-dir benchmark-output/grasslands_nl --reuse
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
import traceback
import warnings
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio.features
import requests
import scipy.sparse
import xarray as xr
from affine import Affine
from benchmark_classifier import (
    attach,
    is_regression,
    load_benchmark,
    merge_job_options,
    spatial_blocks,
    task_labels,
)
from benchmark_classifier import render as render_classifier
from cdse import (
    BASELINE_ID,
    BASELINE_NAME,
    DEFAULT_BACKEND,
    TERMINAL_STATUSES,
    connect,
    download_results,
    job_statistics,
    load_masked_sentinel2,
    wait_for_job,
)
from model_config import discover_models, model_config, parameter_values
from process_graphs import git_commit, render, substitute_parameters
from urls import DEFAULT_BASE_URL
from pyproj import CRS
from scipy.stats import pearsonr, spearmanr
from sklearn.metrics import r2_score, roc_auc_score

REPO_ROOT = Path(__file__).resolve().parent.parent

warnings.filterwarnings("ignore", category=FutureWarning, module="sklearn")


BASELINE_BANDS = ["B02", "B03", "B04", "B05", "B06", "B07", "B08", "B8A", "B11", "B12"]
CLASSIFICATION_METRICS = ["accuracy", "sensitivity", "specificity", "balanced_accuracy", "roc_auc"]
REGRESSION_METRICS = ["rmse", "r2", "spearman", "pearson"]


@dataclass
class Source:
    """One feature source: a model directory or the Sentinel-2 baseline."""

    id: str
    name: str
    kind: str  # "model" or "baseline"
    process_dir: Path | None = None
    config: dict = field(default_factory=dict)


@dataclass
class Outcome:
    source: Source
    raster: Path | None = None
    statistics: dict = field(default_factory=dict)
    error: str = ""
    # The raster comes from an earlier run (--reuse), not from a job of this one.
    reused: bool = False


def discover_sources(selected: list[str] | None, baseline: bool) -> list[Source]:
    sources = []
    for process_dir in discover_models(REPO_ROOT, selected):
        config = model_config(process_dir)
        sources.append(
            Source(process_dir.name, config["name"], "model", process_dir, config)
        )
    if baseline:
        sources.append(Source(BASELINE_ID, BASELINE_NAME, "baseline"))
    return sources


def model_parameters(config: dict, bench: dict) -> dict:
    """The documented example values, with the benchmark area and year."""
    values = parameter_values(config)
    values["spatial_extent"] = bench["spatial_extent"]
    values["temporal_extent"] = bench["temporal_extent"]
    if "projection" in values:
        values["projection"] = bench["projection"]
    return values


def wait_for_archives(source: Source, options: dict, attempts: int = 8, delay: float = 30) -> None:
    """Fail before submitting when a runtime or model archive is not published.

    CDSE downloads the ``udf-dependency-archives`` when the job starts, so a
    missing archive fails the job only after it was queued (and billed). The
    staging site is briefly published without them while _site.yml
    redeploys, so retry for a few minutes before giving up.
    """
    urls = [url.split("#", 1)[0] for url in options.get("udf-dependency-archives", [])]
    for url in urls:
        for attempt in range(1, attempts + 1):
            try:
                response = requests.head(url, allow_redirects=True, timeout=30)
                problem = None if response.ok else f"HTTP {response.status_code}"
            except requests.RequestException as error:
                problem = str(error)
            if problem is None:
                break
            if attempt == attempts:
                raise RuntimeError(
                    f"{url} is not available ({problem}); is the staging site "
                    "published with its runtime and model archives?"
                )
            print(f"[{source.id}] {url} not available ({problem}); retrying in {delay:.0f}s")
            time.sleep(delay)


def embedding_graph(source: Source, bench: dict, args) -> tuple[dict, dict | None]:
    """A model's published process graph with the benchmark's parameters, as a
    flat graph ending in its ``save_result``, and the graph's job options."""
    _text, graph, _url, _archive = render(source.process_dir, args.base_url, version=args.version)
    flat = substitute_parameters(
        graph["process_graph"], model_parameters(source.config, bench)
    )
    return flat, graph.get("default_job_options")


def baseline_cube(connection, bench: dict):
    """Quarterly cloud-masked median reflectances on the benchmark's 10 m UTM
    grid, one band per band and quarter (40 bands, no time dimension). Building
    it needs no login, so the graph can be inspected with ``cube.to_json()``."""
    cube = load_masked_sentinel2(
        connection, bench["spatial_extent"], bench["temporal_extent"], BASELINE_BANDS
    )
    year = int(bench["temporal_extent"][0][:4])
    quarters = [
        [f"{year}-01-01", f"{year}-04-01"],
        [f"{year}-04-01", f"{year}-07-01"],
        [f"{year}-07-01", f"{year}-10-01"],
        [f"{year}-10-01", f"{year + 1}-01-01"],
    ]
    merged = None
    for number, quarter in enumerate(quarters, start=1):
        composite = (
            cube.filter_temporal(quarter)
            .reduce_dimension(dimension="t", reducer="median")
            .rename_labels("bands", [f"{band}_q{number}" for band in BASELINE_BANDS])
        )
        merged = composite if merged is None else merged.merge_cubes(composite)
    return merged.resample_spatial(resolution=10, projection=bench["projection"])


def classification_job(connection, source: Source, bench: dict, classifier: dict, args):
    """The whole modelling for one source as one openEO graph: embeddings (or
    the baseline composites), then the benchmark's classifier process (rendered
    with ``evaluate``), saved as NetCDF. The job options are those a user of the
    published processes passes (see ``benchmarks/usage.md.j2``)."""
    if source.kind == "model":
        flat, options = embedding_graph(source, bench, args)
    else:
        flat = baseline_cube(connection, bench).save_result(format="NetCDF").flat_graph()
        options = None
    flat = attach(flat, classifier, save={"format": "NetCDF"})
    options = merge_job_options(options, classifier["default_job_options"])
    return connection.datacube_from_flat_graph(flat), options


def job_title(bench: dict, source_id: str) -> str:
    """The title of a source's CDSE job on a benchmark; ``prune_jobs`` keeps
    the newest jobs per title."""
    return f"ci_benchmark_{bench['id']}_{source_id}"


def prune_jobs(connection, titles: set[str], keep: int) -> None:
    """Delete all but the ``keep`` newest jobs of each title.

    Only jobs in a terminal state are deleted, and only jobs with one of
    ``titles``: other benchmarks and the model tests share the account.
    Failures are reported but never fail the benchmark.
    """
    try:
        jobs = connection.list_jobs(limit=1000)
    except Exception as error:  # noqa: BLE001 - housekeeping must not fail the run
        print(f"could not list jobs to prune: {error}")
        return
    by_title: dict[str, list[dict]] = {}
    for job in jobs:
        if job.get("title") in titles:
            by_title.setdefault(job["title"], []).append(job)
    for title, group in sorted(by_title.items()):
        group.sort(key=lambda job: job.get("created") or "", reverse=True)
        for job in group[keep:]:
            if job.get("status") not in TERMINAL_STATUSES:
                continue
            try:
                connection.job(job["id"]).delete()
                print(f"deleted job {job['id']} ({title}, created {job.get('created')})")
            except Exception as error:  # noqa: BLE001
                print(f"could not delete job {job['id']}: {error}")


def create_job(connection, source: Source, bench: dict, classifier: dict, args):
    cube, options = classification_job(connection, source, bench, classifier, args)
    wait_for_archives(source, options)
    return cube.create_job(
        title=job_title(bench, source.id),
        description=f"Benchmark of {source.id} on {bench['id']}",
        job_options=options,
    )


def run_source(source: Source, bench: dict, classifier: dict, args) -> Outcome:
    """Run one CDSE job and download its NetCDF result."""
    outcome = Outcome(source)
    raster = args.output_dir / f"{source.id}.nc"
    # The CDSE statistics of the job that made the raster, kept next to it so
    # a reused raster still reports what it cost.
    statistics = args.output_dir / f"{source.id}.stats.json"
    if args.reuse and raster.is_file():
        print(f"[{source.id}] reusing {raster}")
        outcome.raster = raster
        outcome.reused = True
        if statistics.is_file():
            outcome.statistics = json.loads(statistics.read_text(encoding="utf-8"))
        return outcome

    job = None
    submitted = time.monotonic()
    try:
        connection = connect(args.backend)
        job = create_job(connection, source, bench, classifier, args)
        print(f"[{source.id}] created job {job.job_id}")
        wait_for_job(job, args.timeout_minutes * 60, args.poll_interval)
        download_dir = args.output_dir / "downloads" / source.id
        download_dir.mkdir(parents=True, exist_ok=True)
        files = download_results(job, download_dir)
        netcdf = [path for path in files if path.suffix.lower() in {".nc", ".nc4"}]
        if len(netcdf) != 1:
            raise RuntimeError(f"expected one NetCDF result, got {files}")
        netcdf[0].replace(raster)
        outcome.raster = raster
        print(f"[{source.id}] downloaded {raster} after {time.monotonic() - submitted:.0f}s")
    except Exception as error:  # noqa: BLE001 - report per source, run the rest
        outcome.error = f"{type(error).__name__}: {error}"
        print(f"[{source.id}] FAILED: {outcome.error}", file=sys.stderr)
        traceback.print_exc()
    finally:
        if job is not None:
            outcome.statistics = job_statistics(
                job, "benchmark", source.id, wall_time=time.monotonic() - submitted
            )
            if outcome.raster:
                statistics.write_text(json.dumps(outcome.statistics, indent=2) + "\n", encoding="utf-8")
    return outcome


# --- Rasters to parcel features -------------------------------------------


def dataset_crs(dataset: xr.Dataset) -> CRS:
    """CRS of a CDSE NetCDF result (CF grid mapping or GDAL attributes)."""
    candidates = [dataset[name] for name in [*dataset.coords, *dataset.data_vars]]
    for variable in candidates:
        for key in ("crs_wkt", "spatial_ref"):
            if key in variable.attrs:
                return CRS.from_wkt(variable.attrs[key])
    for variable in dataset.data_vars.values():
        mapping = variable.attrs.get("grid_mapping")
        if mapping and mapping in dataset.variables:
            return CRS.from_cf(dataset[mapping].attrs)
    if {"lon", "lat"} <= set(dataset.dims):
        return CRS.from_epsg(4326)
    raise RuntimeError(f"cannot determine the CRS; variables={list(dataset.variables)}")


def raster_features(path: Path) -> tuple[np.ndarray, Affine, CRS, list[str]]:
    """Read a result as ``[feature, y, x]`` with its transform and CRS.

    CDSE writes one data variable per band with ``t``/``y``/``x`` dimensions
    (or a ``bands`` dimension). Every band and time step becomes one feature,
    so the baseline's four quarters give 4 x 10 features and an annual
    embedding gives one feature per embedding dimension.
    """
    with xr.open_dataset(path) as dataset:
        x_name = "x" if "x" in dataset.dims else "lon"
        y_name = "y" if "y" in dataset.dims else "lat"
        crs = dataset_crs(dataset)
        x = dataset[x_name].values
        y = dataset[y_name].values

        layers, names = [], []
        for name, variable in dataset.data_vars.items():
            if variable.dtype.kind not in "fiu":
                continue
            if not {x_name, y_name} <= set(variable.dims):
                continue
            variable = variable.astype("float32")
            extra = [dim for dim in variable.dims if dim not in (x_name, y_name)]
            stacked = variable.transpose(*extra, y_name, x_name)
            if extra:
                stacked = stacked.stack(feature=extra)
                for index in range(stacked.sizes["feature"]):
                    layers.append(stacked.isel(feature=index).values)
                    names.append(f"{name}_{index}")
            else:
                layers.append(stacked.values)
                names.append(str(name))
        if not layers:
            raise RuntimeError(f"{path}: no raster variables found")

    data = np.stack(layers)
    if len(x) < 2 or len(y) < 2:
        raise RuntimeError(f"{path}: raster is too small ({len(y)} x {len(x)})")
    if y[1] > y[0]:
        data = data[:, ::-1, :]
        y = y[::-1]
    dx = float(x[1] - x[0])
    dy = float(y[0] - y[1])
    transform = Affine(dx, 0.0, float(x[0]) - dx / 2, 0.0, -dy, float(y[0]) + dy / 2)
    return data, transform, crs, names


def parcel_features(raster: Path, parcels: gpd.GeoDataFrame) -> pd.DataFrame:
    """Mean of each feature over the pixels whose centers lie in a parcel.

    A parcel too small to contain a pixel center (e.g. on a 30 m grid) takes
    the pixel under its representative point instead.
    """
    data, transform, crs, names = raster_features(raster)
    bands, height, width = data.shape
    geometries = parcels.to_crs(crs).geometry
    ids = rasterio.features.rasterize(
        ((geometry, index + 1) for index, geometry in enumerate(geometries)),
        out_shape=(height, width),
        transform=transform,
        fill=0,
        dtype="int32",
    )

    count = len(parcels)
    rows = ids.ravel()
    pixels = np.flatnonzero(rows)
    rows = rows[pixels] - 1
    values = data.reshape(bands, -1)[:, pixels].T  # pixels x features
    finite = np.isfinite(values)
    membership = scipy.sparse.csr_matrix(
        (np.ones(len(pixels)), (rows, np.arange(len(pixels)))), shape=(count, len(pixels))
    )
    sums = membership @ np.where(finite, values, 0.0)
    counts = membership @ finite.astype(np.float64)
    with np.errstate(invalid="ignore", divide="ignore"):
        means = np.where(counts > 0, sums / counts, np.nan)

    empty = np.flatnonzero(np.bincount(rows, minlength=count) == 0)
    if len(empty):
        inverse = ~transform
        for index in empty:
            point = geometries.iloc[index].representative_point()
            column, row = inverse * (point.x, point.y)
            row, column = int(np.floor(row)), int(np.floor(column))
            if 0 <= row < height and 0 <= column < width:
                means[index] = data[:, row, column]

    return pd.DataFrame(means, index=parcels["parcel_id"], columns=names)


# --- Classifier and metrics ------------------------------------------------


def scores(y: np.ndarray, probability: np.ndarray) -> dict[str, float]:
    predicted = probability >= 0.5
    positive = y == 1
    negative = ~positive
    sensitivity = float(np.mean(predicted[positive])) if positive.any() else np.nan
    specificity = float(np.mean(~predicted[negative])) if negative.any() else np.nan
    auc = (
        float(roc_auc_score(y, probability))
        if positive.any() and negative.any()
        else np.nan
    )
    return {
        "accuracy": float(np.mean(predicted == positive)),
        "sensitivity": sensitivity,
        "specificity": specificity,
        "balanced_accuracy": (sensitivity + specificity) / 2,
        "roc_auc": auc,
    }


def regression_scores(y: np.ndarray, prediction: np.ndarray) -> dict[str, float]:
    """RMSE (in the target's unit), R² and the rank and linear correlation of
    the predictions with the targets."""
    constant = np.ptp(prediction) == 0 or np.ptp(y) == 0
    return {
        "rmse": float(np.sqrt(np.mean((prediction - y) ** 2))),
        "r2": float(r2_score(y, prediction)),
        "spearman": np.nan if constant else float(spearmanr(y, prediction).statistic),
        "pearson": np.nan if constant else float(pearsonr(y, prediction).statistic),
    }


def finite_or_null(value):
    """``value`` with every NaN or infinite float replaced by ``None``.

    A metric is undefined for some samples (ROC AUC with one class, a
    correlation with a constant prediction); ``json.dumps`` would write it as
    ``NaN``, which is not JSON, and the documentation site skips such a file.
    """
    if isinstance(value, dict):
        return {key: finite_or_null(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [finite_or_null(item) for item in value]
    if isinstance(value, (float, np.floating)):
        return float(value) if np.isfinite(value) else None
    return value


def oof_metrics(oof: pd.DataFrame, y: np.ndarray, regression: bool = False) -> dict:
    """Mean and standard deviation of every metric over the label draws.

    ``oof`` holds one column per draw with each parcel's out-of-fold
    prediction (the probability of the positive class, or the target), as the
    UDF wrote it in openEO. Draw ``d`` used the same training parcels for
    every source, so the sources stay comparable.
    """
    score, names = (
        (regression_scores, REGRESSION_METRICS)
        if regression
        else (scores, CLASSIFICATION_METRICS)
    )
    per_draw = [score(y, oof[column].to_numpy()) for column in oof.columns]
    return {
        "metrics": {
            name: round(float(np.nanmean([s[name] for s in per_draw])), 4)
            for name in names
        },
        "sd": {
            name: round(float(np.nanstd([s[name] for s in per_draw])), 4)
            for name in names
        },
        "draws": len(per_draw),
    }


def oof_columns(table: pd.DataFrame, task_id: str) -> pd.DataFrame:
    """The out-of-fold bands of one task (``<task>_oof_<draw>``), by draw."""
    columns = sorted(
        column for column in table.columns if column.startswith(f"{task_id}_oof_")
    )
    if not columns:
        raise RuntimeError(f"no out-of-fold bands for task {task_id!r} in {list(table.columns)[:5]}")
    return table[columns]


# --- Run -------------------------------------------------------------------




def run_metadata(args, bench: dict) -> dict:
    now = datetime.now(UTC).replace(microsecond=0)
    safe_version = "".join(c if c.isalnum() or c in "._-" else "-" for c in args.version)
    run_url = ""
    if os.environ.get("GITHUB_RUN_ID"):
        run_url = (
            f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/"
            f"{os.environ.get('GITHUB_REPOSITORY', '')}/actions/runs/"
            f"{os.environ['GITHUB_RUN_ID']}"
        )
    # A run started by a published release (_benchmark.yml called from
    # full.yml, where GITHUB_EVENT_NAME is the caller's "release")
    # appears on that release's documentation pages; every other run is a
    # manual development run, shown on main only (scripts/prepare-docs.mjs).
    trigger = "release" if os.environ.get("GITHUB_EVENT_NAME") == "release" else "manual"
    return {
        # The benchmark id keeps runs of several benchmarks in one workflow
        # run apart on the benchmark-results branch.
        "id": f"{now:%Y%m%dT%H%M%SZ}_{safe_version}_{bench['id']}",
        "date": now.isoformat().replace("+00:00", "Z"),
        "trigger": trigger,
        "ref": args.version,
        "commit": git_commit(),
        "run_url": run_url,
        "backend": args.backend,
    }


def number(value):
    if value in ("", None):
        return None
    try:
        return round(float(value), 3)
    except (TypeError, ValueError):
        return None


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--backend",
        default=os.environ.get("OPENEO_BACKEND", DEFAULT_BACKEND),
        help=f"openEO back-end URL (default: {DEFAULT_BACKEND})",
    )
    parser.add_argument(
        "--base-url",
        default=DEFAULT_BASE_URL,
        help=f"public URL of the runtime and model archives (default: {DEFAULT_BASE_URL})",
    )
    parser.add_argument(
        "--version",
        default=os.environ.get("GITHUB_REF_NAME", "main"),
        help="version label of the benchmarked ref (default: GITHUB_REF_NAME or main)",
    )
    parser.add_argument(
        "--benchmark",
        metavar="ID",
        help="benchmark to run, a directory of benchmarks/ (default: the only one)",
    )
    parser.add_argument(
        "--model",
        action="append",
        dest="models",
        metavar="NAME",
        help="benchmark only this model directory; may be repeated",
    )
    parser.add_argument(
        "--no-baseline", action="store_true", help="skip the Sentinel-2 baseline"
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        help="directory for rasters, features and results.json (default: a temporary directory)",
    )
    parser.add_argument(
        "--reuse",
        action="store_true",
        help="use <output-dir>/<source>.nc from an earlier run instead of starting a job",
    )
    parser.add_argument(
        "--timeout-minutes",
        type=float,
        default=30,
        help="time to wait for one batch job (default: 30)",
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=20,
        help="seconds between job status polls (default: 20)",
    )
    parser.add_argument(
        "--stagger-seconds",
        type=float,
        default=5,
        help="pause between job submissions to avoid rate limiting (default: 5)",
    )
    parser.add_argument(
        "--keep-runs",
        type=int,
        default=3,
        help="CDSE jobs to keep per source on this benchmark, the newest; "
        "older ones are deleted after the run (default: 3)",
    )
    parser.add_argument(
        "--keep-jobs", action="store_true", help="do not delete any CDSE jobs"
    )
    args = parser.parse_args()
    args.output_dir = args.output_dir or Path(tempfile.mkdtemp(prefix="fair-geo-fm-benchmark-"))
    args.output_dir = args.output_dir.resolve()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    return args


def run_jobs(
    sources: list[Source], bench: dict, classifier: dict, args, needs_jobs: bool
) -> list[Outcome]:
    """Every source's outcome; the jobs run in parallel, their submissions
    staggered to avoid rate limiting."""
    with ThreadPoolExecutor(max_workers=len(sources)) as pool:
        futures = []
        for source in sources:
            futures.append(pool.submit(run_source, source, bench, classifier, args))
            if needs_jobs:
                time.sleep(args.stagger_seconds)
        outcomes = [future.result() for future in futures]
    return outcomes


def prune_benchmark_jobs(bench: dict, args) -> None:
    """Delete all but the newest ``--keep-runs`` jobs of every source on this
    benchmark, not only of the sources of this run (--model)."""
    titles = {
        job_title(bench, source.id)
        for source in discover_sources(None, baseline=True)
    }
    try:
        prune_jobs(connect(args.backend), titles, max(args.keep_runs, 1))
    except Exception as error:  # noqa: BLE001 - housekeeping must not fail the run
        print(f"could not prune old jobs: {error}")


def sample_predictions(
    outcomes: list[Outcome],
    parcels: gpd.GeoDataFrame,
    bench: dict,
    predictions_dir: Path,
) -> dict[str, pd.DataFrame]:
    """Every source's out-of-fold bands at the parcels, by source id.

    Each result holds, per task, the probability (or prediction) map and one
    band per label draw with every parcel's out-of-fold prediction, all
    computed in openEO. Those bands are read at the parcels (constant over a
    parcel's pixels). A source that fails here, or that has no out-of-fold
    prediction at any labeled parcel (e.g. no embeddings for the area and
    year), fails on its own; otherwise the common parcel set the tasks are
    scored on would be empty for every source.
    """
    predictions_dir.mkdir(exist_ok=True)
    tables = {}
    for outcome in outcomes:
        if outcome.raster is None:
            continue
        try:
            table = parcel_features(outcome.raster, parcels)
            # Band names of cubes with a time step carry a "_<step>" suffix.
            table = table.drop(
                columns=[
                    c for c in table.columns if "_probability" in c or "_prediction" in c
                ]
            )
            table.to_csv(predictions_dir / f"{outcome.source.id}.csv.gz")
            tables[outcome.source.id] = table
            print(f"[{outcome.source.id}] {table.shape[1]} out-of-fold bands")
        except Exception as error:  # noqa: BLE001
            outcome.error = f"{type(error).__name__}: {error}"
            print(f"[{outcome.source.id}] FAILED to sample: {outcome.error}", file=sys.stderr)
            traceback.print_exc()

    for outcome in outcomes:
        table = tables.get(outcome.source.id)
        if table is None:
            continue
        predicted = any(
            np.isfinite(
                oof_columns(table, task["id"])
                .loc[parcels["parcel_id"]][task_labels(task, parcels, bench).notna().to_numpy()]
                .to_numpy()
            ).any()
            for task in bench["tasks"]
        )
        if not predicted:
            outcome.error = "no out-of-fold prediction at any labeled parcel (no data in the area?)"
            print(f"[{outcome.source.id}] FAILED: {outcome.error}", file=sys.stderr)
            del tables[outcome.source.id]
    return tables


def source_entry(outcome: Outcome, sampled: bool) -> dict:
    """A source's entry in results.json: its status and CDSE usage."""
    source = outcome.source
    dimensions = source.config.get("dimensions") or []
    return {
        "id": source.id,
        "name": source.name,
        "kind": source.kind,
        "dimensions": max(dimensions) if dimensions else (
            len(BASELINE_BANDS) * 4 if source.kind == "baseline" else None
        ),
        "status": "ok" if sampled and not outcome.error else "failed",
        "error": outcome.error,
        # Its raster comes from an earlier run with the same inputs (--reuse).
        "reused": outcome.reused,
        "cdse_job_id": outcome.statistics.get("cdse_job_id", ""),
        # CDSE usage as test-models.py records it: credits, CPU and memory in
        # the units the back-end reports, the processing time without
        # queueing and the wall time from submission (both seconds).
        "credits": number(outcome.statistics.get("used_credits")),
        "cpu": number(outcome.statistics.get("used_cpu")),
        "cpu_unit": outcome.statistics.get("used_cpu_unit", ""),
        "memory": number(outcome.statistics.get("used_ram")),
        "memory_unit": outcome.statistics.get("used_ram_unit", ""),
        "processing_time": number(outcome.statistics.get("cdse_time")),
        "job_time": number(outcome.statistics.get("job_time")),
    }


def score_task(
    task: dict,
    parcels: gpd.GeoDataFrame,
    bench: dict,
    tables: dict[str, pd.DataFrame],
    source_entries: list[dict],
    regression: bool,
) -> tuple[dict, list[str]]:
    """A task's entry in results.json and the sources it failed to score.

    Every source is scored on the same parcels: those with an out-of-fold
    prediction in every draw of every source.
    """
    labels = task_labels(task, parcels, bench)
    selected = labels.notna().to_numpy().copy()
    for table in tables.values():
        oof = oof_columns(table, task["id"]).loc[parcels["parcel_id"]].to_numpy()
        selected &= np.isfinite(oof).all(axis=1)
    evaluated = parcels[selected].reset_index(drop=True)
    y = labels[selected].to_numpy(dtype=float if regression else int)
    groups = spatial_blocks(evaluated, bench)
    summary = (
        f"mean {y.mean():.2f} ± {y.std():.2f} {task.get('unit', '')}".rstrip()
        if regression
        else f"{int(y.sum())} {task['positive_class']}"
    )
    print(
        f"[{task['id']}] {len(evaluated)} parcels ({summary}) "
        f"in {len(set(groups))} spatial blocks"
    )
    failed = []
    results = []
    for entry in source_entries:
        result = {
            "id": entry["id"],
            "name": entry["name"],
            "kind": entry["kind"],
            "status": "failed",
            "error": entry["error"],
        }
        if entry["status"] == "ok" and len(evaluated) == 0:
            # The sources predict at different parcels and share none:
            # nothing to score, and a metric over no parcel is NaN.
            result["error"] = "no labeled parcel with a prediction from every source"
            failed.append(f"{task['id']}/{entry['id']}")
            print(f"[{task['id']}/{entry['id']}] FAILED: {result['error']}", file=sys.stderr)
        elif entry["status"] == "ok":
            try:
                oof = oof_columns(tables[entry["id"]], task["id"]).loc[evaluated["parcel_id"]]
                result["features"] = entry["dimensions"]
                result.update(oof_metrics(oof, y, regression))
                result["status"] = "ok"
                print(f"[{task['id']}/{entry['id']}] {result['metrics']}")
            except Exception as error:  # noqa: BLE001
                result["error"] = f"{type(error).__name__}: {error}"
                failed.append(f"{task['id']}/{entry['id']}")
                print(
                    f"[{task['id']}/{entry['id']}] FAILED to evaluate: {result['error']}",
                    file=sys.stderr,
                )
                traceback.print_exc()
        results.append(result)
    entry = {
        "id": task["id"],
        "name": task["name"],
        "description": task["description"],
    }
    if regression:
        entry.update(
            {
                "unit": task.get("unit", ""),
                "parcels": len(evaluated),
                "target_mean": round(float(y.mean()), 4),
                "target_sd": round(float(y.std()), 4),
            }
        )
    else:
        entry.update(
            {
                "positive_class": task["positive_class"],
                "negative_class": task["negative_class"],
                "parcels": len(evaluated),
                "positives": int(y.sum()),
                "negatives": int(len(y) - y.sum()),
            }
        )
    entry.update({"blocks": len(set(groups)), "results": results})
    return entry, failed


def classifier_description(bench: dict, regression: bool) -> str:
    """How the classifier was trained and validated, for results.json."""
    return (
        "in openEO: linear probe UDF with the py311-sklearn runtime; median imputation, standardization and "
        + (
            "L2 (ridge) linear regression (alpha from an inner cross-validation), trained on "
            f"{bench['train_fraction']:.0%} of each fold's training parcels, "
            "drawn per quantile bin of the target; "
            if regression
            else "L2 logistic regression (class-balanced, C from an inner cross-validation), "
            f"trained on {bench['train_fraction']:.0%} of each fold's training "
            "parcels, drawn per class; "
        )
        + f"outer cross-validation over {bench['folds']} folds of "
        f"{bench['block_size_m']} m spatial blocks, repeated with "
        f"{bench['label_draws']} random draws of the training parcels"
    )


def benchmark_metadata(bench: dict) -> dict:
    """The benchmark's definition as results.json records it."""
    return {
        "id": bench["id"],
        "name": bench["name"],
        "description": bench["description"],
        "type": bench["type"],
        "spatial_extent": bench["spatial_extent"],
        "temporal_extent": bench["temporal_extent"],
        "label_source": bench["label_source"],
        "skip_models": bench.get("skip_models", {}),
        "samples": bench["samples"],
        "interior_buffer_m": bench["interior_buffer_m"],
        "block_size_m": bench["block_size_m"],
        "folds": bench["folds"],
        "train_fraction": bench["train_fraction"],
        "label_draws": bench["label_draws"],
        "seed": bench["seed"],
        "probe": bench["probe"],
    }


def main() -> None:
    args = parse_args()
    bench, parcels = load_benchmark(args.benchmark)
    regression = is_regression(bench)
    sources = discover_sources(args.models, baseline=not args.no_baseline)
    # Models that cannot run on this benchmark, with the reason (e.g. no
    # precomputed embeddings for its area and year).
    skipped = bench.get("skip_models", {})
    for source in sources:
        if source.id in skipped:
            print(f"[{source.id}] skipped on {bench['id']}: {skipped[source.id]}")
    sources = [source for source in sources if source.id not in skipped]
    print(
        f"benchmark {bench['id']}: {len(parcels)} parcels, tasks: "
        f"{', '.join(task['id'] for task in bench['tasks'])}, "
        f"sources: {', '.join(source.id for source in sources)}"
    )

    # The published classifier process, rendered with the out-of-fold bands
    # the benchmark scores.
    _text, classifier, _url = render_classifier(
        args.base_url, args.version, evaluate=True, benchmark_id=bench["id"]
    )
    needs_jobs = not args.reuse or any(
        not (args.output_dir / f"{source.id}.nc").is_file() for source in sources
    )
    if needs_jobs and not (
        os.environ.get("OPENEO_AUTH_CLIENT_ID") and os.environ.get("OPENEO_AUTH_CLIENT_SECRET")
    ):
        raise SystemExit("OPENEO_AUTH_CLIENT_ID and OPENEO_AUTH_CLIENT_SECRET must be set")

    started = time.monotonic()
    outcomes = run_jobs(sources, bench, classifier, args, needs_jobs)
    print(f"all jobs done after {time.monotonic() - started:.0f}s")
    if needs_jobs and not args.keep_jobs:
        prune_benchmark_jobs(bench, args)

    tables = sample_predictions(outcomes, parcels, bench, args.output_dir / "predictions")
    source_entries = [
        source_entry(outcome, outcome.source.id in tables) for outcome in outcomes
    ]
    task_entries = []
    failed_evaluations = []
    for task in bench["tasks"]:
        entry, failed = score_task(task, parcels, bench, tables, source_entries, regression)
        task_entries.append(entry)
        failed_evaluations += failed

    credits = [entry["credits"] for entry in source_entries if entry["credits"] is not None]
    document = {
        "schema": 2,
        "run": run_metadata(args, bench),
        "benchmark": benchmark_metadata(bench),
        "classifier": classifier_description(bench, regression),
        "total_credits": round(sum(credits), 3) if credits else None,
        "duration_seconds": round(time.monotonic() - started),
        "tasks": task_entries,
        "sources": source_entries,
    }
    output = args.output_dir / "results.json"
    output.write_text(
        json.dumps(finite_or_null(document), indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    print(f"wrote {output}")

    failed = [entry["id"] for entry in source_entries if entry["status"] != "ok"]
    failed += failed_evaluations
    if failed:
        raise SystemExit(f"benchmark failed for: {', '.join(failed)}")


if __name__ == "__main__":
    main()
