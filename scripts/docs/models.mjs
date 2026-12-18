// Model pages and cards, rendered from each model's config.json.

import { execFileSync } from "node:child_process";
import { join } from "node:path";
import {
  escapeHtml,
  isReleaseVersion,
  newestTag,
  repoRoot,
  siteBaseUrl,
} from "./env.mjs";
import { state } from "./state.mjs";
import { renderTemplate } from "./template.mjs";
import {
  stacBrowserUrl,
  stacDocumentUrl,
  zenodoConceptDoi,
} from "./zenodo.mjs";

// The values the site shows for each model are derived by Python, by the same
// code that renders the model READMEs and runs the documented examples
// (scripts/site-data.py): the config with its derived defaults and badge tags,
// the example literals, the page's URLs and the benchmark usage blocks. Run
// once, after the Zenodo records are resolved: a release links its immutable
// Zenodo files, main the staging files under /main, and the page header
// advertises a release (a release itself, main the newest one, which the site
// root redirects to) with its DOI, which only a release has.
export function loadSiteData(version) {
  const isRelease = isReleaseVersion(version);
  const releaseVersion = isRelease ? version : newestTag() || version;
  const release = state.zenodoReleases.get(releaseVersion);
  const filesBaseUrl =
    state.zenodoReleases.get(version)?.filesBase ?? `${siteBaseUrl}/main`;
  const args = [
    "run", "--quiet", join(repoRoot, "scripts", "site-data.py"),
    "--files-base-url", filesBaseUrl,
    "--docs-base-url", `${siteBaseUrl}/${version}`,
    "--version", version,
    "--release-version", releaseVersion,
    "--doi", isRelease ? release?.doi || zenodoConceptDoi : "",
    "--site-base-url", siteBaseUrl,
  ];
  return JSON.parse(
    execFileSync("uv", args, {
      cwd: repoRoot,
      encoding: "utf8",
      maxBuffer: 64 * 1024 * 1024,
      stdio: ["ignore", "pipe", "inherit"],
    }),
  );
}

// A model's values from scripts/site-data.py, or undefined for an unknown id
// (e.g. a model an old benchmark run names that this version no longer has).
export function siteModel(model) {
  return state.siteData.models[model];
}

// The `models` list models/index.md.j2 iterates over. A directory is a model
// when it has a config.json; other directories (e.g. shared runtime files) are
// skipped. Values are HTML-escaped because the template interpolates them into
// markup. Cards deliberately omit the DOI: it identifies the release, not the
// individual model, so it belongs on the model page header rather than repeated
// on every card.
export function modelCards() {
  const models = [];
  for (const [slug, { page }] of Object.entries(state.siteData.models)) {
    const { config } = page;
    // Same maximum as the derived "-dim" badge, so the filter and the badge
    // agree. A model with several heads (e.g. Matryoshka) is found by its
    // largest output size; the label in config.json explains the range.
    const dimensions = Array.isArray(config.dimensions)
      ? config.dimensions.filter(Number.isInteger)
      : [];
    const text = (value) =>
      typeof value === "string" ? escapeHtml(value.trim()) : "";

    models.push({
      slug,
      name: escapeHtml(config.name.trim()),
      description: text(config.description),
      tags: config.tags.map(escapeHtml),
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
  return renderTemplate(
    text,
    {
      models: modelCards(),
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

// A model's page, models/model.md.j2, with the values of scripts/site-data.py
// and the benchmark overview chart with this model highlighted
// (modelBenchmarks).
export function renderModelTemplate(text, model, source, benchmarks) {
  const { page } = siteModel(model);
  return renderTemplate(text, { ...page, benchmarks: benchmarks ?? page.benchmarks }, source);
}
