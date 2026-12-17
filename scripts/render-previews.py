#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "jinja2",
#     "netcdf4",
#     "numpy",
#     "openeo>=0.42.0",
#     "rasterio",
#     "requests",
#     "xarray",
# ]
# ///
"""Render the first three principal components of every model's embeddings as a GeoTIFF.

The home page shows PC1, PC2 and PC3 as red, green and blue on a map
(EmbeddingMap.vue). For every model this script submits one CDSE batch job
with the openEO Python client: the model's published process graph, rendered
exactly as ``test-models.py`` renders it, with the documented example area and
year, saved as GeoTIFF with all embedding dimensions. The download is reduced
locally by a principal component analysis over its valid pixels, and only the
first three components are kept, with the fraction of the variance each
explains. The Sentinel-2 baseline (``s2_baseline``, "Baseline Sentinel 2" as
on the Benchmarks page) is a true-color composite instead: the cloud-masked
median of B04, B03 and B02 over the same area and year. Each source writes
``<id>.tif`` and ``<id>.json`` (name, kind, extents, explained variance, job
and its ``usage``) to ``--output-dir``.

Every job, failed ones included, also writes ``usage/<id>.json``: its status,
the job options it ran with, and the resources CDSE reports in
``usage`` (credits, CPU, memory, the busiest worker's peak memory, ...).
The previews run only the model's graph with the model's own job options, so
these are the resources creating the embeddings needs, unlike the benchmark
jobs, where the classifier's job options win. ``_previews.yml`` summarizes
them in the run's summary and in ``usage.csv``.

``.github/workflows/_previews.yml`` commits these files to the orphan
``embedding-previews`` branch, like the benchmark results, and
``scripts/prepare-docs.mjs`` serves them under ``/previews/`` and shows the
usage in ``<id>.json`` in the Optimization guide (BenchmarkBars.vue).

Authentication works as in ``test-models.py`` (OIDC client credentials):

    OPENEO_AUTH_CLIENT_ID
    OPENEO_AUTH_CLIENT_SECRET
    OPENEO_AUTH_PROVIDER_ID   (optional)

Usage:
    uv run scripts/render-previews.py --output-dir previews-output
    uv run scripts/render-previews.py --model alphaearth --model s2_baseline
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import rasterio
from process_graphs import DEFAULT_BASE_URL, SHARED_EXAMPLES, render

REPO_ROOT = Path(__file__).resolve().parent.parent
BANDS = 3
# Valid pixels the principal component analysis is fitted on, drawn with a
# fixed seed so that every model on the same grid uses the same pixels.
PCA_SAMPLES = 200_000
PCA_SEED = 1337
BASELINE_ID = "s2_baseline"
BASELINE_NAME = "Baseline Sentinel 2"
BASELINE_BANDS = ["B04", "B03", "B02"]
# SCL classes masked before compositing, as in scripts/benchmark.py: no data,
# saturated, cloud shadow, cloud medium/high probability, thin cirrus, snow.
BASELINE_MASKED_SCL = [0, 1, 3, 8, 9, 10, 11]


@dataclass
class Source:
    """One preview: a model directory or the Sentinel-2 baseline."""

    id: str
    name: str
    kind: str  # "model" or "baseline"
    process_dir: Path | None = None
    config: dict = field(default_factory=dict)

    def extents(self) -> dict:
        if self.kind == "baseline":
            return SHARED_EXAMPLES
        return test_models.parameter_values(self.config)


def _load_test_models():
    """Import ``test-models.py`` (not a valid module name) for its CDSE helpers."""
    path = Path(__file__).resolve().parent / "test-models.py"
    spec = importlib.util.spec_from_file_location("test_models", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


test_models = _load_test_models()


def without_save_result(flat: dict) -> dict:
    """The flat graph with its ``save_result`` node removed and the node that
    fed it marked as the result."""
    flat = {key: dict(node) for key, node in flat.items()}
    saves = [key for key, node in flat.items() if node.get("process_id") == "save_result"]
    if len(saves) != 1:
        raise RuntimeError(f"expected one save_result node, got {saves}")
    data = flat.pop(saves[0])["arguments"]["data"]["from_node"]
    for node in flat.values():
        node.pop("result", None)
    flat[data]["result"] = True
    return flat


def discover_sources(selected: list[str] | None) -> list[Source]:
    """Every model (or those selected) and the baseline (unless deselected)."""
    models = [name for name in selected or [] if name != BASELINE_ID]
    sources = []
    if not selected or models:
        for process_dir in test_models.discover_models(REPO_ROOT, models or None):
            config = json.loads((process_dir / "config.json").read_text(encoding="utf-8"))
            sources.append(Source(process_dir.name, config["name"], "model", process_dir, config))
    if not selected or BASELINE_ID in selected:
        sources.append(Source(BASELINE_ID, BASELINE_NAME, "baseline"))
    return sources


def model_cube(connection, source: Source, args):
    """The model's example embeddings, all dimensions, and the job options the
    model's graph declares."""
    _text, graph, _url, _archive = render(source.process_dir, args.base_url, version=args.version)
    flat = test_models.substitute_parameters(graph["process_graph"], source.extents())
    cube = connection.datacube_from_flat_graph(without_save_result(flat))
    return cube, graph.get("default_job_options")


