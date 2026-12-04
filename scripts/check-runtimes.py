#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""Check that the runtime archives can be used together in one openEO job.

A job that runs a model's UDF and the benchmark's classifier UDF passes both
runtime archives in ``udf-dependency-archives`` (e.g. ``py311-onnx`` as
``feature_deps`` and ``py311-sklearn`` as ``sklearn_deps``). The back-end
extracts each into its own directory, but both UDFs can run in the same Python
worker, which imports a module only once from whichever directory comes first
on ``sys.path``. The archives can therefore only be merged safely if

- no package is shipped by two runtimes in different versions, and
- no two packages from different runtimes provide the same top-level module,
  unless they are the same distribution in the same version, and
- no archive ships a package that the UDF sandbox provides (any runtime's
  ``sandbox.txt``, e.g. numpy, scipy), which would shadow the sandbox's copy
  for every other UDF in the job.

The packages are read from each built ``runtimes/<runtime>/dependencies.zip``
(the ``*.dist-info`` metadata and ``RECORD`` of every distribution in it), so
transitive dependencies are covered. A runtime without a built archive falls
back to the ``name==version`` pins of its ``requirements.txt``; that only
covers transitive dependencies when the runtime installs with ``no-deps.txt``.

Usage:
    uv run scripts/check-runtimes.py
    uv run scripts/check-runtimes.py --require-archives   # what CI runs
"""

from __future__ import annotations

import argparse
import re
import sys
import zipfile
from dataclasses import dataclass, field
from email.parser import HeaderParser
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
RUNTIMES = REPO_ROOT / "runtimes"
PIN = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*==\s*([^\s;#]+)")


def normalize(name: str) -> str:
    """PEP 503 normalized distribution name."""
    return re.sub(r"[-_.]+", "-", name).lower()


@dataclass
class Runtime:
    name: str
    source: str
    # normalized distribution name -> version
    packages: dict[str, str] = field(default_factory=dict)
    # top-level module or package -> normalized distribution name
    modules: dict[str, str] = field(default_factory=dict)


def top_level(path: str, names: set[str]) -> str | None:
    """The importable top-level name of a file in an archive, if any.

    A directory without ``__init__.py`` is a namespace package (e.g.
    ``google``), which Python merges across ``sys.path`` entries, so several
    distributions can share it; it is not reported.
    """
    first = path.split("/", 1)[0]
    if not first or first.endswith((".dist-info", ".data")) or first == "__pycache__":
        return None
    if "/" not in path:
        if not first.endswith((".py", ".so", ".pyd")):
            return None
        return first.split(".", 1)[0]
    if f"{first}/__init__.py" not in names:
        return None
    return first


def from_archive(name: str, archive: Path) -> Runtime:
    runtime = Runtime(name, str(archive.relative_to(REPO_ROOT)))
    with zipfile.ZipFile(archive) as zf:
        names = zf.namelist()
        name_set = set(names)
        for metadata in (n for n in names if re.fullmatch(r"[^/]+\.dist-info/METADATA", n)):
            headers = HeaderParser().parsestr(zf.read(metadata).decode("utf-8", "replace"))
            package = normalize(headers["Name"])
            runtime.packages[package] = headers["Version"]
            record = metadata.rsplit("/", 1)[0] + "/RECORD"
            if record in names:
                for line in zf.read(record).decode("utf-8", "replace").splitlines():
                    module = top_level(line.split(",", 1)[0], name_set)
                    if module:
                        runtime.modules.setdefault(module, package)
        # Files no RECORD claims still shadow modules of the same name.
        for path in names:
            module = top_level(path, name_set)
            if module:
                runtime.modules.setdefault(module, f"(unrecorded file {path})")
    return runtime


def from_requirements(name: str, requirements: Path) -> Runtime:
    runtime = Runtime(name, str(requirements.relative_to(REPO_ROOT)))
    for line in requirements.read_text(encoding="utf-8").splitlines():
        match = PIN.match(line)
        if match:
            runtime.packages[normalize(match.group(1))] = match.group(2)
    return runtime


def sandbox_packages() -> dict[str, str]:
    """Packages the UDF sandbox provides, from every runtime's sandbox.txt."""
    provided = {}
    for path in sorted(RUNTIMES.glob("*/sandbox.txt")):
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.split("#", 1)[0].strip()
            if line:
                provided[normalize(re.split(r"[<>=!~\[; ]", line, maxsplit=1)[0])] = path.parent.name
    return provided


def load_runtimes(require_archives: bool) -> tuple[list[Runtime], list[str]]:
    runtimes, problems = [], []
    for directory in sorted(path for path in RUNTIMES.iterdir() if path.is_dir()):
        archive = directory / "dependencies.zip"
        requirements = directory / "requirements.txt"
        if archive.is_file():
            runtimes.append(from_archive(directory.name, archive))
        elif require_archives:
            problems.append(
                f"{directory.name}: {archive.relative_to(REPO_ROOT)} is not built; "
                "build it with scripts/create-python-dependency-archive.py"
            )
        elif requirements.is_file():
            if not (directory / "no-deps.txt").is_file():
                print(
                    f"warning: {directory.name}: no built archive, and requirements.txt "
                    "does not list transitive dependencies (no no-deps.txt)",
                    file=sys.stderr,
                )
            runtimes.append(from_requirements(directory.name, requirements))
    return runtimes, problems


def check(runtimes: list[Runtime]) -> list[str]:
    problems = []

    owners: dict[str, list[tuple[str, str]]] = {}
    for runtime in runtimes:
        for package, version in runtime.packages.items():
            owners.setdefault(package, []).append((runtime.name, version))
    for package, found in sorted(owners.items()):
        if len({version for _, version in found}) > 1:
            listed = ", ".join(f"{name} {version}" for name, version in found)
            problems.append(f"{package} is shipped in different versions: {listed}")

    providers: dict[str, list[tuple[str, str]]] = {}
    for runtime in runtimes:
        for module, package in runtime.modules.items():
            providers.setdefault(module, []).append((runtime.name, package))
    for module, found in sorted(providers.items()):
        if len({package for _, package in found}) > 1:
            listed = ", ".join(f"{name}: {package}" for name, package in found)
            problems.append(
                f"top-level module {module!r} comes from different distributions: {listed}"
            )

    provided = sandbox_packages()
    for runtime in runtimes:
        for package in sorted(set(runtime.packages) & set(provided)):
            problems.append(
                f"{runtime.name} ships {package} {runtime.packages[package]}, which the UDF "
                f"sandbox provides (runtimes/{provided[package]}/sandbox.txt); it would "
                "shadow the sandbox's copy for every UDF in the job"
            )
    return problems


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--require-archives",
        action="store_true",
        help="fail when a runtime has no built dependencies.zip (instead of reading its pins)",
    )
    args = parser.parse_args()

    runtimes, problems = load_runtimes(args.require_archives)
    problems += check(runtimes)
    for runtime in runtimes:
        print(f"{runtime.name}: {len(runtime.packages)} packages from {runtime.source}")
    counts: dict[str, int] = {}
    for runtime in runtimes:
        for package in runtime.packages:
            counts[package] = counts.get(package, 0) + 1
    shared = sorted(package for package, count in counts.items() if count > 1)
    if shared:
        print(f"shared in the same version: {', '.join(shared)}")
    if problems:
        print("\nthe runtime archives cannot be merged in one job:", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        raise SystemExit(1)
    print("the runtime archives can be merged in one job")


if __name__ == "__main__":
    main()
