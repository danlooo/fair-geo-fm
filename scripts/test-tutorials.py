#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = ["openeo"]
# ///
"""Run the code shown on every tutorial page (``guide/tutorials/<id>/``).

A page is executed as a reader follows it, in a fresh temporary folder:

- the packages of its ``pip install`` block are installed (``uv run --with``);
- every file it includes with ``<<< ./<file>`` is written to the folder;
- its ``python`` blocks run in order as one session, with the interactive
  login replaced by the client-credentials flow (``OPENEO_AUTH_METHOD``) and
  plots drawn without a display (``MPLBACKEND=Agg``).

The page's ``{{ files_url }}`` and ``{{ site_url }}`` are filled in as on the
staging site (``--files-url``, ``--site-url``), where the release's files are
before its Zenodo record exists.

A ``python`` block whose functions are all defined in an included file (e.g. a
new ``make_classifier()`` for ``udf.py``) is a variant: it is applied to that
file, its imports added after the file's own, and the session runs again.

With ``--output-dir``, every figure that ``plt.show()`` displays is saved as
``<output-dir>/<tutorial>/figure_<n>.png``, numbered in the order the page
shows them (the page's code first, then each variant). The page embeds them
with ``<TutorialFigure src="figure_<n>.png" alt="..." />``; ``.github/workflows/_tutorials.yml``
publishes them on the ``tutorial-figures`` branch, which
``scripts/prepare-docs.mjs`` serves next to the page. A failed tutorial keeps
no figures.

When a CDSE batch job of a run fails, every log entry of the job is printed
(the client shows only error entries, often none), and the run is repeated up
to ``--attempts`` times in all: CDSE fails jobs now and then before they
start, with nothing in their logs.

Needs OPENEO_AUTH_CLIENT_ID and OPENEO_AUTH_CLIENT_SECRET (see
CONTRIBUTING.md). Every run submits batch jobs on CDSE.

Usage:
    uv run scripts/test-tutorials.py                     # every tutorial
    uv run scripts/test-tutorials.py --tutorial grassland
    uv run scripts/test-tutorials.py --output-dir tutorials-output
    uv run scripts/test-tutorials.py --dry-run           # print, submit nothing
"""

from __future__ import annotations

import argparse
import ast
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TUTORIALS = REPO_ROOT / "guide" / "tutorials"

BLOCK = re.compile(r"^```(\w+)\n(.*?)^```", re.S | re.M)
FAILED_JOB = re.compile(r"Batch job '(j-[\w-]+)' didn't finish successfully")
BACKEND = "https://openeo.dataspace.copernicus.eu"
VARIABLE = re.compile(r"\{\{\s*(\w+)\s*\}\}")
STAGING_URL = "https://danlooo.github.io/fair-geo-fm/main"
INCLUDE = re.compile(r"^<<< \./([\w./-]+?)(?:\{\w+\})?$", re.M)

# Prepended to the session with --output-dir: plt.show() saves each open
# figure to $TUTORIAL_FIGURES/figure_<n>.png, continuing the numbering of the
# earlier runs of the page.
SAVE_FIGURES = """\
try:
    import matplotlib.pyplot as _plt
except ImportError:
    _plt = None
if _plt is not None:
    import os as _os

    def _show(*args, **kwargs):
        folder = _os.environ["TUTORIAL_FIGURES"]
        for number in _plt.get_fignums():
            count = sum(name.endswith(".png") for name in _os.listdir(folder))
            path = _os.path.join(folder, f"figure_{count + 1}.png")
            _plt.figure(number).savefig(path, dpi=150, bbox_inches="tight")
        _plt.close("all")

    _plt.show = _show

"""


def tutorial_ids() -> list[str]:
    return sorted(
        path.name
        for path in TUTORIALS.iterdir()
        if path.is_dir() and any((path / name).is_file() for name in ("index.md", "index.md.j2"))
    )


def page(tutorial: str, values: dict[str, str]) -> str:
    """The page's Markdown with its URL variables filled in, as prepare-docs.mjs
    renders them."""
    for name in ("index.md.j2", "index.md"):
        file = TUTORIALS / tutorial / name
        if file.is_file():
            return VARIABLE.sub(lambda match: values.get(match[1], match[0]), file.read_text(encoding="utf-8"))
    raise SystemExit(f"{tutorial}: no index.md or index.md.j2")