def baseline_cube(connection, source: Source):
    """Cloud-masked yearly median of the Sentinel-2 red, green and blue bands."""
    extents = source.extents()
    cube = connection.load_collection(
        "SENTINEL2_L2A",
        spatial_extent=extents["spatial_extent"],
        temporal_extent=extents["temporal_extent"],
        bands=[*BASELINE_BANDS, "SCL"],
        max_cloud_cover=80,
    )
    scl = cube.band("SCL")
    cloudy = scl == BASELINE_MASKED_SCL[0]
    for value in BASELINE_MASKED_SCL[1:]:
        cloudy = cloudy | (scl == value)
    cube = cube.filter_bands(BASELINE_BANDS).mask(cloudy)
    return cube.reduce_dimension(dimension="t", reducer="median"), None


def preview_cube(connection, source: Source, args):
    """The preview saved as GeoTIFF, and its job options."""
    if source.kind == "baseline":
        cube, options = baseline_cube(connection, source)
    else:
        cube, options = model_cube(connection, source, args)
    return cube.save_result(format="GTiff"), options


def principal_components(source: Path, target: Path) -> dict:
    """Write the first three principal components of the embeddings in
    ``source`` to ``target`` and return the PCA summary.

    Pixels with a missing value in any dimension are left out of the fit and
    are NaN in the output. The fit uses at most ``PCA_SAMPLES`` valid pixels,
    drawn with ``PCA_SEED``. Each component's sign is chosen so that its
    largest loading is positive, which keeps colors stable between renders.
    """
    with rasterio.open(source) as dataset:
        data = dataset.read(masked=True).astype("float32")
        profile = dataset.profile
    dimensions, height, width = data.shape
    if dimensions < BANDS:
        raise RuntimeError(f"{source} has {dimensions} bands, need at least {BANDS}")
    pixels = data.filled(np.nan).reshape(dimensions, -1).T
    del data
    valid = np.isfinite(pixels).all(axis=1)
    if valid.sum() <= dimensions:
        raise RuntimeError(f"{source} has only {valid.sum()} valid pixels")
    samples = pixels[valid]
    # Shuffle pixel positions, not valid pixels, so models on the same grid
    # are fitted on the same pixels.
    order = np.random.default_rng(PCA_SEED).permutation(len(pixels))
    fit = pixels[order[valid[order]][:PCA_SAMPLES]].astype("float64")
    mean = fit.mean(axis=0)
    eigenvalues, eigenvectors = np.linalg.eigh(np.cov(fit - mean, rowvar=False))
    order = np.argsort(eigenvalues)[::-1]
    eigenvalues = np.clip(eigenvalues[order], 0, None)
    loadings = eigenvectors[:, order[:BANDS]]
    signs = np.sign(loadings[np.abs(loadings).argmax(axis=0), np.arange(BANDS)])
    loadings *= np.where(signs == 0, 1, signs)
    explained = (eigenvalues[:BANDS] / eigenvalues.sum()).tolist()

    components = np.full((width * height, BANDS), np.nan, dtype="float32")
    components[valid] = (samples - mean.astype("float32")) @ loadings.astype("float32")
    components = components.T.reshape(BANDS, height, width)
    profile.update(
        count=BANDS,
        dtype="float32",
        nodata=np.nan,
        compress="deflate",
        predictor=3,
        tiled=True,
        blockxsize=256,
        blockysize=256,
        interleave="pixel",
    )
    with rasterio.open(target, "w", **profile) as dataset:
        dataset.write(components)
        for band, ratio in enumerate(explained, start=1):
            dataset.set_band_description(band, f"PC{band}")
            dataset.update_tags(band, explained_variance=f"{ratio:.6f}")
        dataset.update_tags(embedding_dimensions=str(dimensions))
    return {"dimensions": dimensions, "explained_variance": [round(r, 6) for r in explained]}


def verify(path: Path) -> None:
    with rasterio.open(path) as dataset:
        if dataset.count != BANDS:
            raise RuntimeError(f"{path} has {dataset.count} bands, expected {BANDS}")
        if dataset.crs is None:
            raise RuntimeError(f"{path} has no CRS")
        band = dataset.read(1, masked=True)
        if not np.isfinite(band.astype("float64").filled(np.nan)).any():
            raise RuntimeError(f"{path} has no finite values")
        print(f"  {path}: {dataset.width}x{dataset.height} {dataset.crs} {dataset.dtypes[0]}")


def job_usage(data: dict) -> dict:
    """The ``usage`` of a job description, each entry with CDSE's value and unit."""
    return {
        key: {"value": value.get("value"), "unit": value.get("unit")}
        for key, value in (data.get("usage") or {}).items()
        if isinstance(value, dict)
    }


