#!/usr/bin/env python3
"""Fingerprints of what each CDSE job of full.yml reads, to skip unchanged ones.

Every item of a suite (a model example, a client example, a benchmark source,
a preview, a tutorial) gets a fingerprint: a hash over the content of the
tracked files its CDSE job depends on. A model's files are hashed per model
(its directory, the templates it extends, its runtime and its weight export),
so changing one model never changes the fingerprint of another. Files every
job of a suite shares (the suite's driver script and the modules it imports)
are part of every fingerprint of that suite.

The fingerprint of a passed item is recorded where its output goes:

  - benchmark: ``run.inputs`` of results/<run>.json on `benchmark-results`,
    one fingerprint per source (model or Sentinel-2 baseline); the newest
    result of a benchmark must hold every source, ok, with the same
    fingerprints. Each source's CDSE output is also kept in the Actions cache
    (``nc-key``), so a rerun recomputes only the changed sources and rescores
    all of them: a benchmark scores every source on the same parcels.
  - previews: ``inputs`` of previews/<model>.json on `embedding-previews`.
  - tutorials: tutorials/<id>/inputs on `tutorial-figures`.
  - examples and clients publish nothing, so a pass is an Actions cache entry
    whose key is the fingerprint.

The lists below over-approximate: a file that might matter is included, since
a missed one would skip a job that should run. Bump VERSION to rerun
everything once.

Runs with the standard library only, from the root of the checked-out ref:

    python3 .github/actions/ci-inputs/ci_inputs.py files example alphaearth
    python3 .github/actions/ci-inputs/ci_inputs.py key benchmark-source grasslands_nl prithvi_eo_v2
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from functools import cache
from pathlib import Path

VERSION = "ci-v1"

BASELINE = "s2_baseline"

# Imported by every script that submits a CDSE job.
CDSE_MODULES = [
    "scripts/cdse.py",
    "scripts/process_graphs.py",
    "scripts/model_config.py",
    "scripts/urls.py",
    "scripts/project_citation.py",
]
TEST_MODELS = CDSE_MODULES + [
    "scripts/test-models.py",
    "scripts/model_page.py",
    "scripts/benchmark_classifier.py",
]
CLASSIFIER = [
    "scripts/benchmark_classifier.py",
    "benchmarks/process_graph.json.j2",
    "benchmarks/udf.py",
    "benchmarks/protocol.json",
    "runtimes/py311-sklearn",
]

# The client examples of _test.yml: their test-models.py arguments and the
# model and files each one renders. The workflow takes its matrix from here.
CLIENTS = {
    "docs": {
        "args": "--model alphaearth",
        "models": ["alphaearth"],
        "files": ["models/model.md.j2"],
    },
    "benchmark": {
        "args": "--model tessera_v1 --benchmark --benchmark-id treesatai_de --benchmark-id forest_volume_fi",
        "models": ["tessera_v1"],
        "files": CLASSIFIER
        + ["benchmarks/usage.md.j2", "benchmarks/treesatai_de", "benchmarks/forest_volume_fi"],
    },
    "guide": {
        "args": "--guide",
        "models": ["tessera_v1"],
        "files": ["guide/optimization.md.j2"],
    },
}
CLIENT_LANGUAGES = ["web", "python", "r"]

# Files of a model directory that no CDSE job reads.
MODEL_METADATA = {"CITATION.cff", "stac.json", "README.md"}


@cache
def tracked(path: str) -> tuple[str, ...]:
    """The tracked files at or under ``path`` (none when it does not exist)."""
    out = subprocess.run(
        ["git", "ls-files", "-z", "--", path], capture_output=True, check=True
    ).stdout.decode()
    return tuple(sorted(name for name in out.split("\0") if name))


def expand(paths) -> list[str]:
    return sorted({name for path in paths for name in tracked(path)})


def known_models() -> list[str]:
    return sorted(
        path.name
        for path in Path("models").iterdir()
        if (path / "config.json").is_file() and (path / "process_graph.json.j2").is_file()
    )


def export_files(model: str) -> list[str]:
    """The weight export of a model: its branch of scripts/export-weights.sh,
    the scripts that branch runs and the vendored modules they import."""
    script = Path("scripts/export-weights.sh")
    if not script.is_file():
        return []
    files = ["scripts/export-weights.sh", "scripts/export-pins.sh"]
    block = re.search(
        rf"^\s*{re.escape(model)}\)\s*$(.*?)^\s*;;", script.read_text(), re.M | re.S
    )
    vendored = {path.stem for path in Path("scripts/vendor").glob("*.py")}
    for name in re.findall(r"scripts/[\w./-]+\.py", block[1] if block else ""):
        files.append(name)
        if Path(name).is_file():
            source = Path(name).read_text()
            imported = set(re.findall(r"^\s*(?:from|import)\s+(\w+)", source, re.M))
            files += [f"scripts/vendor/{stem}.py" for stem in sorted(imported & vendored)]
    return files


@cache
def model_files(model: str) -> tuple[str, ...]:
    """What a model's CDSE job reads from the repository: its directory, the
    templates its graph extends, its runtime archive and its weight export."""
    if model == BASELINE:
        return ()
    directory = Path("models") / model
    files = [name for name in tracked(str(directory)) if Path(name).name not in MODEL_METADATA]
    template = directory / "process_graph.json.j2"
    if template.is_file():
        for name in re.findall(
            r"\{%-?\s*(?:extends|include|import|from)\s+[\"']([^\"']+)[\"']", template.read_text()
        ):
            files += tracked(str(directory / name)) or tracked(f"models/{name}")
    config = json.loads((directory / "config.json").read_text())
    if config.get("runtime"):
        files += tracked(f"runtimes/{config['runtime']}")
    if config.get("weights_revision"):
        files += export_files(model)
    return tuple(files)


def benchmark_config(benchmark: str) -> dict:
    return json.loads((Path("benchmarks") / benchmark / "config.json").read_text())


def benchmark_sources(benchmark: str) -> list[str]:
    """The sources benchmark.py runs on a benchmark: every model it does not
    skip, and the baseline."""
    skipped = benchmark_config(benchmark).get("skip_models", {})
    return [model for model in known_models() if model not in skipped] + [BASELINE]


def files(kind: str, *item: str) -> list[str]:
    if kind == "example":
        (model,) = item
        return expand(TEST_MODELS + list(model_files(model)))
    if kind == "client":
        suite, _language = item
        client = CLIENTS[suite]
        return expand(
            TEST_MODELS
            + client["files"]
            + [name for model in client["models"] for name in model_files(model)]
        )
    if kind == "benchmark-source":
        benchmark, source = item
        return expand(
            CDSE_MODULES
            + CLASSIFIER
            + ["scripts/benchmark.py", f"benchmarks/{benchmark}"]
            + list(model_files(source))
        )
    if kind == "preview":
        (model,) = item
        return expand(CDSE_MODULES + ["scripts/render-previews.py"] + list(model_files(model)))
    if kind == "tutorial":
        (tutorial,) = item
        directory = f"guide/tutorials/{tutorial}"
        text = "".join(Path(name).read_text(errors="replace") for name in tracked(directory))
        models = sorted(set(re.findall(r"models/(\w+)", text)) & set(known_models()))
        benchmarks = sorted(
            name
            for name in set(re.findall(r"benchmarks/(\w+)", text))
            if (Path("benchmarks") / name / "config.json").is_file()
        )
        return expand(
            ["scripts/test-tutorials.py", "scripts/cdse.py", directory]
            + [f"benchmarks/{name}" for name in benchmarks]
            + [name for model in models for name in model_files(model)]
        )
    raise SystemExit(f"unknown kind {kind}")


def digest(lines) -> str:
    sha = hashlib.sha256()
    for line in lines:
        sha.update(line.encode() + b"\n")
    return sha.hexdigest()[:32]


def fingerprint(kind: str, *item: str) -> str:
    return digest(
        [VERSION, kind, *item]
        + [f"{name} {hashlib.sha256(Path(name).read_bytes()).hexdigest()}" for name in files(kind, *item)]
    )


def cache_key(kind: str, *item: str) -> str:
    return f"{VERSION}-{kind}-{'-'.join(item)}-{fingerprint(kind, *item)}"


def benchmark_inputs(benchmark: str) -> dict[str, str]:
    return {
        source: fingerprint("benchmark-source", benchmark, source)
        for source in benchmark_sources(benchmark)
    }


def nc_key(benchmark: str, inputs: dict[str, str]) -> str:
    """The Actions cache key of a benchmark's per-source CDSE outputs."""
    return f"{nc_prefix(benchmark)}{digest(f'{s}={inputs[s]}' for s in sorted(inputs))}"


