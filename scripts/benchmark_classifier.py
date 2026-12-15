"""The benchmark's classifier as a published openEO process.

``benchmarks/process_graph.json.j2`` wraps the classifier that the benchmark
appends to every model's embeddings: ``resample_spatial`` to the benchmark's
UTM grid, then ``apply_neighborhood`` with the UDF from ``benchmarks/udf.py``
over one window covering the whole area. The labeled parcels are inlined into
the UDF context, and ``default_job_options`` names the ``py311-sklearn``
runtime archive that provides scikit-learn. Everything specific to one
benchmark lives in ``benchmarks/<id>/``: its ``config.json``, its labels and
the rendered process, ``benchmarks/<id>/process_graph.json``, which is
published at the same path next to the model graphs:

    staging   https://danlooo.github.io/fair-geo-fm/main/benchmarks/<id>/process_graph.json
    release   https://zenodo.org/records/<record-id>/files/benchmarks/<id>/process_graph.json

A benchmark is a ``binary_classification`` or a ``regression`` (its
``type``); the process is ``<id>_classifier`` or ``<id>_regressor``
accordingly, and the same UDF fits a logistic or a ridge regression.

The published process does not evaluate (``evaluate`` is false in its
context): it trains on every labeled parcel and returns one band per task,
the probability of the positive class or the predicted target.
``scripts/benchmark.py`` renders the same template with ``evaluate`` set, so
the UDF also writes the out-of-fold bands it scores; everything else, the
runtime included, is identical.

One back-end detail shapes how the process is used. CDSE merges the
``default_job_options`` of every namespaced process in a graph, but keeps only
one value per option: the model's ``udf-dependency-archives`` list and the
classifier's are not concatenated. A job that runs both processes therefore
passes the combined list explicitly (see ``dependency_archives`` and
``merge_job_options``), exactly as the benchmark does.

The Benchmarks page documents this in ``benchmarks/usage.md.j2``, rendered
once per model by ``scripts/prepare-docs.mjs`` (and by ``render_usage`` here,
for ``test-models.py --benchmark``). Both renderers derive the same values.

This module is imported by ``build-benchmark-classifier.py``,
``benchmark.py``, ``test-models.py`` and ``publish-release.py``; it is not a
standalone script. geopandas and shapely are only needed to build the context,
so they are imported there.
"""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path