def described_usage(job) -> dict:
    """The job's usage (``job_usage``), or nothing if CDSE cannot describe it."""
    try:
        return job_usage(job.describe())
    except Exception as error:  # noqa: BLE001 - usage must not fail a preview
        print(f"could not read the usage of job {job.job_id}: {error}")
        return {}


def write_usage(job, source: Source, options: dict | None, args) -> None:
    """Write the job's status, job options and CDSE usage to ``usage/<id>.json``.

    Each ``usage`` entry keeps the value and unit CDSE reports. Never raises:
    usage must not fail a preview.
    """
    try:
        data = job.describe()
        usage = job_usage(data)
        record = {
            "model": source.id,
            "kind": source.kind,
            "cdse_job_id": job.job_id,
            "status": data.get("status"),
            "created": data.get("created"),
            "updated": data.get("updated"),
            "credits": data.get("costs"),
            "job_options": options or {},
            "usage": usage,
            "version": args.version,
        }
        target = args.output_dir / "usage" / f"{source.id}.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    except Exception as error:  # noqa: BLE001
        print(f"[{source.id}] could not record usage of job {job.job_id}: {error}")


def run_source(source: Source, args) -> bool:
    model = source.id
    job = None
    options = None
    submitted = time.monotonic()
    succeeded = False
    try:
        connection = test_models.connect(args.backend)
        cube, options = preview_cube(connection, source, args)
        job = cube.create_job(
            title=f"ci_preview_{model}",
            description=f"Preview of {model} for the home page map",
            job_options=options,
        )
        print(f"[{model}] created job {job.job_id}")
        test_models.wait_for_job(job, args.timeout_minutes * 60, args.poll_interval)
        download_dir = args.output_dir / "downloads" / model
        download_dir.mkdir(parents=True, exist_ok=True)
        files = sorted(
            path
            for path in test_models.download_results(job, download_dir)
            if path.suffix.lower() in {".tif", ".tiff"}
        )
        if not files:
            raise RuntimeError(f"job {job.job_id} returned no GeoTIFF")
        if len(files) > 1:
            print(f"[{model}] {len(files)} GeoTIFFs (one per date); keeping {files[0].name}")
        target = args.output_dir / f"{model}.tif"
        pca = {}
        if source.kind == "baseline":
            files[0].replace(target)
        else:
            pca = principal_components(files[0], target)
            shares = ", ".join(f"{ratio:.1%}" for ratio in pca["explained_variance"])
            print(f"[{model}] PC1-3 of {pca['dimensions']} dimensions explain {shares}")
        verify(target)
        statistics = test_models.job_statistics(
            job, "preview", model, wall_time=time.monotonic() - submitted
        )
        values = source.extents()
        metadata = {
            "model": model,
            "name": source.name,
            "kind": source.kind,
            "file": target.name,
            "bands": BANDS,
            **pca,
            "spatial_extent": values.get("spatial_extent"),
            "temporal_extent": values.get("temporal_extent"),
            "date": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "version": args.version,
            "commit": git_commit(),
            "cdse_job_id": job.job_id,
            "credits": statistics.get("used_credits") or None,
            "usage": described_usage(job),
        }
        (args.output_dir / f"{model}.json").write_text(
            json.dumps(metadata, indent=2) + "\n", encoding="utf-8"
        )
        succeeded = True
        print(f"[{model}] wrote {target} after {time.monotonic() - submitted:.0f}s")
    except Exception as error:  # noqa: BLE001 - report per model, run the rest
        print(f"[{model}] FAILED: {type(error).__name__}: {error}", file=sys.stderr)
        traceback.print_exc()
    finally:
        if job is not None:
            # Before deleting: a deleted job no longer reports its usage.
            write_usage(job, source, options, args)
            if args.keep_jobs or not succeeded:
                print(f"[{model}] keeping job {job.job_id}")
            else:
                try:
                    job.delete()
                except Exception as error:  # noqa: BLE001
                    print(f"[{model}] could not delete job {job.job_id}: {error}")
    return succeeded


def git_commit() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--model",
        action="append",
        help=f"model directory or {BASELINE_ID} (repeatable; default: all and the baseline)",
    )
    parser.add_argument("--output-dir", type=Path, default=REPO_ROOT / "previews-output")
    parser.add_argument("--backend", default=test_models.DEFAULT_BACKEND)
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help="publication target of the runtime archives")
    parser.add_argument("--version", default="main", help="version label rendered into the graphs")
    parser.add_argument("--timeout-minutes", type=float, default=60)
    parser.add_argument("--poll-interval", type=float, default=30)
    parser.add_argument("--keep-jobs", action="store_true", help="keep successful jobs on CDSE")
    args = parser.parse_args()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    sources = discover_sources(args.model)
    with ThreadPoolExecutor(max_workers=len(sources)) as pool:
        results = list(zip(sources, pool.map(lambda s: run_source(s, args), sources)))
    failed = [source.id for source, ok in results if not ok]
    if failed:
        raise SystemExit(f"failed: {', '.join(failed)}")


if __name__ == "__main__":
    main()
