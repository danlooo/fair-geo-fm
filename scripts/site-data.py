#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["jinja2"]
# ///
"""Print the values the documentation site derives from each model, as JSON.

``scripts/prepare-docs.mjs`` renders the site's pages, but the values it shows
for a model are derived by the Python code that also renders the model
READMEs and runs the documented examples in ``test-models.py``: the config
with its derived defaults and badge tags, the parameter examples as JSON,
Python and R literals, the page's URLs, and each benchmark's usage block. It
runs this script once and reads its output, so the site and the tests cannot
drift apart:

    uv run scripts/site-data.py --files-base-url https://danlooo.github.io/fair-geo-fm/main \\
        --docs-base-url https://danlooo.github.io/fair-geo-fm/main --version main

``prepare-docs.mjs`` resolves the release's Zenodo record and passes its file
URL, the advertised release and its DOI. Output:

    {"models": {"<model>": {
        "page": {<the variables of models/model.md.j2>},
        "benchmarks": {"<benchmark>": {"usage": "<Markdown>", "arguments": {...}}}}}}
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from benchmark_classifier import benchmark_ids, benchmark_parameters, load_config, render_usage
from model_config import discover_models, model_config
from model_page import page_values
from urls import SITE_BASE_URL

REPO_ROOT = Path(__file__).resolve().parent.parent


def site_data(
    files_base_url: str,
    docs_base_url: str,
    version: str,
    release_version: str,
    doi: str,
    site_base_url: str,
) -> dict:
    benchmarks = [load_config(benchmark_id) for benchmark_id in benchmark_ids()]
    models = {}
    for process_dir in discover_models(REPO_ROOT, None):
        model = process_dir.name
        config = model_config(process_dir)
        models[model] = {
            "page": page_values(
                process_dir,
                files_base_url,
                docs_base_url,
                release=version != "main",
                release_version=release_version,
                doi=doi,
                site=True,
                site_base_url=site_base_url,
            ),
            # Every benchmark the model runs on (not in its skip_models).
            "benchmarks": {
                bench["id"]: {
                    "usage": render_usage(
                        process_dir,
                        files_base_url,
                        site_base_url=site_base_url,
                        version=version,
                        benchmark_id=bench["id"],
                    ),
                    # The embedding node's arguments in the benchmark's
                    # classification graph: the usage examples' values.
                    "arguments": {
                        parameter["name"]: parameter["example"]
                        for parameter in benchmark_parameters(config, bench)
                    },
                }
                for bench in benchmarks
                if model not in (bench.get("skip_models") or {})
            },
        }
    return {"models": models}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--files-base-url", required=True, help="where the version's files are published")
    parser.add_argument("--docs-base-url", required=True, help="the version's documentation site")
    parser.add_argument("--version", required=True, help="the version being built: main or a v* tag")
    parser.add_argument(
        "--release-version", required=True, help="the release the pages advertise in their header"
    )
    parser.add_argument("--doi", default="", help="the release's DOI; empty for main")
    parser.add_argument("--site-base-url", default=SITE_BASE_URL, help="the site's root, above every version")
    args = parser.parse_args()
    data = site_data(
        args.files_base_url.rstrip("/"),
        args.docs_base_url.rstrip("/"),
        args.version,
        args.release_version,
        args.doi,
        args.site_base_url.rstrip("/"),
    )
    print(json.dumps(data, ensure_ascii=False))


if __name__ == "__main__":
    main()
