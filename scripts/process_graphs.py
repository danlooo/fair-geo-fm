"""Shared rendering of openEO process graphs from their Jinja2 templates.

Each model directory keeps a ``process_graph.json.j2`` template with the graph
structure, ``config.json`` with the model metadata (its display ``name``,
``description``, optional ``runtime``, its model properties, ``parameters``,
``publication`` and ``links``) and, for models that run a UDF, ``udf.py`` with
the user-defined function. A graph built only from built-in openEO processes
needs neither ``udf.py`` nor a runtime. The template receives

- ``udf_json`` -- the UDF source as a JSON string literal, read from ``udf.py``
  (``""`` when the model has no UDF)
- ``config`` / ``config_json`` -- the parsed ``config.json`` and the same
  mapping as a JSON literal; the template copies it into its ``model`` entry so
  the published graph is independent of the separate config file
- ``runtime_url`` -- the dependency-archive URL, with ``#feature_deps``;
  empty when ``config.json`` declares no runtime
- ``weights_url`` -- the model-archive URL under ``weights/`` with the
  extraction alias from ``weights_archive_path``; empty when ``config.json``
  declares no ``weights_archive``
- ``process_graph_url`` -- where the rendered graph is published
- ``version`` -- the release the graph belongs to, or ``main`` for a branch
  render, so the graph identifies itself
- ``zenodo_url`` -- the public Zenodo record page serving the graph's release;
  empty for a staging render, which the template omits entirely
- ``model`` / ``runtime`` -- the directory name and runtime from ``config.json``

The rendered ``process_graph.json`` is generated from the template on demand
and in CI; it is not committed. ``build`` renders it and verifies the runtime
reference; the publish workflows write it for their target base URL.

The model's ``config.json`` is read and validated by ``model_config.py``,
the publication URLs come from ``urls.py`` and the model pages are rendered
by ``model_page.py``. These modules are imported by the build and publish
scripts; none is a standalone script.
"""

from __future__ import annotations

import copy
import json
import subprocess
from pathlib import Path

import jinja2

from model_config import (
    model_config,
    runtime_name,
    weights_archive_name,
    weights_archive_path,
)
from urls import process_graph_url, runtime_url, weights_archive_url


def template_env(**options) -> jinja2.Environment:
    """The Jinja2 environment every repository template is rendered with.

    ``StrictUndefined`` makes a misspelt variable fail the build instead of
    rendering as an empty string, as ``scripts/prepare-docs.mjs`` does for
    the templates it renders too. ``options`` add to the defaults, e.g.
    ``trim_blocks``.
    """
    return jinja2.Environment(
        keep_trailing_newline=True,
        autoescape=False,
        undefined=jinja2.StrictUndefined,
        **options,
    )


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


def documented_parameters(config: dict) -> list[dict]:
    """The openEO process parameters for the graph's top-level ``parameters``.

    ``config.json`` keeps one ``example`` per parameter and the parameter's
    openEO ``schema``; the graph ships the example the official way, as
    ``schema.examples``, so clients and validators see it without reading the
    site config. Examples are copied into a fresh schema, leaving ``config``
    (which the graph also embeds under ``model``) untouched.
    """
    parameters = []
    for parameter in config.get("parameters", []):
        # Validation reports malformed entries; skip them here so rendering
        # does not fail before the build can.
        if not isinstance(parameter, dict):
            continue
        entry = {
            "name": parameter.get("name", ""),
            "description": parameter.get("description", ""),
        }
        if not parameter.get("required"):
            entry["optional"] = True
            # Optional parameters are referenced by the graph, so a default is
            # what makes omitting them work; the ``default`` in config.json is
            # the markdown display string and cannot be used here.
            if "default_value" in parameter:
                entry["default"] = copy.deepcopy(parameter["default_value"])
        schema = copy.deepcopy(parameter.get("schema") or {})
        if "example" in parameter:
            schema["examples"] = [copy.deepcopy(parameter["example"])]
        entry["schema"] = schema
        parameters.append(entry)
    return parameters


def validate_process_id(process_dir: Path, graph: dict) -> list[str]:
    """The graph's id must be ``<model>_embeddings``; templates write it as
    ``{{ model }}_embeddings`` rather than spelling it out."""
    expected = f"{process_dir.name}_embeddings"
    if graph.get("id") != expected:
        return [
            f"{process_dir / 'process_graph.json.j2'}: id must be {expected!r} "
            '(write "{{ model }}_embeddings")'
        ]
    return []


