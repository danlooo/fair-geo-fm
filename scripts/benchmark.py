#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "geopandas",
#     "jinja2",
#     "netcdf4",
#     "numpy",
#     "openeo>=0.41.0",
#     "pyogrio",
#     "pyproj",
#     "rasterio",
#     "requests",
#     "scikit-learn",
#     "scipy",
#     "xarray",
# ]
# ///
"""Benchmark every model's embeddings on labeled classification tasks.

The area, year and tasks are described by ``benchmarks/config.json`` and the
labeled parcels (with their crop codes) in ``benchmarks/labels.geojson`` (see
``scripts/build-benchmark-labels.py``). Every task is a binary split of those
parcels by crop code, so all tasks share one raster per source. For every
model directory the process graph is rendered exactly as ``test-models.py``
renders it, the benchmark's area and year are substituted for the example
values, and the graph runs as a CDSE batch job. A Sentinel-2 L2A
baseline (quarterly median reflectances) runs next to the models, so the table
shows whether an embedding beats the raw data it was computed from. All jobs
run in parallel; the run is sized to finish in about 15 minutes.

Every downloaded raster is reduced to one feature vector per parcel (the mean
of the pixels inside the parcel). Each source is then evaluated with the same
classifier:

    median imputation -> standardization -> L2 logistic regression

The regularization strength is chosen by an inner cross-validation on the
training parcels. Parcels are grouped into square spatial blocks and the
outer cross-validation holds out whole blocks, so neighboring parcels never
end up on both sides of a split. Each fold trains on only ``train_fraction``
of its training parcels, which makes the tasks harder and rewards embeddings
that need few labels. All sources are scored on the same parcels: those every
successful source has values for.

Reported metrics per task (positive class = the task's ``positive_class``):
accuracy, sensitivity (recall of the positive class), specificity (recall of
the negative class), balanced accuracy and ROC AUC, each the mean over
``label_draws`` random draws of the training parcels with its standard
deviation. ``results.json`` also records the credits, CPU, memory, processing
time and wall time each CDSE job used.

Authentication works as in ``test-models.py`` (OIDC client credentials):

    OPENEO_AUTH_CLIENT_ID
    OPENEO_AUTH_CLIENT_SECRET
    OPENEO_AUTH_PROVIDER_ID   (optional)

Usage:
    OPENEO_AUTH_CLIENT_ID=... OPENEO_AUTH_CLIENT_SECRET=... \\
        uv run scripts/benchmark.py --output-dir benchmark-output

    # Only some models (the baseline always runs unless --no-baseline)
    uv run scripts/benchmark.py --model alphaearth --model tessera_v1

    # Re-evaluate rasters downloaded by an earlier run without using credits
    uv run scripts/benchmark.py --output-dir benchmark-output --reuse
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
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
from process_graphs import DEFAULT_BASE_URL, render
from pyproj import CRS
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegressionCV
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import GroupKFold, StratifiedKFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

REPO_ROOT = Path(__file__).resolve().parent.parent
TASK_DIR = REPO_ROOT / "benchmarks"

# scikit-learn announces upcoming API changes of LogisticRegressionCV on every
# fit; the defaults used here are spelled out explicitly in classifier().
warnings.filterwarnings("ignore", category=FutureWarning, module="sklearn")


def _load_test_models():
    """Import ``test-models.py`` (not a valid module name) for its CDSE helpers.

    Sharing connect/wait/download/statistics keeps the benchmark on exactly the
    code path the release smoke test exercises.
    """
    path = Path(__file__).resolve().parent / "test-models.py"
    spec = importlib.util.spec_from_file_location("test_models", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


test_models = _load_test_models()

BASELINE_ID = "s2_baseline"
BASELINE_NAME = "Sentinel-2 L2A quarterly medians"
BASELINE_BANDS = ["B02", "B03", "B04", "B05", "B06", "B07", "B08", "B8A", "B11", "B12"]
# SCL classes masked before compositing: no data, saturated, cloud shadow,
# cloud medium/high probability, thin cirrus, snow.
BASELINE_MASKED_SCL = [0, 1, 3, 8, 9, 10, 11]
METRICS = ["accuracy", "sensitivity", "specificity", "balanced_accuracy", "roc_auc"]
SPATIAL_DIMENSIONS = {"x", "y", "lon", "lat"}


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


def load_benchmark() -> tuple[dict, gpd.GeoDataFrame]:
    """The benchmark area with its tasks, and every labeled parcel in it."""
    bench = json.loads((TASK_DIR / "config.json").read_text(encoding="utf-8"))
    parcels = gpd.read_file(TASK_DIR / bench["labels"])
    if parcels.crs is None:
        parcels = parcels.set_crs(4326)
    parcels = parcels.sort_values("parcel_id").reset_index(drop=True)
    parcels["gewascode"] = parcels["gewascode"].astype(int)
    return bench, parcels


def task_labels(task: dict, parcels: gpd.GeoDataFrame) -> pd.Series:
    """1 for the task's positive crops, 0 for its negative ones, NaN otherwise.

    A task without ``negative_crop_codes`` takes every other parcel as
    negative; one with them ignores parcels of any other crop.
    """
    positive = parcels["gewascode"].isin(task["positive_crop_codes"])
    negative_codes = task.get("negative_crop_codes")
    negative = parcels["gewascode"].isin(negative_codes) if negative_codes else ~positive
    labels = pd.Series(np.nan, index=parcels.index)
    labels[negative] = 0
    labels[positive] = 1
    return labels


def discover_sources(selected: list[str] | None, baseline: bool) -> list[Source]:
    sources = []
    for process_dir in test_models.discover_models(REPO_ROOT, selected):
        config = json.loads((process_dir / "config.json").read_text(encoding="utf-8"))
        sources.append(
            Source(process_dir.name, config["name"], "model", process_dir, config)
        )
    if baseline:
        sources.append(Source(BASELINE_ID, BASELINE_NAME, "baseline"))
    return sources


def model_parameters(config: dict, bench: dict) -> dict:
    """The documented example values, with the benchmark area and year."""
    values = test_models.parameter_values(config)
    values["spatial_extent"] = bench["spatial_extent"]
    values["temporal_extent"] = bench["temporal_extent"]
    if "projection" in values:
        values["projection"] = bench["projection"]
    return values


def wait_for_archives(source: Source, graph: dict, attempts: int = 8, delay: float = 30) -> None:
    """Fail before submitting when a runtime or model archive is not published.

    CDSE downloads the ``udf-dependency-archives`` when the job starts, so a
    missing archive fails the job only after it was queued (and billed). The
    staging site is briefly published without them while publish-staging
    redeploys, so retry for a few minutes before giving up.
    """
    options = graph.get("default_job_options") or {}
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


def create_model_job(connection, source: Source, bench: dict, args):
    _text, graph, _url, _archive = render(
        source.process_dir, args.base_url, version=args.version
    )
    wait_for_archives(source, graph)
    process_graph = test_models.substitute_parameters(
        graph["process_graph"], model_parameters(source.config, bench)
    )
    return connection.create_job(
        {"process_graph": process_graph},
        title=f"ci_benchmark_{source.id}",
        description=f"Benchmark of {source.id} on {bench['id']}",
        job_options=graph.get("default_job_options") or None,
    )


def baseline_cube(connection, bench: dict):
    """Quarterly cloud-masked median reflectances on the benchmark's 10 m UTM
    grid, saved as NetCDF. Building it needs no login, so the graph can be
    inspected with ``cube.to_json()``."""
    cube = connection.load_collection(
        "SENTINEL2_L2A",
        spatial_extent=bench["spatial_extent"],
        temporal_extent=bench["temporal_extent"],
        bands=[*BASELINE_BANDS, "SCL"],
        max_cloud_cover=80,
    )
    scl = cube.band("SCL")
    cloudy = scl == BASELINE_MASKED_SCL[0]
    for value in BASELINE_MASKED_SCL[1:]:
        cloudy = cloudy | (scl == value)
    cube = cube.filter_bands(BASELINE_BANDS).mask(cloudy)
    year = int(bench["temporal_extent"][0][:4])
    quarters = [
        [f"{year}-01-01", f"{year}-04-01"],
        [f"{year}-04-01", f"{year}-07-01"],
        [f"{year}-07-01", f"{year}-10-01"],
        [f"{year}-10-01", f"{year + 1}-01-01"],
    ]
    cube = cube.aggregate_temporal(intervals=quarters, reducer="median")
    cube = cube.resample_spatial(resolution=10, projection=bench["projection"])
    return cube.save_result(format="NetCDF")


def create_baseline_job(connection, bench: dict):
    return baseline_cube(connection, bench).create_job(
        title=f"ci_benchmark_{BASELINE_ID}",
        description=f"Benchmark baseline on {bench['id']}",
    )


def run_source(source: Source, bench: dict, args) -> Outcome:
    """Run one CDSE job and download its NetCDF result."""
    outcome = Outcome(source)
    raster = args.output_dir / f"{source.id}.nc"
    if args.reuse and raster.is_file():
        print(f"[{source.id}] reusing {raster}")
        outcome.raster = raster
        return outcome

    job = None
    submitted = time.monotonic()
    succeeded = False
    try:
        connection = test_models.connect(args.backend)
        if source.kind == "model":
            job = create_model_job(connection, source, bench, args)
        else:
            job = create_baseline_job(connection, bench)
        print(f"[{source.id}] created job {job.job_id}")
        test_models.wait_for_job(job, args.timeout_minutes * 60, args.poll_interval)
        download_dir = args.output_dir / "downloads" / source.id
        download_dir.mkdir(parents=True, exist_ok=True)
        files = test_models.download_results(job, download_dir)
        netcdf = [path for path in files if path.suffix.lower() in {".nc", ".nc4"}]
        if len(netcdf) != 1:
            raise RuntimeError(f"expected one NetCDF result, got {files}")
        netcdf[0].replace(raster)
        outcome.raster = raster
        succeeded = True
        print(f"[{source.id}] downloaded {raster} after {time.monotonic() - submitted:.0f}s")
    except Exception as error:  # noqa: BLE001 - report per source, run the rest
        outcome.error = f"{type(error).__name__}: {error}"
        print(f"[{source.id}] FAILED: {outcome.error}", file=sys.stderr)
        traceback.print_exc()
    finally:
        if job is not None:
            outcome.statistics = test_models.job_statistics(
                job, "benchmark", source.id, wall_time=time.monotonic() - submitted
            )
            if args.keep_jobs or not succeeded:
                print(f"[{source.id}] keeping job {job.job_id}")
            else:
                try:
                    job.delete()
                except Exception as error:  # noqa: BLE001
                    print(f"[{source.id}] could not delete job {job.job_id}: {error}")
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


def spatial_blocks(parcels: gpd.GeoDataFrame, bench: dict) -> np.ndarray:
    """Square block id of every parcel's representative point."""
    size = float(bench["block_size_m"])
    points = parcels.to_crs(bench["projection"]).geometry.representative_point()
    columns = np.floor(points.x / size).astype(int)
    rows = np.floor(points.y / size).astype(int)
    return np.array([f"{row}_{column}" for row, column in zip(rows, columns)])