import jinja2
from process_graphs import (
    SITE_BASE_URL,
    model_config,
    process_graph_url,
    runtime_url,
    weights_archive_name,
    weights_archive_path,
    weights_archive_url,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
# Shared by every benchmark: the process template, the UDF and the docs
# templates. Each benchmark has its own directory below (benchmark_dir).
BENCHMARK_DIR = REPO_ROOT / "benchmarks"
TEMPLATE_PATH = BENCHMARK_DIR / "process_graph.json.j2"
UDF_PATH = BENCHMARK_DIR / "udf.py"
USAGE_TEMPLATE_PATH = BENCHMARK_DIR / "usage.md.j2"

# The runtime archive that provides scikit-learn in the classifier UDF. It is
# extracted to its own directory, next to a model's ``feature_deps``.
CLASSIFIER_RUNTIME = "py311-sklearn"
CLASSIFIER_ARCHIVE_ALIAS = "sklearn_deps"

# Benchmark types (``type`` in config.json) and their display names, as the
# badges on the site show them (BENCHMARK_TYPES in scripts/prepare-docs.mjs).
BENCHMARK_TYPES = {
    "binary_classification": "Binary classification",
    "regression": "Regression",
}


def benchmark_ids() -> list[str]:
    """Every benchmark: a directory of ``benchmarks/`` with a ``config.json``."""
    return sorted(
        path.name for path in BENCHMARK_DIR.iterdir() if (path / "config.json").is_file()
    )


def benchmark_dir(benchmark_id: str | None = None) -> Path:
    """``benchmarks/<id>``; without an id, the only benchmark there is."""
    if benchmark_id is None:
        ids = benchmark_ids()
        if len(ids) != 1:
            raise SystemExit(f"name one of the benchmarks {ids}")
        benchmark_id = ids[0]
    path = BENCHMARK_DIR / benchmark_id
    if not (path / "config.json").is_file():
        raise SystemExit(f"{path} has no config.json; benchmarks: {benchmark_ids()}")
    return path


def load_config(benchmark_id: str | None = None) -> dict:
    """The benchmark's ``config.json`` with its ``id``, the directory name.

    The directory name is the only source of the id; an ``id`` key in
    ``config.json`` is rejected so the two cannot drift apart.
    """
    path = benchmark_dir(benchmark_id) / "config.json"
    bench = json.loads(path.read_text(encoding="utf-8"))
    if "id" in bench:
        raise SystemExit(f"{path}: remove 'id'; the directory name is the benchmark id")
    if bench.get("type") not in BENCHMARK_TYPES:
        raise SystemExit(
            f"{path}: 'type' must be one of {sorted(BENCHMARK_TYPES)}, not {bench.get('type')!r}"
        )
    missing = [key for key in ("label_field", "samples") if key not in bench]
    if bench["type"] == "binary_classification":
        missing += [
            f"tasks[{task.get('id')}].{key}"
            for task in bench.get("tasks", [])
            for key in ("positive_values", "positive_class", "negative_class")
            if key not in task
        ]
    else:
        extra = [
            f"tasks[{task.get('id')}].{key}"
            for task in bench.get("tasks", [])
            for key in ("positive_values", "negative_values", "positive_class", "negative_class")
            if key in task
        ]
        if extra:
            raise SystemExit(f"{path}: a regression has no classes; remove {', '.join(extra)}")
    if missing:
        raise SystemExit(f"{path}: missing {', '.join(missing)}")
    return {"id": path.parent.name, **bench}


def is_regression(bench: dict) -> bool:
    return bench["type"] == "regression"


def output_path(bench: dict) -> Path:
    """Where the rendered process is written (git-ignored)."""
    return BENCHMARK_DIR / bench["id"] / "process_graph.json"


def process_id(bench: dict) -> str:
    """``<benchmark id>_classifier``, e.g. ``grasslands_nl_classifier``, or
    ``<benchmark id>_regressor`` for a regression."""
    return f"{bench['id']}_{'regressor' if is_regression(bench) else 'classifier'}"


def published_path(bench: dict) -> str:
    """Where the classifier process is published below a base URL."""
    return f"benchmarks/{bench['id']}/process_graph.json"


def classifier_url(base_url: str, bench: dict) -> str:
    return f"{base_url.rstrip('/')}/{published_path(bench)}"


def classifier_runtime_url(base_url: str) -> str:
    """The scikit-learn runtime archive, extracted to ``sklearn_deps``."""
    return f"{base_url.rstrip('/')}/runtimes/{CLASSIFIER_RUNTIME}.zip#{CLASSIFIER_ARCHIVE_ALIAS}"


# --- Labels -------------------------------------------------------------------


def load_benchmark(benchmark_id: str | None = None):
    """The benchmark area with its tasks, and every labeled parcel in it."""
    import geopandas as gpd

    bench = load_config(benchmark_id)
    parcels = gpd.read_file(benchmark_dir(bench["id"]) / bench["labels"])
    if parcels.crs is None:
        parcels = parcels.set_crs(4326)
    parcels = parcels.sort_values("parcel_id").reset_index(drop=True)
    return bench, parcels


def task_labels(task: dict, parcels, bench: dict):
    """1 for the task's positive values, 0 for its negative ones, NaN otherwise.

    The values are those of the benchmark's ``label_field`` (a crop code, a
    height class, ...). A task without ``negative_values`` takes every other
    labeled polygon as negative; one with them ignores polygons of any other
    value. In a regression, ``label_field`` is the target itself: its numeric
    value, NaN where it has none.
    """
    import numpy as np
    import pandas as pd

    values = parcels[bench["label_field"]]
    if is_regression(bench):
        return pd.to_numeric(values, errors="coerce").astype(float)
    positive = values.isin(task["positive_values"])
    negative_values = task.get("negative_values")
    negative = values.isin(negative_values) if negative_values else ~positive
    labels = pd.Series(np.nan, index=parcels.index)
    labels[negative] = 0
    labels[positive] = 1
    return labels


def spatial_blocks(parcels, bench: dict):
    """Square block id of every parcel's representative point."""
    import numpy as np

    size = float(bench["block_size_m"])
    points = parcels.to_crs(bench["projection"]).geometry.representative_point()
    columns = np.floor(points.x / size).astype(int)
    rows = np.floor(points.y / size).astype(int)
    return np.array([f"{row}_{column}" for row, column in zip(rows, columns)])


def classifier_context(bench: dict, parcels, *, evaluate: bool) -> dict:
    """Everything the classifier UDF needs: the labeled parcels in the
    benchmark projection (the cube is resampled to it) and each task's labels.

    With ``evaluate`` the context also carries each parcel's spatial block and
    the cross-validation settings the benchmark scores with; without it the
    UDF only fits on all parcels and predicts the probability map.
    """
    import numpy as np
    import shapely
    import shapely.geometry

    labels = {task["id"]: task_labels(task, parcels, bench) for task in bench["tasks"]}
    used = np.zeros(len(parcels), dtype=bool)
    for series in labels.values():
        used |= series.notna().to_numpy()
    selected = parcels[used]
    projected = selected.to_crs(bench["projection"])
    blocks = spatial_blocks(selected, bench)
    points = projected.geometry.representative_point()
    context_parcels = []
    for parcel_id, geometry, point, block in zip(
        selected["parcel_id"], projected.geometry, points, blocks
    ):
        parcel = {
            "id": parcel_id,
            # Decimeter precision keeps the graph small.
            "geometry": shapely.geometry.mapping(shapely.set_precision(geometry, 0.1)),
            "point": [round(point.x, 1), round(point.y, 1)],
        }
        if evaluate:
            parcel["block"] = block
        context_parcels.append(parcel)

    cast = float if is_regression(bench) else int
    context = {
        "type": bench["type"],
        "evaluate": evaluate,
        "parcels": context_parcels,
        "tasks": [
            {
                "id": task["id"],
                "labels": {
                    parcel_id: cast(label)
                    for parcel_id, label in zip(parcels["parcel_id"], labels[task["id"]])
                    if not np.isnan(label)
                },
            }
            for task in bench["tasks"]
        ],
        "seed": int(bench.get("seed", 0)),
    }
    if evaluate:
        context["folds"] = int(bench["folds"])
        context["train_fraction"] = float(bench.get("train_fraction", 1.0))
        context["label_draws"] = int(bench.get("label_draws", 1))
    # GeoJSON mappings hold tuples; plain JSON types keep the graph comparable.
    return json.loads(json.dumps(context))


def window_size(bench: dict) -> int:
    """``apply_neighborhood`` window in pixels covering the whole area at 10 m,
    rounded up to a power of two, so one UDF call sees every parcel."""
    import geopandas as gpd
    import shapely.geometry

    extent = bench["spatial_extent"]
    bounds = gpd.GeoSeries(
        [shapely.geometry.box(extent["west"], extent["south"], extent["east"], extent["north"])],
        crs=4326,
    ).to_crs(bench["projection"]).total_bounds
    pixels = max(bounds[2] - bounds[0], bounds[3] - bounds[1]) / 10 + 32
    return int(2 ** math.ceil(math.log2(pixels)))


# --- The classifier process --------------------------------------------------


def render(
    base_url: str,
    version: str | None = None,
    zenodo_url: str | None = None,
    *,
    evaluate: bool = False,
    benchmark_id: str | None = None,
) -> tuple[str, dict, str]:
    """Render ``benchmarks/process_graph.json.j2`` for one benchmark and
    ``base_url``.

    Returns ``(text, graph, url)`` like ``process_graphs.render``. The
    published process does not evaluate; ``benchmark.py`` renders it with
    ``evaluate=True``.
    """
    bench, parcels = load_benchmark(benchmark_id)
    environment = jinja2.Environment(keep_trailing_newline=True, autoescape=False)
    rendered = environment.from_string(TEMPLATE_PATH.read_text(encoding="utf-8")).render(
        process_id=process_id(bench),
        bench=bench,
        version=version or "main",
        zenodo_url=zenodo_url or "",
        runtime_url=classifier_runtime_url(base_url),
        projection=json.dumps(bench["projection"]),
        window_size=window_size(bench),
        udf_json=json.dumps(UDF_PATH.read_text(encoding="utf-8"), ensure_ascii=False),
        context_json=json.dumps(
            classifier_context(bench, parcels, evaluate=evaluate), ensure_ascii=False
        ),
    )
    graph = json.loads(rendered)
    text = json.dumps(graph, indent=2, ensure_ascii=False) + "\n"
    return text, graph, classifier_url(base_url, bench)


def validate(graph: dict, base_url: str) -> list[str]:
    """Problems with a rendered classifier process."""
    problems = []
    nodes = graph.get("process_graph") or {}
    results = [key for key, node in nodes.items() if node.get("result")]
    if len(results) != 1:
        problems.append(f"the classifier needs exactly one result node, found {results}")
    if [parameter.get("name") for parameter in graph.get("parameters", [])] != ["data"]:
        problems.append("the classifier must declare exactly one parameter, 'data'")
    archives = (graph.get("default_job_options") or {}).get("udf-dependency-archives") or []
    if archives != [classifier_runtime_url(base_url)]:
        problems.append(
            "default_job_options['udf-dependency-archives'] must be "
            f"[{classifier_runtime_url(base_url)!r}], found {archives}"
        )
    return problems


def attach(embeddings: dict, classifier: dict, *, save: dict | None = None) -> dict:
    """One flat graph: ``embeddings`` (a flat graph ending in ``save_result``)
    with the classifier inserted before its ``save_result``.

    This is the graph the usage examples build from the two published
    processes, with both inlined; the R example does the same in R.
    """
    flat = copy.deepcopy(embeddings)
    save_id = next(key for key, node in flat.items() if node.get("result"))
    if flat[save_id]["process_id"] != "save_result":
        raise RuntimeError("the embedding graph does not end with save_result")
    data = flat[save_id]["arguments"]["data"]["from_node"]
    classified = None
    for key, node in copy.deepcopy(classifier["process_graph"]).items():
        if key in flat:
            raise RuntimeError(f"node id {key!r} is used by both graphs")
        node["arguments"] = {
            name: {"from_node": data} if value == {"from_parameter": "data"} else value
            for name, value in node["arguments"].items()
        }
        if node.pop("result", False):
            classified = key
        flat[key] = node
    flat[save_id]["arguments"]["data"] = {"from_node": classified}
    if save:
        flat[save_id]["arguments"].update(save)
    return flat


def merge_job_options(model_options: dict | None, classifier_options: dict) -> dict:
    """The job options of a model followed by the classifier, as the
    benchmark submits them: the classifier's options win, because a model's
    are sized for creating its embeddings and the classifier sets what it
    needs on top (its ``python-memory``), and the ``udf-dependency-archives``
    of both are kept, the model's first."""
    model_options = dict(model_options or {})
    merged = {**model_options, **classifier_options}
    merged["udf-dependency-archives"] = [
        *model_options.get("udf-dependency-archives", []),
        *classifier_options.get("udf-dependency-archives", []),
    ]
    return merged


# --- The usage examples on the Benchmarks page -------------------------------


def model_archives(process_dir: Path, base_url: str) -> list[str]:
    """A model's ``udf-dependency-archives``, derived from its ``config.json``.

    ``prepare-docs.mjs`` cannot render the graph templates, so it derives the
    list the same way (``benchmarkDependencyArchives``);
    ``build-benchmark-classifier.py --check`` verifies it against every
    rendered graph.
    """
    config = model_config(process_dir)
    archives = []
    runtime = config.get("runtime")
    if isinstance(runtime, str) and runtime.strip():
        archives.append(runtime_url(base_url, runtime.strip()))
    weights = weights_archive_name(process_dir)
    if weights:
        archives.append(
            weights_archive_url(base_url, weights, weights_archive_path(process_dir))
        )
    return archives


def dependency_archives(process_dir: Path, base_url: str) -> list[str]:
    """What a job running the model and the classifier passes explicitly."""
    return [*model_archives(process_dir, base_url), classifier_runtime_url(base_url)]


def benchmark_parameters(config: dict, bench: dict) -> list[dict]:
    """The model's required parameters, with the benchmark's area, year and
    projection as their example values (what the usage examples pass)."""
    overrides = {
        "spatial_extent": bench["spatial_extent"],
        "temporal_extent": bench["temporal_extent"],
        "projection": bench["projection"],
    }
    parameters = []
    for parameter in config.get("parameters", []):
        if not parameter.get("required"):
            continue
        parameter = dict(parameter)
        if parameter["name"] in overrides:
            parameter["example"] = overrides[parameter["name"]]
        parameters.append(parameter)
    return parameters


def render_usage(
    process_dir: Path,
    base_url: str,
    site_base_url: str = SITE_BASE_URL,
    version: str = "main",
    benchmark_id: str | None = None,
) -> str:
    """One model's usage block of its benchmark page, as published.

    Mirrors ``benchmarkModelEntries`` in ``scripts/prepare-docs.mjs``, which renders
    the same template for the documentation site. ``version`` is the
    documentation version the node descriptions link to (the benchmark's page
    and the model page of that version); ``main`` matches the staging
    ``base_url``.
    """
    from process_graphs import example_literals

    bench = load_config(benchmark_id)
    config = model_config(process_dir)
    model = process_dir.name
    environment = jinja2.Environment(keep_trailing_newline=True, autoescape=False)
    return environment.from_string(USAGE_TEMPLATE_PATH.read_text(encoding="utf-8")).render(
        model=model,
        config=config,
        process_graph_url=process_graph_url(base_url, model),
        classifier_id=process_id(bench),
        classifier_url=classifier_url(base_url, bench),
        probe="regressor" if is_regression(bench) else "classifier",
        result_name="prediction" if is_regression(bench) else "classification",
        docs_url=f"{site_base_url.rstrip('/')}/{version}/benchmarks/{bench['id']}/",
        model_docs_url=f"{site_base_url.rstrip('/')}/{version}/models/{model}/",
        dependency_archives=dependency_archives(process_dir, base_url),
        required_parameters=[
            {**parameter, **example_literals(parameter["example"])}
            for parameter in benchmark_parameters(config, bench)
        ],
    )