def validate_parameter_usage(graph: dict) -> list[str]:
    """Check that every declared process parameter is actually referenced.

    A top-level ``parameters`` entry that no node reads is dead metadata, so
    the graph must consume each one through ``{"from_parameter": ...}``.
    """
    declared = [
        parameter.get("name")
        for parameter in graph.get("parameters") or []
        if isinstance(parameter, dict)
    ]
    used: set[object] = set()

    def walk(node: object) -> None:
        if isinstance(node, dict):
            reference = node.get("from_parameter")
            if isinstance(reference, str):
                used.add(reference)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(graph.get("process_graph"))
    return [
        f"parameter {name!r} is declared but never referenced with from_parameter"
        for name in declared
        if name not in used
    ]


def validate_sar_backscatter(process_dir: Path, graph: dict) -> list[str]:
    """Check every ``sar_backscatter`` node against ``config.json``.

    Each must use the configured coefficient and elevation model, and the
    elevation model must not be ``null``: that lets the back-end choose, and
    CDSE's choice, SRTMGL1, has no tiles north of 60 N.
    """
    config = model_config(process_dir)
    expected = {
        "coefficient": config.get("sar_backscatter_coefficient"),
        "elevation_model": config.get("sar_backscatter_elevation_model"),
    }
    problems = []

    def walk(node: object, path: str) -> None:
        if isinstance(node, dict):
            if node.get("process_id") == "sar_backscatter":
                arguments = node.get("arguments") or {}
                for argument, value in expected.items():
                    actual = arguments.get(argument)
                    if actual is None or actual != value:
                        key = f"sar_backscatter_{argument}"
                        problems.append(
                            f"{process_dir}: sar_backscatter node {path} has "
                            f"{argument}={actual!r}; set config.json "
                            f"'{key}' and render it with "
                            f"{{{{ config.{key} | tojson }}}}"
                        )
            for key, value in node.items():
                walk(value, f"{path}/{key}")
        elif isinstance(node, list):
            for index, value in enumerate(node):
                walk(value, f"{path}/{index}")

    walk(graph.get("process_graph"), "")
    return problems


def validate_runtime_reference(
    process_dir: Path, graph: dict, expected_archive_url: str | None = None
) -> list[str]:
    """Validate the ``runtime`` from ``config.json`` against ``runtimes/``.

    Also checks that the graph's ``default_job_options`` reference the archive
    of that runtime. A model without a runtime is fine, but it must not declare
    ``udf-dependency-archives``; a model without ``config.json`` yields no
    problem here because ``validate_model_config`` reports the missing file.
    """
    name = runtime_name(process_dir)
    archives = (graph.get("default_job_options") or {}).get(
        "udf-dependency-archives"
    ) or []
    if not name:
        if archives:
            return [
                f"{process_dir / 'config.json'}: declares "
                "udf-dependency-archives but sets no 'runtime'"
            ]
        return []

    if any(character.isspace() for character in name):
        return [
            f"{process_dir / 'config.json'}: expected a single runtime name, "
            f"found {name!r}"
        ]

    problems = []
    repo_root = process_dir.resolve().parent.parent
    if not (repo_root / "runtimes" / name).is_dir():
        problems.append(
            f"{process_dir / 'config.json'} refers to runtime {name!r}, "
            f"but runtimes/{name}/ does not exist"
        )

    if not archives:
        problems.append(
            f"{process_dir / 'config.json'}: default_job_options has no udf-dependency-archives"
        )
    elif expected_archive_url is not None and expected_archive_url not in archives:
        problems.append(
            f"default_job_options['udf-dependency-archives'] must use "
            f"{{{{ runtime_url }}}}, expected {expected_archive_url!r}, found: {archives}"
        )
    else:
        suffix = f"/runtimes/{name}.zip#feature_deps"
        if not any(archive.endswith(suffix) for archive in archives):
            problems.append(
                f"{process_dir / 'config.json'} names runtime {name!r}, but no URL in "
                f"default_job_options['udf-dependency-archives'] ends with {suffix!r}: "
                f"{archives}"
            )
    return problems