def nc_prefix(benchmark: str) -> str:
    return f"{VERSION}-benchmark-nc-{benchmark}-"


# --- What was published --------------------------------------------------


def git_show(ref: str, path: str) -> str | None:
    result = subprocess.run(["git", "show", f"{ref}:{path}"], capture_output=True)
    return result.stdout.decode() if result.returncode == 0 else None


def published_benchmarks(ref: str) -> dict[str, dict]:
    """The newest result of each benchmark on the benchmark-results branch."""
    out = subprocess.run(
        ["git", "ls-tree", "--name-only", f"{ref}:results"], capture_output=True
    ).stdout.decode()
    newest: dict[str, dict] = {}
    for name in out.split():
        try:
            doc = json.loads(git_show(ref, f"results/{name}") or "")
            benchmark, date = doc["benchmark"]["id"], doc["run"]["date"]
        except (ValueError, KeyError, TypeError):
            continue
        if benchmark not in newest or date > newest[benchmark]["run"]["date"]:
            newest[benchmark] = doc
    return newest


def benchmark_passed(doc: dict | None, inputs: dict[str, str]) -> bool:
    if not doc or doc["run"].get("inputs") != inputs:
        return False
    ok = {source["id"] for source in doc.get("sources", []) if source.get("status") == "ok"}
    return ok == set(inputs)