def classifier(seed: int, inner_folds: int = 5):
    return make_pipeline(
        SimpleImputer(strategy="median"),
        StandardScaler(),
        LogisticRegressionCV(
            Cs=np.logspace(-3, 2, 6),
            cv=StratifiedKFold(inner_folds, shuffle=True, random_state=seed),
            scoring="balanced_accuracy",
            class_weight="balanced",
            max_iter=5000,
        ),
    )


def subsample(indices: np.ndarray, y: np.ndarray, fraction: float, rng) -> np.ndarray:
    """A random ``fraction`` of the training parcels, drawn per class."""
    kept = []
    for label in np.unique(y[indices]):
        members = indices[y[indices] == label]
        count = min(len(members), max(2, round(len(members) * fraction)))
        kept.append(rng.choice(members, size=count, replace=False))
    return np.sort(np.concatenate(kept))


def predict_out_of_fold(
    features: np.ndarray, y: np.ndarray, groups: np.ndarray, bench: dict
) -> np.ndarray:
    """Probability of the positive class for every parcel from the fold that
    held out its spatial block.

    Each fold trains on only ``train_fraction`` of its training parcels (drawn
    per class, the same draw for every source), so the probe has few labels to
    learn from and embeddings that need fewer labels stand out.
    """
    seed = int(bench.get("seed", 0))
    fraction = float(bench.get("train_fraction", 1.0))
    rng = np.random.default_rng(seed)
    probability = np.full(len(y), np.nan)
    for train, test in GroupKFold(n_splits=int(bench["folds"])).split(features, y, groups):
        if fraction < 1:
            train = subsample(train, y, fraction, rng)
        smallest = int(np.bincount(y[train].astype(int)).min())
        model = classifier(seed, inner_folds=max(2, min(5, smallest)))
        model.fit(features[train], y[train])
        probability[test] = model.predict_proba(features[test])[:, 1]
    return probability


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