def validate_weights_reference(
    process_dir: Path, graph: dict, expected_archive_url: str | None = None
) -> list[str]:
    """Validate the optional ``weights_archive`` reference in the graph.

    The archive itself is a build artifact, so a missing ``weights/*.zip`` does
    not fail a render; publishing checks it separately. Here we only ensure the
    URL the template emits matches the model's declared archive and alias.
    """
    archive = weights_archive_name(process_dir)
    archives = (graph.get("default_job_options") or {}).get(
        "udf-dependency-archives"
    ) or []
    if not archive:
        return []

    alias = weights_archive_path(process_dir)
    suffix = f"/weights/{archive}.zip#{alias}"
    problems = []
    if expected_archive_url is not None:
        if expected_archive_url not in archives:
            problems.append(
                "default_job_options['udf-dependency-archives'] must use "
                f"'{{{{ weights_url }}}}', expected {expected_archive_url!r}, "
                f"found: {archives}"
            )
    elif not any(str(item).endswith(suffix) for item in archives):
        problems.append(
            f"{process_dir / 'config.json'} declares weights archive "
            f"{archive!r}, but no URL in default_job_options"
            f"['udf-dependency-archives'] ends with {suffix!r}: {archives}"
        )
    return problems


def render(
    process_dir: Path,
    base_url: str,
    version: str | None = None,
    zenodo_url: str | None = None,
) -> tuple[str, dict, str, str]:
    """Render ``process_graph.json.j2`` for ``base_url``.

    Returns ``(text, graph, graph_url, archive_url)``. ``text`` is canonical
    JSON (two-space indent, trailing newline), so it can be compared with the
    committed file.

    ``version`` and ``zenodo_url`` label the release the graph belongs to and
    are rendered into the graph so it identifies itself. ``version`` defaults
    to ``main`` and ``zenodo_url`` stays empty for a staging render, so the
    template omits it; ``publish-release.py`` passes the release tag and that
    version record instead.
    """
    process_dir = process_dir.resolve()
    template_path = process_dir / "process_graph.json.j2"
    if not template_path.is_file():
        raise SystemExit(
            f"{template_path} not found; process graphs are rendered from "
            "process_graph.json.j2"
        )
    # Models built only from built-in processes have no udf.py and no runtime.
    # The template still receives both variables, as empty values, so a shared
    # template can omit them.
    udf_path = process_dir / "udf.py"
    udf_source = udf_path.read_text(encoding="utf-8") if udf_path.is_file() else ""

    model = process_dir.name
    config = model_config(process_dir)
    runtime = config.get("runtime")
    runtime = runtime.strip() if isinstance(runtime, str) else ""

    archive_url = runtime_url(base_url, runtime) if runtime else ""
    weights = weights_archive_name(process_dir)
    weights_path = weights_archive_path(process_dir)
    weights_url = (
        weights_archive_url(base_url, weights, weights_path) if weights else ""
    )
    graph_url = process_graph_url(base_url, model)
    version = version or "main"
    zenodo_url = zenodo_url or ""

    # A template may extend or include another from its own directory or from
    # models/ (e.g. models/_frozen_embeddings.json.j2).
    environment = template_env(
        loader=jinja2.FileSystemLoader([process_dir, process_dir.parent])
    )
    rendered = environment.from_string(
        template_path.read_text(encoding="utf-8")
    ).render(
        udf_json=json.dumps(udf_source, ensure_ascii=False),
        # The graph copies these into its ``model`` entry, so the published
        # process_graph.json is self-contained and does not read config.json.
        config=config,
        config_json=json.dumps(config, indent=2, ensure_ascii=False),
        # Official openEO parameters, with each parameter's example moved into
        # its schema as ``examples`` (the openEO/JSON Schema way to ship them).
        parameters_json=json.dumps(
            documented_parameters(config), ensure_ascii=False
        ),
        runtime_url=archive_url,
        weights_url=weights_url,
        process_graph_url=graph_url,
        version=version,
        zenodo_url=zenodo_url,
        model=model,
        runtime=runtime,
    )

    graph = json.loads(rendered)
    text = json.dumps(graph, indent=2, ensure_ascii=False) + "\n"
    return text, graph, graph_url, archive_url


def git_commit(repo_root: Path = Path(__file__).resolve().parent.parent) -> str:
    """The checked-out commit of ``repo_root``, or ``""`` outside a git tree.

    Recorded next to benchmark results and previews, so a result names the
    code that produced it.
    """
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""
