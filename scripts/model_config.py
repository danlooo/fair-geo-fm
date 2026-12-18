"""A model's ``config.json``: reading it, the values derived from it, and
its validation against ``models/config.schema.json`` plus the rules that
span fields or files.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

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
    # The editor hint for models/config.schema.json; not model metadata.
    config.pop("$schema", None)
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


def display_default(parameter: dict) -> str:
    """The Markdown shown in a parameter table's Default column.

    Derived from ``default_value``: ``—`` without one, each list item in
    backticks, otherwise the value in backticks. Mirrors ``displayDefault``
    in ``scripts/docs/models.mjs``.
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
    Mirrors ``autoTags`` in ``scripts/docs/models.mjs``.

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


CONFIG_SCHEMA_PATH = Path(__file__).resolve().parent.parent / "models" / "config.schema.json"


def _schema_path(path) -> str:
    """``parameters[2].name`` from a jsonschema error path."""
    text = ""
    for part in path:
        text += f"[{part}]" if isinstance(part, int) else f".{part}"
    return text.lstrip(".") or "(root)"


def validate_config_schema(config_file: Path, config: dict) -> list[str]:
    """``config.json`` against ``models/config.schema.json`` (types, required
    and optional fields, enums, patterns, fields that require each other)."""
    import jsonschema

    schema = json.loads(CONFIG_SCHEMA_PATH.read_text(encoding="utf-8"))
    # The schema itself must be valid draft-07, or a broken keyword value
    # (e.g. "minItems": "4") would fail obscurely or not at all.
    try:
        jsonschema.Draft7Validator.check_schema(schema)
    except jsonschema.SchemaError as error:
        return [f"{CONFIG_SCHEMA_PATH}: invalid JSON Schema: {error.message}"]
    validator = jsonschema.Draft7Validator(schema)
    problems = []
    for error in sorted(validator.iter_errors(config), key=lambda e: list(map(str, e.path))):
        # A forbidden, derived key is a ``not: {}`` with the reason as its
        # description; say that instead of the generic message.
        message = error.message
        if error.validator == "not" and isinstance(error.schema, dict):
            message = error.schema.get("description", message)
        problems.append(f"{config_file}: {_schema_path(error.path)}: {message}")
    return problems


def validate_model_config(process_dir: Path) -> list[str]:
    """Validate the model metadata in ``config.json``.

    The README template reads every field, so a missing or mistyped one would
    either break the render or publish an empty section. The schema checks
    each field; this adds the rules that span fields or files.
    """
    config_file = process_dir / "config.json"
    if not config_file.is_file():
        return [
            f"{config_file} is required; it names the runtime and describes "
            "the model in the catalogue"
        ]

    raw = json.loads(config_file.read_text(encoding="utf-8"))
    problems = validate_config_schema(config_file, raw)
    if not re.fullmatch(r"\w+", process_dir.name):
        problems.append(
            f"{process_dir}: the directory name is the model id and must "
            "match ^\\w+$ (it names the process <model>_embeddings)"
        )

    bbox = raw.get("spatial_extent")
    if (
        isinstance(bbox, list)
        and len(bbox) == 4
        and all(isinstance(value, (int, float)) for value in bbox)
        and not (bbox[0] <= bbox[2] and bbox[1] <= bbox[3])
    ):
        problems.append(
            f"{config_file}: spatial_extent: west must not exceed east, nor "
            "south north"
        )
    temporal = raw.get("temporal_extent")
    if (
        isinstance(temporal, list)
        and len(temporal) == 2
        and all(isinstance(value, str) for value in temporal)
        and temporal[0] > temporal[1]
    ):
        problems.append(f"{config_file}: temporal_extent: start is after its end")
    dimensions = raw.get("dimensions")
    if (
        isinstance(dimensions, list)
        and all(isinstance(value, int) for value in dimensions)
        and dimensions != sorted(dimensions)
    ):
        problems.append(f"{config_file}: dimensions: must be in ascending order")

    # Keep the shared spatial and temporal example uniform across models; the
    # values live in each config.json, so without this check they drift one
    # model at a time.
    for index, parameter in enumerate(raw.get("parameters") or []):
        if not isinstance(parameter, dict):
            continue
        shared = SHARED_EXAMPLES.get(parameter.get("name"))
        if shared is not None and parameter.get("example") != shared:
            problems.append(
                f"{config_file}: parameters[{index}].example: must match the "
                f"shared example {shared!r}"
            )

    # The page tag and the STAC Item must not disagree on the architecture,
    # and stac.json must not repeat what is derived from config.json.
    stac_file = process_dir / "stac.json"
    if stac_file.is_file():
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
        architecture = raw.get("architecture")
        if expected is not None and expected != architecture:
            problems.append(
                f"{config_file}: architecture: must match stac.json "
                f"mlm:architecture {expected!r}"
            )
    return problems