def packages(text: str) -> list[str]:
    for language, code in BLOCK.findall(text):
        if language in ("sh", "bash") and code.strip().startswith("pip install"):
            return shlex.split(code.strip())[2:]
    raise SystemExit("no `pip install` block on the page")


def defined_functions(source: str) -> dict[str, ast.FunctionDef]:
    return {
        node.name: node
        for node in ast.parse(source).body
        if isinstance(node, ast.FunctionDef)
    }


def apply_variant(source: str, variant: str) -> str:
    """``source`` with the variant's functions replaced and its imports added
    after the last top-level import of ``source``."""
    tree = ast.parse(variant)
    lines = source.splitlines(keepends=True)
    targets = defined_functions(source)
    # Replace from the bottom, so earlier line numbers stay valid.
    for node in sorted(
        (node for node in tree.body if isinstance(node, ast.FunctionDef)),
        key=lambda node: targets[node.name].lineno,
        reverse=True,
    ):
        old = targets[node.name]
        new = ast.get_source_segment(variant, node) + "\n"
        lines[old.lineno - 1 : old.end_lineno] = [new]
    imports = [
        ast.get_source_segment(variant, node) + "\n"
        for node in tree.body
        if isinstance(node, (ast.Import, ast.ImportFrom))
    ]
    last_import = max(
        node.end_lineno
        for node in ast.parse(source).body
        if isinstance(node, (ast.Import, ast.ImportFrom))
    )
    lines[last_import:last_import] = imports
    return "".join(lines)


def run_session(
    folder: Path,
    session: str,
    requirements: list[str],
    dry_run: bool,
    figures: Path | None,
    attempts: int = 1,
) -> None:
    if figures is not None:
        session = SAVE_FIGURES + session
    (folder / "session.py").write_text(session, encoding="utf-8")
    if dry_run:
        for file in sorted(folder.iterdir()):
            print(f"--- {file.name}\n{file.read_text(encoding='utf-8')}")
        print(f"--- requirements: {requirements}")
        return
    command = ["uv", "run", "--no-project", "--isolated"]
    for requirement in requirements:
        command += ["--with", requirement]
    command += ["python", "session.py"]
    environment = {
        **os.environ,
        "OPENEO_AUTH_METHOD": "client_credentials",
        "MPLBACKEND": "Agg",
    }
    if figures is not None:
        environment["TUTORIAL_FIGURES"] = str(figures)
    for attempt in range(1, attempts + 1):
        saved = set(figures.glob("*.png")) if figures is not None else set()
        output = run_and_echo(command, folder, environment)
        if output is None:
            return
        failed_jobs = FAILED_JOB.findall(output)
        for job_id in failed_jobs:
            print_job_logs(job_id)
        if figures is not None:
            for figure in set(figures.glob("*.png")) - saved:
                figure.unlink()
        if not failed_jobs or attempt == attempts:
            raise subprocess.CalledProcessError(1, command)
        print(f"CDSE job {', '.join(failed_jobs)} failed; running again ({attempt + 1}/{attempts})", flush=True)


def run_and_echo(command: list[str], folder: Path, environment: dict) -> str | None:
    """Run the session, echoing its output; None if it succeeded, else the output."""
    lines = []
    with subprocess.Popen(
        command,
        cwd=folder,
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    ) as process:
        for line in process.stdout:
            print(line, end="", flush=True)
            lines.append(line)
    return None if process.returncode == 0 else "".join(lines)


def print_job_logs(job_id: str) -> None:
    """Every log entry of a failed CDSE job, with the session's credentials."""
    import openeo

    try:
        connection = openeo.connect(BACKEND)
        connection.authenticate_oidc_client_credentials(
            client_id=os.environ["OPENEO_AUTH_CLIENT_ID"],
            client_secret=os.environ["OPENEO_AUTH_CLIENT_SECRET"],
            provider_id=os.environ.get("OPENEO_AUTH_PROVIDER_ID") or None,
        )
        job = connection.job(job_id)
        try:
            entries = job.logs(audience="all")
        except Exception:  # noqa: BLE001 - not every back-end knows audience
            entries = job.logs()
    except Exception as error:  # noqa: BLE001 - logs are diagnostic only
        print(f"could not fetch the logs of {job_id}: {error}", flush=True)
        return
    print(f"--- logs of {job_id} ({len(entries)} entries)", flush=True)
    for entry in entries:
        print(f"{entry.get('level', '')} {entry.get('message', '')}", flush=True)


