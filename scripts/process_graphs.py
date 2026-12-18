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

Publication URLs are themselves Jinja2 templates so a plain GitHub Pages
deployment and a Zenodo release produce the same layout from one base URL:

    normal publish   https://danlooo.github.io/fair-geo-fm/main
    Zenodo release   https://zenodo.org/records/<record-id>/files

The rendered ``process_graph.json`` is generated from the template on demand
and in CI; it is not committed. ``build`` renders it and verifies the runtime
reference; the publish workflows write it for their target base URL.

Model documentation pages are rendered from the shared ``models/model.md.j2``
template with the same base URL so the copy-paste examples point at the graph
of the same publication target. For a Zenodo release the files live under the
record URL while the page itself stays on the documentation site, so
``render_readme`` takes the documentation base URL separately. The page header
also advertises the release it documents through ``release_version``,
``release_url`` and ``doi``, so every release page links its own version record
and DOI instead of a hardcoded one. A preview render has no DOI and therefore
no header.

This module is imported by ``build-process-graph.py`` and
``publish-release.py``; it is not a standalone script.
"""

from __future__ import annotations

import copy
import json
import re
import subprocess
from pathlib import Path

import jinja2

import project_citation

# Root of the documentation site. Kept in sync with
# docs/.vitepress/config.mjs (base: "/fair-geo-fm/") and with
# scripts/prepare-docs.mjs.
SITE_BASE_URL = "https://danlooo.github.io/fair-geo-fm"
# Where ``_site.yml`` serves the default branch.
DEFAULT_BASE_URL = f"{SITE_BASE_URL}/main"
# External STAC browser. Its /external/ route takes the target URL without the
# scheme, so model pages can link the Item in the browser instead of raw JSON.
STAC_BROWSER_BASE = "https://browser.moregeo.it/external/"
# Concept (root) DOI of the fair-geo-fm record. Every release is published as a
# new version of this record, so the concept DOI always resolves to the latest
# version. The doi of CITATION.cff (scripts/project_citation.py).
CONCEPT_DOI = project_citation.concept_doi()

# Every model's documentation and graph examples should point at the same
# place and year, so the site shows one consistent region everywhere. The
# values stay in each ``config.json`` (a model directory is self-contained and
# its config is published verbatim), and this mapping is the single source the
# build validates them against.
SHARED_EXAMPLES: dict[str, object] = {
    "spatial_extent": {
        "west": 11.55,
        "south": 50.88,
        "east": 11.65,
        "north": 50.96,
    },
    "temporal_extent": ["2024-01-01", "2025-01-01"],
}

# How a model is distributed: an archive of precomputed embedding tiles, or
# weights the process graph loads to compute embeddings on demand.
MODEL_TYPES = {"frozen embeddings", "weights"}

# Radiometric correction coefficients openEO's sar_backscatter proposal defines.
# Backends implement a subset: CDSE, for example, currently only accepts
# sigma0-ellipsoid. A model that loads Sentinel-1 names its coefficient in
# config.json so the graph template and the model page cannot disagree.
SAR_BACKSCATTER_COEFFICIENTS = {
    "beta0",
    "sigma0-ellipsoid",
    "sigma0-terrain",
    "gamma0-ellipsoid",
    "gamma0-terrain",
}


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


RUNTIME_URL_TEMPLATE = jinja2.Template(
    "{{ base_url }}/runtimes/{{ runtime }}.zip#feature_deps"
)
# Model weights that are too large for the repository but are published with
# each release, such as an exported ONNX encoder. The archive extracts to the
# alias in `weights_archive_path` inside the UDF working directory.
WEIGHTS_URL_TEMPLATE = jinja2.Template(
    "{{ base_url }}/weights/{{ archive }}.zip#{{ path }}"
)
PROCESS_GRAPH_URL_TEMPLATE = jinja2.Template(
    "{{ base_url }}/models/{{ model }}/process_graph.json"
)
README_URL_TEMPLATE = jinja2.Template(
    "{{ base_url }}/models/{{ model }}/README.md"
)


def model_config(process_dir: Path) -> dict:
    """The model's ``config.json``, or an empty mapping when absent.

    The file is the single source of truth for the model's display ``name``,
    ``description``, ``runtime``, ``type``, ``architecture``, ``input_sources``,
    ``spatial_extent``/``temporal_extent``, ``spatial_resolution``/
    ``temporal_resolution``, ``dimensions`` (optionally with
    ``dimensions_label``), optionally
    ``sar_backscatter_coefficient`` and ``sar_backscatter_elevation_model``
    (models that read Sentinel-1) and the
    ``parameters``, ``publication`` and ``links`` sections of its
    documentation page.
    """
    config_file = process_dir / "config.json"
    if not config_file.is_file():
        return {}
    try:
        config = json.loads(config_file.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise SystemExit(f"{config_file}: invalid JSON: {error}") from error
    if not isinstance(config, dict):
        raise SystemExit(f"{config_file}: expected a JSON object")
    if isinstance(config.get("parameters"), list):
        config["parameters"] = [
            with_display_default(parameter) if isinstance(parameter, dict) else parameter
            for parameter in config["parameters"]
        ]
    return config


def discover_models(repo_root: Path, selected: list[str] | None) -> list[Path]:
    """Model directories that have both a config and a graph template."""
    models = [
        path
        for path in sorted((repo_root / "models").iterdir())
        if path.is_dir()
        and (path / "config.json").is_file()
        and (path / "process_graph.json.j2").is_file()
    ]
    if selected:
        known = {path.name for path in models}
        unknown = sorted(set(selected) - known)
        if unknown:
            raise SystemExit(f"unknown model(s): {', '.join(unknown)}")
        models = [path for path in models if path.name in selected]
    if not models:
        raise SystemExit("no model directories with a process graph template found")
    return models


def parameter_values(config: dict) -> dict:
    """The example values the documentation shows for a model.

    Required parameters carry an ``example``; optional ones a
    ``default_value``. The values are published in the process graph's
    parameter schemas as well, but reading them from ``config.json`` keeps the
    smoke test on the same values a user copies from the model page.
    """
    values = {}
    for parameter in config.get("parameters", []):
        name = parameter["name"]
        if "example" in parameter:
            values[name] = parameter["example"]
        elif "default_value" in parameter:
            values[name] = parameter["default_value"]
        elif parameter.get("required"):
            raise ValueError(f"required parameter {name!r} has no example")
    return values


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


def display_default(parameter: dict) -> str:
    """The Markdown shown in a parameter table's Default column.

    Derived from ``default_value``: ``—`` without one, each list item in
    backticks, otherwise the value in backticks. Mirrors ``displayDefault``
    in ``scripts/prepare-docs.mjs``.
    """
    if "default_value" not in parameter:
        return "\u2014"
    value = parameter["default_value"]
    items = value if isinstance(value, list) else [value]
    return ", ".join(
        f"`{item}`" if isinstance(item, str) else f"`{json.dumps(item)}`"
        for item in items
    )


def with_display_default(parameter: dict) -> dict:
    """``parameter`` with its derived ``default`` after ``required``.

    The key sits where config.json used to spell it out by hand, so the
    ``model`` entry the graph embeds keeps its layout.
    """
    result = {}
    for key, value in parameter.items():
        if key == "default":
            continue
        result[key] = value
        if key == "required":
            result["default"] = display_default(parameter)
    result.setdefault("default", display_default(parameter))
    return result


def model_tags(config: dict, *, include_multimodal: bool = True) -> list[str]:
    """Badge tags derived from the model properties.

    The tags summarize the properties table on the catalogue card and are
    repeated unchanged on the model page, so a model shows the same badges in
    the catalogue and on its page. A ``tags`` key in ``config.json`` is
    ignored; ``validate_model_config`` rejects it.
    Mirrors ``autoTags`` in ``scripts/prepare-docs.mjs``.

    ``include_multimodal`` is false for the STAC Item, which publishes the
    modality as the explicit ``fairgeofm:multimodal`` boolean instead.
    """
    tags: list[str] = []

    def add(value: object) -> None:
        if isinstance(value, str) and value.strip() and value.strip() not in tags:
            tags.append(value.strip())

    add(config.get("type"))
    add(config.get("dimensions_label"))
    dimensions = config.get("dimensions")
    if (
        isinstance(dimensions, list)
        and dimensions
        and all(
            isinstance(dimension, int) and not isinstance(dimension, bool)
            for dimension in dimensions
        )
    ):
        add(f"{max(dimensions)}-dim")
    add(config.get("spatial_resolution"))
    add(config.get("temporal_resolution"))
    if include_multimodal and config.get("multimodal") is True:
        add("multimodal")
    return tags


_R_IDENTIFIER = re.compile(r"^[A-Za-z.][A-Za-z0-9._]*$")


def example_literals(value: object) -> dict[str, str]:
    """Render one JSON example value as a literal for every usage language.

    ``config.json`` stores a parameter's example once, as plain JSON, so the
    documentation template can show the same value in the Web editor (JSON),
    Python and R snippets. JSON object/array syntax is also valid Python; R
    needs its own ``list(...)`` form, hence the derivation.
    """
    return {
        "example_json": json.dumps(
            value, ensure_ascii=False, separators=(", ", ": ")
        ),
        "example_python": _python_literal(value),
        "example_r": _r_literal(value),
    }


def _python_literal(value: object) -> str:
    if isinstance(value, dict):
        return "{" + ", ".join(
            f"{_python_literal(key)}: {_python_literal(item)}"
            for key, item in value.items()
        ) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(_python_literal(item) for item in value) + "]"
    if isinstance(value, bool):
        return "True" if value else "False"
    if value is None:
        return "None"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    return repr(value)


def _r_literal(value: object) -> str:
    if isinstance(value, dict):
        return "list(" + ", ".join(
            f"{_r_name(key)} = {_r_literal(item)}"
            for key, item in value.items()
        ) + ")"
    if isinstance(value, list):
        return "list(" + ", ".join(_r_literal(item) for item in value) + ")"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if value is None:
        return "NULL"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    return repr(value)


def _r_name(key: str) -> str:
    return key if _R_IDENTIFIER.match(key) else f"`{key}`"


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


def runtime_name(process_dir: Path) -> str:
    """The single runtime named by ``config.json``, or ``""`` when absent."""
    runtime = model_config(process_dir).get("runtime")
    return runtime.strip() if isinstance(runtime, str) else ""


def weights_archive_name(process_dir: Path) -> str:
    """The model archive published under ``weights/``, or ``""`` when absent.

    A weights archive is optional: models that download a checkpoint at runtime
    (TESSERA, Prithvi) and models that load precomputed embeddings do not use
    one. TerraMind's ONNX encoder is too large for git but is published next to
    the runtime archives, so its model directory names it here.
    """
    archive = model_config(process_dir).get("weights_archive")
    return archive.strip() if isinstance(archive, str) else ""


def weights_archive_path(process_dir: Path) -> str:
    """Extraction directory alias for ``weights_archive`` (URL fragment)."""
    path = model_config(process_dir).get("weights_archive_path")
    return path.strip() if isinstance(path, str) else "weights"


def weights_archive_url(
    base_url: str, archive: str, path: str = "weights"
) -> str:
    return WEIGHTS_URL_TEMPLATE.render(
        base_url=base_url.rstrip("/"), archive=archive, path=path
    )


def validate_model_config(process_dir: Path) -> list[str]:
    """Validate the model metadata in ``config.json``.

    The README template reads every field, so a missing or mistyped one would
    either break the render or publish an empty section.
    """
    config_file = process_dir / "config.json"
    if not config_file.is_file():
        return [
            f"{config_file} is required; it names the runtime and describes "
            "the model in the catalogue"
        ]

    config = model_config(process_dir)
    problems = []
    for key in ("name", "description"):
        if not isinstance(config.get(key), str) or not config[key].strip():
            problems.append(f"{config_file}: '{key}' must be a non-empty string")
    # The runtime is optional: a graph built only from built-in openEO
    # processes needs no dependency archive.
    if "runtime" in config and (
        not isinstance(config["runtime"], str) or not config["runtime"].strip()
    ):
        problems.append(
            f"{config_file}: 'runtime' must be a non-empty string when set"
        )
    if "warning" in config and (
        not isinstance(config["warning"], str) or not config["warning"].strip()
    ):
        problems.append(
            f"{config_file}: 'warning' must be a non-empty string when set"
        )
    raw = json.loads(config_file.read_text(encoding="utf-8"))
    for index, parameter in enumerate(raw.get("parameters") or []):
        if isinstance(parameter, dict) and "default" in parameter:
            problems.append(
                f"{config_file}: parameters[{index}].default is derived from "
                "default_value; remove it"
            )
    if not re.fullmatch(r"\w+", process_dir.name):
        problems.append(
            f"{process_dir}: the directory name is the model id and must "
            "match ^\\w+$ (it names the process <model>_embeddings)"
        )
    if "tags" in config:
        problems.append(
            f"{config_file}: 'tags' is generated from the model properties; "
            "remove it"
        )
    if "weights_archive" in config:
        archive = config["weights_archive"]
        if not isinstance(archive, str) or not archive.strip():
            problems.append(
                f"{config_file}: 'weights_archive' must be a non-empty string "
                "when set"
            )
        elif (
            archive != archive.strip()
            or "/" in archive
            or "\\" in archive
            or any(character.isspace() for character in archive)
        ):
            problems.append(
                f"{config_file}: 'weights_archive' must be a single archive "
                f"file name without whitespace or slashes, got {archive!r}"
            )
    if "weights_archive_path" in config:
        path = config["weights_archive_path"]
        if not isinstance(path, str) or not path.strip():
            problems.append(
                f"{config_file}: 'weights_archive_path' must be a non-empty "
                "string when set"
            )
        elif "weights_archive" not in config:
            problems.append(
                f"{config_file}: 'weights_archive_path' requires "
                "'weights_archive'"
            )
    # The archive is exported from a Hugging Face checkpoint pinned to a
    # commit (scripts/export-weights.sh), never a mutable branch.
    revision = config.get("weights_revision")
    if "weights_archive" in config and not (
        isinstance(revision, str) and re.fullmatch(r"[0-9a-f]{40}", revision)
    ):
        problems.append(
            f"{config_file}: 'weights_revision' must be the 40-character "
            "Hugging Face commit the archive is exported from"
        )
    elif "weights_revision" in config and "weights_archive" not in config:
        problems.append(
            f"{config_file}: 'weights_revision' requires 'weights_archive'"
        )
    # A model that loads Sentinel-1 names the sar_backscatter coefficient in
    # config.json; the graph template and the model page read it from there.
    if "sar_backscatter_coefficient" in config:
        coefficient = config["sar_backscatter_coefficient"]
        if (
            not isinstance(coefficient, str)
            or coefficient not in SAR_BACKSCATTER_COEFFICIENTS
        ):
            problems.append(
                f"{config_file}: 'sar_backscatter_coefficient' must be one of "
                f"{sorted(SAR_BACKSCATTER_COEFFICIENTS)}, got {coefficient!r}"
            )
    # ... and the elevation model, so that the back-end does not choose one:
    # CDSE's default, SRTMGL1, ends at 60 N and fails north of it.
    has_coefficient = "sar_backscatter_coefficient" in config
    elevation_model = config.get("sar_backscatter_elevation_model")
    if has_coefficient and (
        not isinstance(elevation_model, str) or not elevation_model.strip()
    ):
        problems.append(
            f"{config_file}: 'sar_backscatter_elevation_model' must be a "
            "non-empty collection id (e.g. 'COPERNICUS_30') when "
            "'sar_backscatter_coefficient' is set"
        )
    if "sar_backscatter_elevation_model" in config and not has_coefficient:
        problems.append(
            f"{config_file}: 'sar_backscatter_elevation_model' requires "
            "'sar_backscatter_coefficient'"
        )

    # The properties table on the model page renders these four fields, so a
    # missing or mistyped one would either break the page or misstate coverage.
    if config.get("type") not in MODEL_TYPES:
        problems.append(
            f"{config_file}: 'type' must be one of {sorted(MODEL_TYPES)}"
        )
    architecture = config.get("architecture")
    if not isinstance(architecture, str) or not architecture.strip():
        problems.append(
            f"{config_file}: 'architecture' must be a non-empty string"
        )
    # The same value is published as mlm:architecture in the STAC Item; keep
    # the page tag and the Item from disagreeing.
    stac_file = process_dir / "stac.json"
    if isinstance(architecture, str) and stac_file.is_file():
        try:
            stac = json.loads(stac_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            stac = {}
        for key, source in (
            ("id", "the directory name"),
            ("title", "config.json name"),
            ("bbox", "config.json spatial_extent"),
        ):
            if key in stac:
                problems.append(
                    f"{stac_file}: '{key}' is derived from {source}; remove it"
                )
        expected = (stac.get("properties") or {}).get("mlm:architecture")
        if expected is not None and expected != architecture:
            problems.append(
                f"{config_file}: 'architecture' must match stac.json "
                f"mlm:architecture {expected!r}"
            )
    sources = config.get("input_sources")
    if (
        not isinstance(sources, list)
        or not sources
        or any(not isinstance(source, str) or not source.strip() for source in sources)
    ):
        problems.append(
            f"{config_file}: 'input_sources' must be a non-empty list of "
            "non-empty strings"
        )
    multimodal = config.get("multimodal")
    if multimodal is not None and not isinstance(multimodal, bool):
        problems.append(f"{config_file}: 'multimodal' must be a boolean")
    bbox = config.get("spatial_extent")
    if (
        not isinstance(bbox, list)
        or len(bbox) != 4
        or any(
            isinstance(value, bool) or not isinstance(value, (int, float))
            for value in bbox
        )
    ):
        problems.append(
            f"{config_file}: 'spatial_extent' must be a [west, south, east, north] "
            "array of numbers"
        )
    elif not (-180 <= bbox[0] <= bbox[2] <= 180 and -90 <= bbox[1] <= bbox[3] <= 90):
        problems.append(
            f"{config_file}: 'spatial_extent' must satisfy "
            "-180 <= west <= east <= 180 and -90 <= south <= north <= 90"
        )
    temporal = config.get("temporal_extent")
    if (
        not isinstance(temporal, list)
        or len(temporal) != 2
        or any(not isinstance(value, str) or not value.strip() for value in temporal)
    ):
        problems.append(
            f"{config_file}: 'temporal_extent' must be a [start, end] array of "
            "non-empty strings"
        )
    elif temporal[0] > temporal[1]:
        problems.append(f"{config_file}: 'temporal_extent' start is after its end")
    resolution = config.get("spatial_resolution")
    if not isinstance(resolution, str) or not resolution.strip():
        problems.append(
            f"{config_file}: 'spatial_resolution' must be a non-empty string"
        )
    temporal_resolution = config.get("temporal_resolution")
    if (
        not isinstance(temporal_resolution, str)
        or not temporal_resolution.strip()
    ):
        problems.append(
            f"{config_file}: 'temporal_resolution' must be a non-empty string"
        )
    dimensions = config.get("dimensions")
    if (
        not isinstance(dimensions, list)
        or not dimensions
        or any(
            isinstance(value, bool) or not isinstance(value, int) or value <= 0
            for value in dimensions
        )
    ):
        problems.append(
            f"{config_file}: 'dimensions' must be a non-empty list of positive "
            "integers"
        )
    elif dimensions != sorted(set(dimensions)):
        problems.append(
            f"{config_file}: 'dimensions' must be unique and in ascending order"
        )
    if "dimensions_label" in config and (
        not isinstance(config["dimensions_label"], str)
        or not config["dimensions_label"].strip()
    ):
        problems.append(
            f"{config_file}: 'dimensions_label' must be a non-empty string when set"
        )

    parameters = config.get("parameters")
    if not isinstance(parameters, list):
        problems.append(f"{config_file}: 'parameters' must be a list")
    else:
        for index, parameter in enumerate(parameters):
            where = f"{config_file}: parameters[{index}]"
            if not isinstance(parameter, dict):
                problems.append(f"{where} must be an object")
                continue
            for key in ("name", "default", "description"):
                value = parameter.get(key)
                if not isinstance(value, str) or not value.strip():
                    problems.append(f"{where}.{key} must be a non-empty string")
            # The graph declares every parameter in its official openEO
            # ``parameters`` array from this JSON Schema.
            if not isinstance(parameter.get("schema"), dict):
                problems.append(f"{where}.schema must be an object")
            required = parameter.get("required")
            if not isinstance(required, bool):
                problems.append(f"{where}.required must be a boolean")
            # The usage examples render one argument per required parameter
            # from this value, so a required parameter without one cannot be
            # documented.
            if required and "example" not in parameter:
                problems.append(
                    f"{where}.example is required for a required parameter"
                )
            # Keep the shared spatial and temporal example uniform across
            # models; the values live in each config.json, so without this
            # check they drift one model at a time.
            shared = SHARED_EXAMPLES.get(parameter.get("name"))
            if shared is not None and parameter.get("example") != shared:
                problems.append(
                    f"{where}.example must match the shared example {shared!r}"
                )
            # The graph passes every parameter by reference, so an optional
            # parameter needs a real default to fall back to when omitted.
            if required is False and "default_value" not in parameter:
                problems.append(
                    f"{where}.default_value is required for an optional parameter"
                )

    publication = config.get("publication")
    if not isinstance(publication, dict):
        problems.append(f"{config_file}: 'publication' must be an object")
    else:
        for key in ("title", "url", "citation", "abstract"):
            value = publication.get(key)
            if not isinstance(value, str) or not value.strip():
                problems.append(
                    f"{config_file}: publication.{key} must be a non-empty string"
                )

    links = config.get("links")
    if not isinstance(links, list):
        problems.append(f"{config_file}: 'links' must be a list")
    else:
        for index, link in enumerate(links):
            where = f"{config_file}: links[{index}]"
            if not isinstance(link, dict):
                problems.append(f"{where} must be an object")
                continue
            for key in ("title", "url"):
                value = link.get(key)
                if not isinstance(value, str) or not value.strip():
                    problems.append(f"{where}.{key} must be a non-empty string")
    return problems


def process_graph_url(base_url: str, model: str) -> str:
    return PROCESS_GRAPH_URL_TEMPLATE.render(
        base_url=base_url.rstrip("/"), model=model
    )


def runtime_url(base_url: str, runtime: str) -> str:
    return RUNTIME_URL_TEMPLATE.render(
        base_url=base_url.rstrip("/"), runtime=runtime
    )


def readme_url(base_url: str, model: str) -> str:
    return README_URL_TEMPLATE.render(
        base_url=base_url.rstrip("/"), model=model
    )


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


def latest_release(repo_root: Path) -> str:
    """The newest ``v*`` tag in ``repo_root``, or ``""`` when there is none.

    The tag is only used to label a rendered page that is not itself a release
    (the staging build). A shallow CI checkout may not fetch tags at all; the
    caller then falls back to the branch name.
    """
    try:
        output = subprocess.run(
            ["git", "tag", "--list", "v*", "--sort=version:refname"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return ""
    tags = [line for line in output.splitlines() if line.strip()]
    return tags[-1] if tags else ""


def stac_browser_url(url: str) -> str:
    """Wrap a STAC file URL in the external STAC browser's /external/ route.

    ``https://host/path`` becomes ``https://browser.../external/host/path``, so
    readers land in the browser instead of downloading raw JSON.
    """
    return (
        f"{STAC_BROWSER_BASE}"
        f"{url.removeprefix('https://').removeprefix('http://')}"
    )


ZENODO_FILES_URL = re.compile(
    r"^(?P<site>https?://[^/]+)/records/(?P<id>[^/]+)/files/?$"
)


def stac_document_url(base_url: str, path: str) -> str:
    """URL a browser-based reader can fetch for the STAC document ``path``.

    On the staging site the document is an ordinary file below ``stac/``. On a
    Zenodo record the plain file route sends no ``Access-Control-Allow-Origin``
    header, so STAC Browser cannot read it; the API's ``/content`` route can.
    """
    base_url = base_url.rstrip("/")
    if match := ZENODO_FILES_URL.match(base_url):
        return (
            f"{match['site']}/api/records/{match['id']}/files/stac/"
            f"{path}/content"
        )
    return f"{base_url}/stac/{path}"


def render_readme(
    process_dir: Path,
    base_url: str,
    docs_base_url: str,
    release: bool = False,
    release_version: str | None = None,
    doi: str | None = None,
    site: bool = False,
) -> tuple[str, str]:
    """Render a model's documentation page for ``base_url``.

    The page comes from the shared ``model.md.j2`` in the parent directory.
    ``base_url`` locates the model's published files (the process graph),
    ``docs_base_url`` the version's documentation page. The page title,
    description, parameters, publication and links come from the model's
    ``config.json``, passed as ``config``; the badge tags are derived from its
    properties by ``model_tags``.
    ``release_version`` and
    ``doi`` describe the release the page advertises (its header links both):
    they default to the newest ``v*`` tag and to the concept DOI for a release
    render. A preview render (``release=False``) has no DOI, so the template's
    ``{% if doi %}`` gate omits the header; only tagged releases advertise one.
    ``release`` is exposed to templates that gate development notices on it; it
    defaults to the branch (preview) rendering.
    The page also links the generated STAC catalog and collection (raw JSON)
    and the Item through the external STAC browser; all live under
    ``base_url``/stac, and the Item id is the model id.
    Returns ``(text, readme_url)``. Unknown template variables are an error.
    """
    process_dir = process_dir.resolve()
    template_path = process_dir.parent / "model.md.j2"
    if not template_path.is_file():
        raise SystemExit(
            f"{template_path} not found; model pages are rendered from model.md.j2"
        )

    model = process_dir.name
    advertised = release_version or latest_release(process_dir.parent.parent) or "main"
    # The STAC tree lives next to the model files in the same publication
    # target, so the page's STAC links follow the process-graph base URL.
    stac_base = f"{base_url.rstrip('/')}/stac"
    environment = template_env(
        # Match scripts/prepare-docs.mjs, which renders the same template and
        # drops the lines that hold a block tag. Without this, a conditional
        # table row would be preceded by an empty line and break the table.
        trim_blocks=True,
    )
    # ``warning``, ``dimensions_label``, ``multimodal``,
    # ``sar_backscatter_coefficient`` and ``sar_backscatter_elevation_model``
    # are optional in config.json, but the page
    # template reads them under StrictUndefined; default them so models without
    # one still render.
    config = {
        "warning": "",
        "dimensions_label": "",
        "multimodal": False,
        "sar_backscatter_coefficient": "",
        "sar_backscatter_elevation_model": "",
        **model_config(process_dir),
    }
    # The badges are derived from the properties, never hand-maintained, and
    # are the same list the catalogue card shows.
    config["tags"] = model_tags(config)
    text = environment.from_string(
        template_path.read_text(encoding="utf-8")
    ).render(
        base_url=base_url.rstrip("/"),
        # The parsed config.json is the model's single source of truth; the
        # page title, description, input parameters, publication and links
        # come from it rather than being duplicated in the template. The badge
        # tags are derived from it just above.
        config=config,
        # The usage examples show the required parameters only, filled with
        # the per-language example literals from config.json, so the page
        # stays in sync with the parameter table.
        required_parameters=[
            {**parameter, **example_literals(parameter.get("example"))}
            for parameter in config.get("parameters", [])
            if parameter.get("required")
        ],
        model=model,
        release=release,
        # A README served from Zenodo has no Vue components; the site renderer
        # (scripts/prepare-docs.mjs) sets this to embed the process graph.
        site=site,
        # The coverage map (CoverageMap.vue) of a frozen embedding product
        # whose config.json names a coverage source; a Vue component too.
        coverage_map=site and bool(config.get("coverage")),
        # Models that compute embeddings from their inputs cover wherever
        # those have observations; the page says so instead of a map.
        coverage_note=config.get("type") == "weights" and not config.get("coverage"),
        # The benchmark chart (BenchmarkScatter.vue) is a Vue component too,
        # and its results live on the site only (scripts/prepare-docs.mjs).
        benchmarks={"has_points": False, "data": ""},
        process_graph_url=process_graph_url(base_url, model),
        docs_url=f"{docs_base_url.rstrip('/')}/models/{model}/",
        release_version=advertised,
        release_url=f"{SITE_BASE_URL}/{advertised}/models/{model}/",
        stac_catalog_url=f"{stac_base}/catalog.json",
        stac_collection_url=(
            f"{stac_base}/collections/fair-geo-fm-models/collection.json"
        ),
        # The browser must fetch the Item from a CORS-enabled URL on Zenodo;
        # the raw catalog/collection links above stay plain downloadable files.
        stac_item_url=stac_browser_url(
            stac_document_url(
                base_url,
                f"collections/fair-geo-fm-models/items/{model}.json",
            )
        ),
        # Only a release has a DOI; a preview build gets no release header.
        doi=CONCEPT_DOI if doi is None and release else (doi or ""),
    )
    return text, readme_url(base_url, model)
