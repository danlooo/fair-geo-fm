// Model pages and cards, rendered from each model's config.json.

import { existsSync, readFileSync, readdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { escapeHtml, newestTag, siteBaseUrl } from "./env.mjs";
import { state } from "./state.mjs";
import {
  exampleJson,
  examplePython,
  exampleR,
  renderTemplate,
} from "./template.mjs";
import {
  stacBrowserUrl,
  stacDocumentUrl,
  zenodoConceptDoi,
} from "./zenodo.mjs";

// Model pages are rendered from the shared models/model.md.j2 with the release
// values of the version being published. The models index template iterates a
// `models` list built from each model directory's config.json, the single
// source of truth for the model's display name, runtime and properties; badge
// tags are derived from those properties by autoTags.
export function modelConfig(dir) {
  const file = join(dir, "config.json");
  if (!existsSync(file)) return {};
  try {
    const config = JSON.parse(readFileSync(file, "utf8"));
    if (
      config === null ||
      typeof config !== "object" ||
      Array.isArray(config)
    ) {
      throw new Error("expected a JSON object");
    }
    if (Array.isArray(config.parameters)) {
      config.parameters = config.parameters.map((parameter) =>
        parameter && typeof parameter === "object"
          ? { ...parameter, default: displayDefault(parameter) }
          : parameter,
      );
    }
    return config;
  } catch (error) {
    throw new Error(`prepare-docs: ${file}: ${error.message}`);
  }
}

// The Markdown in a parameter table's Default column, derived from
// default_value. Mirrors display_default in scripts/process_graphs.py.
export function displayDefault(parameter) {
  if (!("default_value" in parameter)) return "\u2014";
  const value = parameter.default_value;
  return (Array.isArray(value) ? value : [value])
    .map((item) => `\`${typeof item === "string" ? item : JSON.stringify(item)}\``)
    .join(", ");
}

// Badge tags derived from the model properties, so the catalogue card and the
// model page's badge row cannot drift from the properties table. Mirrors
// model_tags in scripts/process_graphs.py; a tags key in config.json is
// ignored. Both the cards and the model pages use this same list, so a model
// shows the same badges in the catalogue and on its page.
export function autoTags(config) {
  const tags = [];
  const add = (value) => {
    if (typeof value !== "string") return;
    const tag = value.trim();
    if (tag && !tags.includes(tag)) tags.push(tag);
  };
  add(config.type);
  add(config.dimensions_label);
  const dimensions = config.dimensions;
  if (
    Array.isArray(dimensions) &&
    dimensions.length > 0 &&
    dimensions.every(Number.isInteger)
  ) {
    add(`${Math.max(...dimensions)}-dim`);
  }
  add(config.spatial_resolution);
  add(config.temporal_resolution);
  if (config.multimodal === true) add("multimodal");
  return tags;
}

// The `models` list models/index.md.j2 iterates over. A directory is a model
// when it has a config.json; other directories (e.g. shared runtime files) are
// skipped. Values are HTML-escaped because the template interpolates them into
// markup. Cards deliberately omit the DOI: it identifies the release, not the
// individual model, so it belongs on the model page header rather than repeated
// on every card.
export function modelCards(root) {
  const modelsDir = join(root, "models");
  if (!existsSync(modelsDir)) return [];

  const models = [];

  for (const entry of readdirSync(modelsDir, { withFileTypes: true })) {
    if (!entry.isDirectory()) continue;
    const dir = join(modelsDir, entry.name);
    if (!existsSync(join(dir, "config.json"))) continue;

    const config = modelConfig(dir);
    const name = config.name.trim();
    const tags = autoTags(config).map(escapeHtml);
    const description =
      typeof config.description === "string" ? config.description.trim() : "";
    // Same maximum as the derived "-dim" badge, so the filter and the badge
    // agree. A model with several heads (e.g. Matryoshka) is found by its
    // largest output size; the label in config.json explains the range.
    const dimensions = Array.isArray(config.dimensions)
      ? config.dimensions.filter(Number.isInteger)
      : [];
    const text = (value) =>
      typeof value === "string" ? escapeHtml(value.trim()) : "";

    models.push({
      slug: entry.name,
      name: escapeHtml(name),
      description: escapeHtml(description),
      tags,
      // Structured properties become data attributes on the card for the
      // catalogue filter (docs/.vitepress/theme/components/content/ModelFilter.vue). They are
      // escaped like the display values above because the template writes
      // them into markup too.
      type: text(config.type),
      architecture: text(config.architecture),
      spatial_resolution: text(config.spatial_resolution),
      temporal_resolution: text(config.temporal_resolution),
      embedding_size: dimensions.length ? String(Math.max(...dimensions)) : "",
      multimodal: config.multimodal === true ? "true" : "false",
    });
  }

  return models;
}

export function renderModelsIndex(text, source, version) {
  // <root>/models/index.md.j2 -> <root>
  const root = dirname(dirname(source));
  return renderTemplate(
    text,
    {
      models: modelCards(root),
      stac_catalog_url: stacBrowserUrl(
        stacDocumentUrl(version, "catalog.json"),
      ),
      stac_collection_url: stacBrowserUrl(
        stacDocumentUrl(
          version,
          "collections/fair-geo-fm-models/collection.json",
        ),
      ),
      // For a VPButton, which adds the base like a Markdown link.
      benchmarks_url: "/benchmarks/",
      choosing_url: "/guide/optimization#choosing-a-model",
      tutorials_url: "/guide/tutorials/",
    },
    source,
  );
}

export function modelTemplateValues(version, model) {
  const isRelease = /^v\d+(?:\.\d+)*$/.test(version);
  const releaseVersion = isRelease ? version : newestTag() || version;
  const release = state.zenodoReleases.get(releaseVersion);
  const filesBaseUrl =
    state.zenodoReleases.get(version)?.filesBase ?? `${siteBaseUrl}/main`;
  const docsBaseUrl = `${siteBaseUrl}/${version}`;
  const stacBase = `${filesBaseUrl}/stac`;
  return {
    base_url: filesBaseUrl,
    model,
    // The VitePress page embeds the interactive process graph; the README
    // rendered by scripts/process_graphs.py cannot, so it leaves it out.
    site: true,
    process_graph_url: `${filesBaseUrl}/models/${model}/process_graph.json`,
    docs_url: `${docsBaseUrl}/models/${model}/`,
    stac_catalog_url: `${stacBase}/catalog.json`,
    stac_collection_url: `${stacBase}/collections/fair-geo-fm-models/collection.json`,
    stac_item_url: stacBrowserUrl(
      stacDocumentUrl(
        version,
        `collections/fair-geo-fm-models/items/${model}.json`,
      ),
    ),
    release_version: releaseVersion,
    release_url: `${siteBaseUrl}/${releaseVersion}/models/${model}/`,
    doi: isRelease ? release?.doi || zenodoConceptDoi : "",
  };
}

export function renderModelTemplate(text, version, model, source, config, benchmarks) {
  // config.json is the model's single source of truth; the page reads e.g.
  // config.name, config.description, config.parameters and config.links from
  // it instead of duplicating them.
  // The usage examples show the required parameters only, filled with the
  // example value from config.json, so the page stays in sync with the
  // parameter table instead of hardcoding a model's arguments.
  const requiredParameters = (Array.isArray(config?.parameters)
    ? config.parameters
    : []
  )
    .filter((parameter) => parameter?.required)
    .map((parameter) => {
      if (!("example" in parameter)) {
        throw new Error(
          `prepare-docs: ${model}: required parameter ${parameter.name} has no example`,
        );
      }
      return {
        ...parameter,
        example_json: exampleJson(parameter.example),
        example_python: examplePython(parameter.example),
        example_r: exampleR(parameter.example),
      };
    });
  const values = {
    ...modelTemplateValues(version, model),
    // ``warning``, ``dimensions_label``, ``multimodal``,
    // ``sar_backscatter_coefficient`` and ``sar_backscatter_elevation_model``
    // are optional in config.json, but the page
    // template reads them unconditionally inside an if block; default them for
    // models without one.
    config: {
      warning: "",
      dimensions_label: "",
      multimodal: false,
      sar_backscatter_coefficient: "",
      sar_backscatter_elevation_model: "",
      ...config,
      tags: autoTags(config),
    },
    required_parameters: requiredParameters,
    // The coverage map (CoverageMap.vue) of a frozen embedding product whose
    // config.json names a coverage source (scripts/build-coverage.py).
    coverage_map: Boolean(config?.coverage),
    // Models that compute embeddings from their inputs cover wherever those
    // have observations; the page says so instead of drawing a map.
    coverage_note: config?.type === "weights" && !config?.coverage,
    // The benchmark overview chart with this model highlighted
    // (modelBenchmarks).
    benchmarks: benchmarks ?? { has_points: false, data: "" },
  };
  return renderTemplate(text, values, source);
}
