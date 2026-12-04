#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["geopandas", "jinja2", "pyogrio", "shapely"]
# ///
"""Render the benchmark's classifier process from ``benchmarks/process_graph.json.j2``.

The template wraps the classifier UDF (``benchmarks/udf.py``, inlined), the
labeled parcels of the benchmark (``benchmarks/<id>/labels.geojson``, inlined
into the UDF context) and the ``py311-sklearn`` runtime archive. It is published next to
the model graphs, so users can run the benchmark's classification on any
model's embeddings (see ``scripts/benchmark_classifier.py``):

    https://danlooo.github.io/fair-geo-fm/main/benchmarks/<id>/process_graph.json

The Benchmarks page's usage examples are rendered for every model as well, so
the build catches unknown template variables, and the archives the page
derives from each ``config.json`` are compared with each model's rendered
graph.

Usage:
    uv run scripts/build-benchmark-classifier.py
    uv run scripts/build-benchmark-classifier.py --check
    uv run scripts/build-benchmark-classifier.py \\
        --base-url https://zenodo.org/records/123456/files \\
        --output /tmp/release

Every benchmark in ``benchmarks/<id>/`` is rendered to
``benchmarks/<id>/process_graph.json`` (or below ``--output`` at the same
path). ``--check`` writes nothing and fails when an existing rendered process
no longer matches the template; a missing file is fine, since it is generated
rather than committed.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import benchmark_classifier
from process_graphs import DEFAULT_BASE_URL, render

REPO_ROOT = Path(__file__).resolve().parent.parent


def model_dirs() -> list[Path]:
    return sorted(
        path
        for path in (REPO_ROOT / "models").iterdir()
        if path.is_dir()
        and (path / "config.json").is_file()
        and (path / "process_graph.json.j2").is_file()
    )


def check_models(base_url: str, benchmark_id: str) -> list[str]:
    """Every model's usage block renders, and the archives the page derives
    from config.json are those of the model's rendered graph."""
    problems = []
    for process_dir in model_dirs():
        _text, graph, _url, _archive = render(process_dir, base_url)
        rendered = (graph.get("default_job_options") or {}).get("udf-dependency-archives") or []
        derived = benchmark_classifier.model_archives(process_dir, base_url)
        if rendered != derived:
            problems.append(
                f"{process_dir.name}: the Benchmarks page derives udf-dependency-archives "
                f"{derived} from config.json, but the graph declares {rendered}; update "
                "model_archives() in scripts/benchmark_classifier.py and "
                "benchmarkDependencyArchives() in scripts/prepare-docs.mjs"
            )
        benchmark_classifier.render_usage(process_dir, base_url, benchmark_id=benchmark_id)
    return problems


def build(base_url: str, check: bool, output: Path | None) -> int:
    status = 0
    for benchmark_id in benchmark_classifier.benchmark_ids():
        status = max(status, build_one(benchmark_id, base_url, check, output))
    return status


def build_one(benchmark_id: str, base_url: str, check: bool, output: Path | None) -> int:
    text, graph, url = benchmark_classifier.render(base_url, benchmark_id=benchmark_id)
    problems = benchmark_classifier.validate(graph, base_url) + check_models(
        base_url, benchmark_id
    )
    if problems:
        for problem in problems:
            print(f"{benchmark_id}: {problem}", file=sys.stderr)
        return 1
    print(f"classifier process: {url} ({len(text) / 1024:.0f} KiB)")

    bench = benchmark_classifier.load_config(benchmark_id)
    path = benchmark_classifier.output_path(bench)
    if check:
        if not path.is_file():
            print(f"{path} is generated from the template; nothing to compare")
            return 0
        if path.read_text(encoding="utf-8").rstrip("\n") != text.rstrip("\n"):
            print(
                f"{path} is out of date; run uv run {Path(sys.argv[0]).name}",
                file=sys.stderr,
            )
            return 1
        print(f"{path} is up to date")
        return 0

    target = output / benchmark_classifier.published_path(bench) if output else path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    print(f"wrote {target}")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--base-url",
        default=DEFAULT_BASE_URL,
        help=f"URL the process and runtimes are published under (default: {DEFAULT_BASE_URL})",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="write each rendered process below this directory, at benchmarks/<id>/process_graph.json",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="render without writing; fail if an existing rendered process is stale",
    )
    args = parser.parse_args()
    raise SystemExit(build(args.base_url, args.check, args.output))


if __name__ == "__main__":
    main()