def test(
    tutorial: str,
    values: dict[str, str],
    dry_run: bool = False,
    output_dir: Path | None = None,
    attempts: int = 1,
) -> None:
    text = page(tutorial, values)
    requirements = packages(text)
    files = {
        name: (TUTORIALS / tutorial / name).read_text(encoding="utf-8")
        for name in INCLUDE.findall(text)
    }
    session, variants = [], []
    for language, code in BLOCK.findall(text):
        if language != "python":
            continue
        if unknown := VARIABLE.findall(code):
            raise SystemExit(f"{tutorial}: unknown template variables in the code: {unknown}")
        functions = [
            node.name for node in ast.parse(code).body if isinstance(node, ast.FunctionDef)
        ]
        owner = [
            name
            for name, source in files.items()
            if name.endswith(".py") and functions and set(functions) <= defined_functions(source).keys()
        ]
        if owner:
            variants.append((owner[0], code))
        else:
            session.append(code)
    if not session:
        raise SystemExit(f"{tutorial}: no python blocks")
    code = "\n".join(session)

    figures = None
    if output_dir is not None and not dry_run:
        figures = (output_dir / tutorial).resolve()
        shutil.rmtree(figures, ignore_errors=True)
        figures.mkdir(parents=True)

    with tempfile.TemporaryDirectory(prefix=f"tutorial-{tutorial}-") as tmp:
        folder = Path(tmp)
        for name, source in files.items():
            (folder / name).write_text(source, encoding="utf-8")
        try:
            print(f"[{tutorial}] running the page's code", flush=True)
            run_session(folder, code, requirements, dry_run, figures, attempts)
            for name, variant in variants:
                print(f"[{tutorial}] running again with the variant of {name}", flush=True)
                (folder / name).write_text(apply_variant(files[name], variant), encoding="utf-8")
                run_session(folder, code, requirements, dry_run, figures, attempts)
        except BaseException:
            if figures is not None:
                shutil.rmtree(figures, ignore_errors=True)
            raise
    if figures is not None:
        count = len(list(figures.glob("*.png")))
        print(f"[{tutorial}] saved {count} figure(s) to {figures}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--tutorial",
        action="append",
        dest="tutorials",
        choices=tutorial_ids(),
        help="tutorial id (directory under guide/tutorials); repeatable; default: all",
    )
    parser.add_argument(
        "--files-url",
        default=STAGING_URL,
        help="value of {{ files_url }}: where the process graphs and runtimes are (default: staging)",
    )
    parser.add_argument(
        "--site-url",
        default=STAGING_URL,
        help="value of {{ site_url }}: the documentation site's version (default: staging)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        help="save the figures plt.show() displays to <output-dir>/<tutorial>/figure_<n>.png",
    )
    parser.add_argument(
        "--attempts",
        type=int,
        default=2,
        help="runs in all when a CDSE batch job fails (default: 2)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the files and code each run would use, without running them",
    )
    args = parser.parse_args()
    for name in () if args.dry_run else ("OPENEO_AUTH_CLIENT_ID", "OPENEO_AUTH_CLIENT_SECRET"):
        if not os.environ.get(name):
            raise SystemExit(f"{name} must be set")
    failed = []
    for tutorial in args.tutorials or tutorial_ids():
        try:
            values = {"files_url": args.files_url.rstrip("/"), "site_url": args.site_url.rstrip("/")}
            test(tutorial, values, args.dry_run, args.output_dir, args.attempts)
        except (subprocess.CalledProcessError, SystemExit) as error:
            print(f"[{tutorial}] FAILED: {error}", file=sys.stderr)
            failed.append(tutorial)
    if failed:
        raise SystemExit(f"failed tutorials: {', '.join(failed)}")


if __name__ == "__main__":
    main()