def evaluate(features: pd.DataFrame, y: np.ndarray, groups: np.ndarray, bench: dict) -> dict:
    """Mean and standard deviation of every metric over ``label_draws`` runs.

    Each run repeats the spatial cross-validation with a different random draw
    of the training parcels (and of the inner folds). One draw alone is
    noisy when only a fraction of the labels is used: the standard deviation
    between draws is about as large as the differences between the best
    models. Draw ``d`` uses seed ``seed + d`` for every source, so all sources
    see the same training parcels.
    """
    matrix = features.to_numpy(dtype=np.float64)
    seed = int(bench.get("seed", 0))
    draws = int(bench.get("label_draws", 1))
    per_draw = [
        scores(y, predict_out_of_fold(matrix, y, groups, {**bench, "seed": seed + draw}))
        for draw in range(draws)
    ]
    return {
        "metrics": {
            name: round(float(np.nanmean([s[name] for s in per_draw])), 4)
            for name in METRICS
        },
        "sd": {
            name: round(float(np.nanstd([s[name] for s in per_draw])), 4)
            for name in METRICS
        },
        "draws": draws,
    }


# --- Run -------------------------------------------------------------------


def git_commit() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def run_metadata(args) -> dict:
    now = datetime.now(UTC).replace(microsecond=0)
    safe_version = "".join(c if c.isalnum() or c in "._-" else "-" for c in args.version)
    run_url = ""
    if os.environ.get("GITHUB_RUN_ID"):
        run_url = (
            f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/"
            f"{os.environ.get('GITHUB_REPOSITORY', '')}/actions/runs/"
            f"{os.environ['GITHUB_RUN_ID']}"
        )
    # A run started by a published release (benchmark.yml called from
    # publish-release.yml, where GITHUB_EVENT_NAME is the caller's "release")
    # appears on that release's documentation pages; every other run is a
    # manual development run, shown on main only (scripts/prepare-docs.mjs).
    trigger = "release" if os.environ.get("GITHUB_EVENT_NAME") == "release" else "manual"
    return {
        "id": f"{now:%Y%m%dT%H%M%SZ}_{safe_version}",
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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--backend",
        default=os.environ.get("OPENEO_BACKEND", test_models.DEFAULT_BACKEND),
        help=f"openEO back-end URL (default: {test_models.DEFAULT_BACKEND})",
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
        "--keep-jobs", action="store_true", help="do not delete the CDSE jobs"
    )
    args = parser.parse_args()

    args.output_dir = args.output_dir or Path(tempfile.mkdtemp(prefix="fair-geo-fm-benchmark-"))
    args.output_dir = args.output_dir.resolve()
    args.output_dir.mkdir(parents=True, exist_ok=True)

    bench, parcels = load_benchmark()
    sources = discover_sources(args.models, baseline=not args.no_baseline)
    print(
        f"benchmark {bench['id']}: {len(parcels)} parcels, tasks: "
        f"{', '.join(task['id'] for task in bench['tasks'])}, "
        f"sources: {', '.join(source.id for source in sources)}"
    )

    needs_jobs = not args.reuse or any(
        not (args.output_dir / f"{source.id}.nc").is_file() for source in sources
    )
    if needs_jobs and not (
        os.environ.get("OPENEO_AUTH_CLIENT_ID") and os.environ.get("OPENEO_AUTH_CLIENT_SECRET")
    ):
        raise SystemExit("OPENEO_AUTH_CLIENT_ID and OPENEO_AUTH_CLIENT_SECRET must be set")

    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=len(sources)) as pool:
        futures = []
        for source in sources:
            futures.append(pool.submit(run_source, source, bench, args))
            if needs_jobs:
                time.sleep(args.stagger_seconds)
        outcomes = [future.result() for future in futures]
    print(f"all jobs done after {time.monotonic() - started:.0f}s")

    features_dir = args.output_dir / "features"
    features_dir.mkdir(exist_ok=True)
    tables = {}
    for outcome in outcomes:
        if outcome.raster is None:
            continue
        try:
            table = parcel_features(outcome.raster, parcels)
            table.to_csv(features_dir / f"{outcome.source.id}.csv.gz")
            tables[outcome.source.id] = table
            print(f"[{outcome.source.id}] {table.shape[1]} features per parcel")
        except Exception as error:  # noqa: BLE001
            outcome.error = f"{type(error).__name__}: {error}"
            print(f"[{outcome.source.id}] FAILED to sample: {outcome.error}", file=sys.stderr)
            traceback.print_exc()

    # Score every source on the same parcels: those with at least one finite
    # feature in every source (a parcel outside a source's coverage is
    # dropped everywhere rather than favoring the sources that cover it).
    valid = np.ones(len(parcels), dtype=bool)
    for table in tables.values():
        valid &= np.isfinite(table.loc[parcels["parcel_id"]].to_numpy()).any(axis=1)

    source_entries = []
    for outcome in outcomes:
        source = outcome.source
        dimensions = source.config.get("dimensions") or []
        source_entries.append(
            {
                "id": source.id,
                "name": source.name,
                "kind": source.kind,
                "dimensions": max(dimensions) if dimensions else None,
                "status": "ok" if source.id in tables and not outcome.error else "failed",
                "error": outcome.error,
                "cdse_job_id": outcome.statistics.get("cdse_job_id", ""),
                # CDSE usage as test-models.py records it: credits, CPU and
                # memory in the units the back-end reports, the processing
                # time without queueing and the wall time from submission
                # (both seconds).
                "credits": number(outcome.statistics.get("used_credits")),
                "cpu": number(outcome.statistics.get("used_cpu")),
                "cpu_unit": outcome.statistics.get("used_cpu_unit", ""),
                "memory": number(outcome.statistics.get("used_ram")),
                "memory_unit": outcome.statistics.get("used_ram_unit", ""),
                "processing_time": number(outcome.statistics.get("cdse_time")),
                "job_time": number(outcome.statistics.get("job_time")),
            }
        )

    task_entries = []
    failed_evaluations = []
    for task in bench["tasks"]:
        labels = task_labels(task, parcels)
        selected = valid & labels.notna().to_numpy()
        evaluated = parcels[selected].reset_index(drop=True)
        y = labels[selected].to_numpy(dtype=int)
        groups = spatial_blocks(evaluated, bench)
        print(
            f"[{task['id']}] {len(evaluated)} parcels ({int(y.sum())} "
            f"{task['positive_class']}) in {len(set(groups))} spatial blocks"
        )
        results = []
        for entry in source_entries:
            result = {
                "id": entry["id"],
                "name": entry["name"],
                "kind": entry["kind"],
                "status": "failed",
                "error": entry["error"],
            }
            if entry["status"] == "ok":
                try:
                    features = tables[entry["id"]].loc[evaluated["parcel_id"]]
                    result["features"] = int(features.shape[1])
                    result.update(evaluate(features, y, groups, bench))
                    result["status"] = "ok"
                    print(f"[{task['id']}/{entry['id']}] {result['metrics']}")
                except Exception as error:  # noqa: BLE001
                    result["error"] = f"{type(error).__name__}: {error}"
                    failed_evaluations.append(f"{task['id']}/{entry['id']}")
                    print(
                        f"[{task['id']}/{entry['id']}] FAILED to evaluate: {result['error']}",
                        file=sys.stderr,
                    )
                    traceback.print_exc()
            results.append(result)
        task_entries.append(
            {
                "id": task["id"],
                "name": task["name"],
                "description": task["description"],
                "positive_class": task["positive_class"],
                "negative_class": task["negative_class"],
                "parcels": len(evaluated),
                "positives": int(y.sum()),
                "negatives": int(len(y) - y.sum()),
                "blocks": len(set(groups)),
                "results": results,
            }
        )

    credits = [entry["credits"] for entry in source_entries if entry["credits"] is not None]
    document = {
        "schema": 2,
        "run": run_metadata(args),
        "benchmark": {
            "id": bench["id"],
            "name": bench["name"],
            "description": bench["description"],
            "spatial_extent": bench["spatial_extent"],
            "temporal_extent": bench["temporal_extent"],
            "label_source": bench["label_source"],
            "interior_buffer_m": bench["interior_buffer_m"],
            "block_size_m": bench["block_size_m"],
            "folds": bench["folds"],
            "train_fraction": bench.get("train_fraction", 1.0),
            "label_draws": bench.get("label_draws", 1),
        },
        "classifier": (
            "median imputation, standardization and L2 logistic regression "
            "(class-balanced, C from an inner cross-validation), trained on "
            f"{bench.get('train_fraction', 1.0):.0%} of each fold's training parcels; "
            f"outer cross-validation over {bench['folds']} folds of "
            f"{bench['block_size_m']} m spatial blocks, repeated with "
            f"{bench.get('label_draws', 1)} random draws of the training parcels"
        ),
        "total_credits": round(sum(credits), 3) if credits else None,
        "duration_seconds": round(time.monotonic() - started),
        "tasks": task_entries,
        "sources": source_entries,
    }
    output = args.output_dir / "results.json"
    output.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {output}")

    failed = [entry["id"] for entry in source_entries if entry["status"] != "ok"]
    failed += failed_evaluations
    if failed:
        raise SystemExit(f"benchmark failed for: {', '.join(failed)}")


if __name__ == "__main__":
    main()