# --- Commands ------------------------------------------------------------


def plan(args) -> tuple[list[dict], int]:
    """The items of a suite that have to run, with their fingerprints, and
    the number of items selected."""
    items = json.loads(args.items) if args.items else None
    cached = set()
    if args.cache_keys:
        cached = set(Path(args.cache_keys).read_text().split())
    suite = args.suite
    run = []
    if suite == "examples":
        for model in items:
            key = cache_key("example", model)
            if args.force or key not in cached:
                run.append({"model": model, "key": key})
    elif suite == "clients":
        for name, client in CLIENTS.items():
            for language in CLIENT_LANGUAGES:
                key = cache_key("client", name, language)
                if args.force or key not in cached:
                    run.append({"suite": name, "client": language, "args": client["args"], "key": key})
    elif suite == "benchmark":
        published = published_benchmarks(args.published) if args.published else {}
        for benchmark in items:
            inputs = benchmark_inputs(benchmark)
            if args.force or not benchmark_passed(published.get(benchmark), inputs):
                run.append(
                    {
                        "id": benchmark,
                        "inputs": inputs,
                        "nc_key": nc_key(benchmark, inputs),
                        "nc_prefix": nc_prefix(benchmark),
                    }
                )
    elif suite == "previews":
        for model in items:
            key = fingerprint("preview", model)
            meta = git_show(args.published, f"previews/{model}.json") if args.published else None
            try:
                recorded = json.loads(meta).get("inputs") if meta else None
            except ValueError:
                recorded = None
            if args.force or recorded != key:
                run.append({"model": model, "key": key})
    elif suite == "tutorials":
        for tutorial in items:
            key = fingerprint("tutorial", tutorial)
            recorded = git_show(args.published, f"tutorials/{tutorial}/inputs") if args.published else None
            if args.force or (recorded or "").strip() != key:
                run.append({"id": tutorial, "key": key})
    else:
        raise SystemExit(f"unknown suite {suite}")
    total = len(CLIENTS) * len(CLIENT_LANGUAGES) if suite == "clients" else len(items)
    return run, total


def keep_unchanged(args) -> None:
    """Delete the restored CDSE outputs of sources whose inputs changed, so
    benchmark.py --reuse runs a new job for those only."""
    directory = Path(args.dir)
    inputs = json.loads(args.inputs)
    recorded = {}
    if (directory / "inputs.json").is_file():
        recorded = json.loads((directory / "inputs.json").read_text())
    for raster in sorted(directory.glob("*.nc")):
        source = raster.stem
        if recorded.get(source) == inputs.get(source):
            print(f"[{source}] unchanged, reusing its CDSE output")
        else:
            print(f"[{source}] changed, running a new job")
            raster.unlink()
            (directory / f"{source}.stats.json").unlink(missing_ok=True)


def record_outputs(args) -> None:
    """Record the inputs of the CDSE outputs present and print their cache key."""
    directory = Path(args.dir)
    inputs = json.loads(args.inputs)
    present = {
        source: fingerprint
        for source, fingerprint in inputs.items()
        if (directory / f"{source}.nc").is_file()
    }
    (directory / "inputs.json").write_text(json.dumps(present, indent=2, sort_keys=True) + "\n")
    print(nc_key(args.benchmark, present) if present else "")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("files", "key"):
        command = commands.add_parser(name)
        command.add_argument("kind")
        command.add_argument("item", nargs="+")
    command = commands.add_parser("plan")
    command.add_argument("suite")
    command.add_argument("--items", help="JSON list of the selected ids")
    command.add_argument("--force", action="store_true")
    command.add_argument("--cache-keys", help="file with the Actions cache keys, one per line")
    command.add_argument("--published", help="git ref of the suite's orphan branch")
    command = commands.add_parser("keep-unchanged")
    command.add_argument("dir")
    command.add_argument("--inputs", required=True)
    command = commands.add_parser("record-outputs")
    command.add_argument("dir")
    command.add_argument("--benchmark", required=True)
    command.add_argument("--inputs", required=True)
    args = parser.parse_args()

    if args.command == "files":
        print("\n".join(files(args.kind, *args.item)))
    elif args.command == "key":
        print(cache_key(args.kind, *args.item))
    elif args.command == "plan":
        run, total = plan(args)
        print(json.dumps({"run": run, "total": total}, separators=(",", ":")))
    elif args.command == "keep-unchanged":
        keep_unchanged(args)
    elif args.command == "record-outputs":
        record_outputs(args)


if __name__ == "__main__":
    sys.exit(main())
