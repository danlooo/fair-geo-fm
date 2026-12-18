#!/usr/bin/env node
// Materialize the VitePress sources of one version of the site.
//
// Every version is its own VitePress build (docs/.vitepress/config.mjs): main
// on every deployment, and each release once, when it is published, after
// which its output is never rebuilt. So this script only ever renders the
// working tree, as the version named by DOCS_VERSION (default main); CI checks
// out the commit or tag to build. scripts/assemble-site.mjs then combines the
// builds into the site.
//
// The canonical pages stay where they belong in the repository (index.md.j2,
// guide/, models/model.md.j2, benchmarks/index.md.j2, CONTRIBUTING.md). The
// Benchmarks page is filled from the `benchmark-results` branch (see
// loadBenchmarkRuns), the home page map from the `embedding-previews` branch
// (see loadEmbeddingPreviews) and the model pages' coverage maps from the
// `embedding-coverage` branch (see loadEmbeddingCoverage). Written:
//
//   docs/src/                 the pages
//   docs/public/              files served next to the pages, below the
//                             version's base: model and benchmark files, the
//                             site mark, images and icons (copied from
//                             docs/assets/), the openEO ModelBuilder
//                             web component and Font Awesome (docs/public/vendor/)
//   docs/public/models/<model>/process_graph.json
//                             main: the staging graphs; a release: its own
//                             graphs, from its Zenodo record
//   docs/public/{runtimes,weights,stac}/  main only: the staging archives and
//                             catalog, overwritten on every deployment
//   docs/.vitepress/site-root/  files every version reads from the site root:
//                             previews/<model>.tif (home page map) and
//                             coverage/<model>.{json,png} (model pages)
//   docs/.vitepress/version.json  the version and its STAC catalog and Zenodo
//                             record, for the VitePress config
//
// A release's pages link to its Zenodo version record, so a release is built
// after its record is published. Its build fails rather than fall back to the
// staging URLs or the concept DOI, which it would then publish for good. Set
// DOCS_ZENODO_WAIT to the seconds to wait for the record to become searchable,
// and DOCS_ALLOW_MISSING_RECORD=1 to preview a release without one.

import { execFileSync } from "node:child_process";
import {
  cpSync,
  existsSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  rmSync,
  statSync,
  writeFileSync,
} from "node:fs";
import { dirname, join, relative, resolve } from "node:path";

const repoRoot = resolve(process.cwd());
const docsRoot = join(repoRoot, "docs");
const sourcesDir = join(docsRoot, "src");
// VitePress copies docs/public as-is below the version's base, so model and
// benchmark files end up next to their pages.
const publicDir = join(docsRoot, "public");
const siteRootDir = join(docsRoot, ".vitepress", "site-root");
// Site visuals and icons, tracked in the repository, copied to docs/public/.
const assetsDir = join(docsRoot, "assets");

function git(args) {
  return execFileSync("git", args, { cwd: repoRoot, encoding: "utf8" }).trim();
}

// The newest release tag, or "" when the repository has none yet.
function newestTag() {
  try {
    const tags = git(["tag", "--list", "v*", "--sort=version:refname"])
      .split("\n")
      .filter(Boolean);
    return tags.at(-1) ?? "";
  } catch {
    return "";
  }
}

function isReleaseVersion(version) {
  return /^v\d+(?:\.\d+)*$/.test(version ?? "");
}

// The version being built: main, or a release tag.
const siteVersion = process.env.DOCS_VERSION || "main";
if (siteVersion !== "main" && !isReleaseVersion(siteVersion)) {
  throw new Error(`prepare-docs: DOCS_VERSION must be main or a v* tag, not ${siteVersion}`);
}

function warn(message) {
  console.warn(`prepare-docs: ${message}`);
}

function hasRef(ref) {
  try {
    git(["rev-parse", "--verify", "--quiet", `${ref}^{commit}`]);
    return true;
  } catch {
    return false;
  }
}

// All files below dir, as paths relative to dir.
function filesBelow(dir, base = dir) {
  if (!existsSync(dir)) return [];
  const files = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const full = join(dir, entry.name);
    if (entry.isDirectory()) {
      files.push(...filesBelow(full, base));
    } else if (entry.isFile()) {
      files.push(relative(base, full));
    }
  }
  return files;
}

// Model pages are rendered from the shared models/model.md.j2 with the release
// values of the version being published. The models index template iterates a
// `models` list built from each model directory's config.json, the single
// source of truth for the model's display name, runtime and properties; badge
// tags are derived from those properties by autoTags.
function modelConfig(dir) {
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
    return config;
  } catch (error) {
    throw new Error(`prepare-docs: ${file}: ${error.message}`);
  }
}

// The model's STAC metadata is optional for the docs build: a directory
// without stac.json simply gets no STAC links. Its `id` names the generated
// Item, so the docs link to the same file build-stac.py writes.
function stacConfig(dir) {
  const file = join(dir, "stac.json");
  if (!existsSync(file)) return {};
  try {
    const stac = JSON.parse(readFileSync(file, "utf8"));
    if (stac === null || typeof stac !== "object" || Array.isArray(stac)) {
      throw new Error("expected a JSON object");
    }
    return stac;
  } catch (error) {
    throw new Error(`prepare-docs: ${file}: ${error.message}`);
  }
}

// Badge tags derived from the model properties, so the catalogue card and the
// model page's badge row cannot drift from the properties table. Mirrors
// model_tags in scripts/process_graphs.py; a tags key in config.json is
// ignored. Both the cards and the model pages use this same list, so a model
// shows the same badges in the catalogue and on its page.
function autoTags(config) {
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

const HTML_ESCAPES = {
  "&": "&amp;",
  "<": "&lt;",
  ">": "&gt;",
  '"': "&quot;",
  "'": "&#39;",
};

function escapeHtml(value) {
  return String(value).replace(
    /[&<>"']/g,
    (character) => HTML_ESCAPES[character],
  );
}

// The `models` list models/index.md.j2 iterates over. A directory is a model
// when it has a config.json; other directories (e.g. shared runtime files) are
// skipped. Values are HTML-escaped because the template interpolates them into
// markup. Cards deliberately omit the DOI: it identifies the release, not the
// individual model, so it belongs on the model page header rather than repeated
// on every card.
function modelCards(root) {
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

// URL a browser-based STAC client can fetch for a document of the generated
// STAC tree, addressed relative to its root. A released tag's documents live
// in its Zenodo record: the plain file route there sends no
// Access-Control-Allow-Origin header, so browser clients (STAC Browser) must
// use the API's /content route instead. The staging tree is served by GitHub
// Pages, which sends the header already.
function stacDocumentUrl(version, relativePath) {
  const release = zenodoReleases.get(version);
  if (release?.apiFilesBase) {
    return `${release.apiFilesBase}/stac/${relativePath}/content`;
  }
  return `${siteBaseUrl}/main/stac/${relativePath}`;
}

function renderModelsIndex(text, source, version) {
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

// Non-markdown, non-template files in each model directory
// (process_graph.json, udf.py, config.json, stac.json). They are served next
// to the model page, e.g. /<version>/models/tessera_v2/process_graph.json.
// config.json is the model's single source of truth (display name, runtime,
// badge tags) and doubles as the published model record. The .j2 source
// templates are build inputs, not public assets.
function siteAssets(root) {
  const assets = new Map();
  // Each benchmark's committed labels, next to its page for the map
  // (BenchmarkMap.vue).
  for (const bench of benchmarkConfigs(root)) {
    if (!bench.id || !bench.labels) continue;
    const labels = join(root, "benchmarks", bench.id, bench.labels);
    if (existsSync(labels)) assets.set(join("benchmarks", bench.id, "labels.geojson"), labels);
  }
  // A guide page's other files (a tutorial's UDF and data, e.g.
  // guide/tutorials/fluxtowers/towers.geojson) are served next to the page, so
  // its code and maps can download them.
  for (const file of filesBelow(join(root, "guide"))) {
    if (file.endsWith(".md") || file.endsWith(".j2")) continue;
    assets.set(join("guide", file), join(root, "guide", file));
  }
  const models = join(root, "models");
  if (!existsSync(models)) return assets;
  for (const entry of readdirSync(models, { withFileTypes: true })) {
    if (!entry.isDirectory()) continue;
    const dir = join("models", entry.name);
    for (const file of filesBelow(join(models, entry.name))) {
      if (file.endsWith(".md") || file.endsWith(".j2")) continue;
      assets.set(join(dir, file), join(models, entry.name, file));
    }
  }
  return assets;
}

// Built runtime archives, as site path -> source file.
//
// They are build outputs (runtimes/<name>/requirements.txt zipped into
// <name>/dependencies.zip by scripts/create-python-dependency-archive.py) and
// are git-ignored. CI downloads the build job's dependency-archives artifact
// into the checkout before running this script; read them from there.
function runtimeAssets() {
  const assets = new Map();
  const runtimes = join(repoRoot, "runtimes");
  if (!existsSync(runtimes)) return assets;
  for (const entry of readdirSync(runtimes, { withFileTypes: true })) {
    if (!entry.isDirectory()) continue;
    const archive = join(runtimes, entry.name, "dependencies.zip");
    if (existsSync(archive)) {
      assets.set(join("runtimes", `${entry.name}.zip`), archive);
    }
  }
  return assets;
}

// Model archives published under weights/ (e.g. the TerraMind ONNX encoder).
// Exported by the build workflow and downloaded into the checkout, so they are
// git-ignored like the runtime archives.
function weightAssets() {
  const assets = new Map();
  const weights = join(repoRoot, "weights");
  if (!existsSync(weights)) return assets;
  for (const entry of readdirSync(weights, { withFileTypes: true })) {
    if (!entry.isFile() || !entry.name.endsWith(".zip")) continue;
    assets.set(join("weights", entry.name), join(weights, entry.name));
  }
  return assets;
}

// Staging files of main, overwritten on every deployment: the runtime and
// model archives, e.g. /fair-geo-fm/main/runtimes/py311-onnx.zip, and the
// rendered process graphs, classifier processes, CITATION files and STAC
// catalog. All are git-ignored build outputs that _site.yml renders or
// downloads into the checkout. Releases publish theirs on Zenodo.
function writeStagingFiles() {
  const files = new Map([...runtimeAssets(), ...weightAssets()]);
  const models = join(repoRoot, "models");
  for (const entry of existsSync(models) ? readdirSync(models, { withFileTypes: true }) : []) {
    if (!entry.isDirectory()) continue;
    for (const name of ["process_graph.json", "CITATION.cff"]) {
      const file = join(models, entry.name, name);
      if (existsSync(file)) files.set(join("models", entry.name, name), file);
    }
  }
  // Each benchmark's classifier process (scripts/build-benchmark-classifier.py),
  // which the benchmark pages' usage examples reference (published_path in
  // scripts/benchmark_classifier.py).
  for (const bench of benchmarkConfigs(repoRoot)) {
    const file = join(repoRoot, classifierPath(bench.id));
    if (existsSync(file)) files.set(classifierPath(bench.id), file);
  }
  for (const [to, from] of files) {
    const target = join(publicDir, to);
    mkdirSync(dirname(target), { recursive: true });
    cpSync(from, target);
  }
  const stac = join(repoRoot, "stac");
  if (existsSync(stac)) cpSync(stac, join(publicDir, "stac"), { recursive: true });
  console.log(
    `prepare-docs: wrote ${files.size} staging file(s)` +
      (existsSync(stac) ? " and the staging STAC catalog" : ""),
  );
}

// A release's pages render the process graphs of its Zenodo record, the same
// files its usage examples advertise: every model's graph and every
// benchmark's classifier process, served next to the pages.
async function writeReleaseProcessGraphs() {
  const release = zenodoReleases.get(siteVersion);
  if (!release) return;
  const files = [];
  for (const model of benchmarkModelIds(repoRoot)) {
    files.push(`models/${model}/process_graph.json`);
  }
  for (const bench of benchmarkConfigs(repoRoot)) files.push(classifierPath(bench.id));
  for (const file of files) {
    const url = `${release.filesBase}/${file}`;
    const response = await fetch(url, {
      headers: {
        "User-Agent": "fair-geo-fm-docs/1.0 (+https://danlooo.github.io/fair-geo-fm/)",
      },
      signal: AbortSignal.timeout(30000),
    });
    if (!response.ok) {
      throw new Error(`prepare-docs: ${url}: HTTP ${response.status}`);
    }
    const text = await response.text();
    // A malformed download would publish a page that cannot render its graph.
    JSON.parse(text);
    const target = join(publicDir, file);
    mkdirSync(dirname(target), { recursive: true });
    writeFileSync(target, text);
  }
  console.log(`prepare-docs: wrote ${files.length} process graph(s) from the Zenodo record`);
}

// Model pages render their process graph with the openEO ModelBuilder web
// component (@openeo/vue-components). It is shipped as a minified entry plus
// lazily loaded chunks, which must keep their file names next to the entry, so
// copy the minified assets out of node_modules (not published with the site)
// into docs/public. The component requests its chunks relative to the entry
// script, so the whole set has to live in one folder.
const vueComponentsAssets = join(
  repoRoot,
  "node_modules",
  "@openeo",
  "vue-components",
  "assets",
);

function writeVueComponents() {
  if (!existsSync(vueComponentsAssets)) {
    warn(
      "model-builder assets missing; run npm install to render process graphs",
    );
    return;
  }
  const target = join(publicDir, "vendor", "openeo");
  mkdirSync(target, { recursive: true });
  let count = 0;
  // openeo.min.js is the entry; openeo.<chunk>.min.js are its lazy chunks.
  // Skip the source maps and the unminified builds.
  for (const file of readdirSync(vueComponentsAssets)) {
    if (!/^openeo(\.[0-9]+)?\.min\.js$/.test(file)) continue;
    cpSync(join(vueComponentsAssets, file), join(target, file));
    count += 1;
  }
  console.log(
    `prepare-docs: wrote ${count} model-builder asset(s) under docs/public/vendor/openeo`,
  );
}

// The ModelBuilder web component loads Font Awesome from a CDN into its shadow
// root. The model page replaces that stylesheet with this local copy, so the
// graph toolbar does not depend on a third-party request.
const fontAwesomeDir = join(
  repoRoot,
  "node_modules",
  "@fortawesome",
  "fontawesome-free",
);
const fontAwesomeFiles = [
  "css/all.min.css",
  "webfonts/fa-brands-400.woff2",
  "webfonts/fa-regular-400.woff2",
  "webfonts/fa-solid-900.woff2",
];

function writeFontAwesome() {
  if (
    !fontAwesomeFiles.every((file) => existsSync(join(fontAwesomeDir, file)))
  ) {
    warn("Font Awesome assets missing; run npm install to render icons");
    return;
  }
  const target = join(publicDir, "vendor", "fontawesome");
  for (const file of fontAwesomeFiles) {
    const destination = join(target, file);
    mkdirSync(dirname(destination), { recursive: true });
    cpSync(join(fontAwesomeDir, file), destination);
  }
  console.log(
    "prepare-docs: wrote Font Awesome under docs/public/vendor/fontawesome",
  );
}

// Copy the site visuals and icons (docs/assets/) to the version's root, so the
// hero, the home page's cards, the pages' figures and the browser chrome can
// load them.
function writeThemeAssets() {
  mkdirSync(publicDir, { recursive: true });
  const files = readdirSync(assetsDir).filter((file) => statSync(join(assetsDir, file)).isFile());
  for (const file of files) cpSync(join(assetsDir, file), join(publicDir, file));
  console.log(`prepare-docs: wrote ${files.join(", ")}`);
}

// Public origin of the documentation site. Every version is served under
// <siteBaseUrl>/<version>/.
const siteBaseUrl = (
  process.env.DOCS_SITE_BASE_URL || "https://danlooo.github.io/fair-geo-fm"
).replace(/\/+$/, "");

// Released tags are archived on Zenodo as versions of one concept record, the
// top-level `doi` of CITATION.cff (read the same way as by
// scripts/project_citation.py).
function citationConceptDoi() {
  const file = join(repoRoot, "CITATION.cff");
  const match = readFileSync(file, "utf8").match(/^doi:\s*["']?([^"'\s#]+)/m);
  if (!match) throw new Error(`${file}: no top-level doi (the Zenodo concept DOI)`);
  return match[1];
}
const zenodoConceptDoi =
  process.env.DOCS_ZENODO_CONCEPT_DOI ||
  (process.env.DOCS_ZENODO_CONCEPT_ID
    ? `10.5281/zenodo.${process.env.DOCS_ZENODO_CONCEPT_ID}`
    : citationConceptDoi());
const zenodoConceptId =
  process.env.DOCS_ZENODO_CONCEPT_ID || zenodoConceptDoi.split("zenodo.").pop();
const zenodoApiUrl = (
  process.env.DOCS_ZENODO_API_URL || "https://zenodo.org/api"
).replace(/\/+$/, "");
const zenodoSiteUrl = zenodoApiUrl.replace(/\/api$/, "");

// Tag -> public file base of its Zenodo version, e.g.
// v0.1.0 -> https://zenodo.org/records/24275708/files, plus the API file base
// used for CORS-enabled STAC links and that version's DOI for the model page
// header. ``all_versions=true`` is required: without it the search endpoint
// only returns the latest version of the concept record.
async function searchZenodoReleases() {
  const releases = new Map();
  const query = `parent.id:${zenodoConceptId}`;
  const response = await fetch(
    `${zenodoApiUrl}/records?q=${encodeURIComponent(query)}` + "&size=25&all_versions=true",
    {
      headers: {
        Accept: "application/json",
        // Zenodo rejects requests without a descriptive User-Agent.
        "User-Agent": "fair-geo-fm-docs/1.0 (+https://danlooo.github.io/fair-geo-fm/)",
      },
      signal: AbortSignal.timeout(10000),
    },
  );
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const body = await response.json();
  for (const hit of body?.hits?.hits ?? []) {
    const version = hit?.metadata?.version;
    if (typeof version === "string" && version) {
      releases.set(version, {
        filesBase: `${zenodoSiteUrl}/records/${hit.id}/files`,
        // Same files, but the API route sends CORS headers, so browser-based
        // readers can fetch STAC documents from it; see stacDocumentUrl.
        apiFilesBase: `${zenodoApiUrl}/records/${hit.id}/files`,
        recordUrl: `${zenodoSiteUrl}/records/${hit.id}`,
        doi: typeof hit.doi === "string" ? hit.doi : "",
      });
    }
  }
  return releases;
}

// The releases' Zenodo records. main only links the newest release's DOI, so
// a failed lookup degrades to the concept DOI there. A release is frozen once
// built, so its build waits up to DOCS_ZENODO_WAIT seconds for its own record
// (a just-published record takes a while to become searchable) and then fails.
async function fetchZenodoReleases() {
  const strict =
    isReleaseVersion(siteVersion) && process.env.DOCS_ALLOW_MISSING_RECORD !== "1";
  const deadline = Date.now() + Number(process.env.DOCS_ZENODO_WAIT || 0) * 1000;
  for (;;) {
    let problem;
    try {
      const releases = await searchZenodoReleases();
      if (!isReleaseVersion(siteVersion) || releases.has(siteVersion)) {
        console.log(`prepare-docs: resolved ${releases.size} Zenodo release(s)`);
        return releases;
      }
      problem = `no Zenodo record for ${siteVersion}`;
      if (!strict) {
        warn(`${problem}; its pages link to the staging files and the concept DOI`);
        return releases;
      }
    } catch (error) {
      problem = `could not resolve Zenodo releases (${error.message})`;
      if (!strict) {
        warn(`${problem}; the pages link to the staging files and the concept DOI`);
        return new Map();
      }
    }
    if (Date.now() >= deadline) {
      throw new Error(
        `prepare-docs: ${problem}. A release links its record for good, so it is ` +
          "built after the record is published (DOCS_ALLOW_MISSING_RECORD=1 previews it without).",
      );
    }
    warn(`${problem}; retrying in 30 s`);
    await new Promise((done) => setTimeout(done, 30000));
  }
}

// The variables a model README template can use, mirroring the ones in
// scripts/process_graphs.py. A release links its immutable Zenodo files; main
// links the staging files under /main. The documentation page itself is
// always versioned. ``release_version`` / ``release_url`` / ``doi`` describe
// the release the page advertises: a release links itself, main the newest
// release, the one the site root redirects to. Only a release has a DOI, so
// ``doi`` stays empty on main and the template omits that link.
// External STAC browser. Its /external/ route takes the target URL without the
// scheme, e.g. /external/danlooo.github.io/fair-geo-fm/main/stac/...; wrapping
// the Item lets readers browse it instead of downloading raw JSON.
const stacBrowserBase = "https://browser.moregeo.it/external/";

function stacBrowserUrl(url) {
  return `${stacBrowserBase}${url.replace(/^https?:\/\//, "")}`;
}

function modelTemplateValues(version, model, stacItemId = model) {
  const isRelease = /^v\d+(?:\.\d+)*$/.test(version);
  const releaseVersion = isRelease ? version : newestTag() || version;
  const release = zenodoReleases.get(releaseVersion);
  const filesBaseUrl =
    zenodoReleases.get(version)?.filesBase ?? `${siteBaseUrl}/main`;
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
        `collections/fair-geo-fm-models/items/${stacItemId}.json`,
      ),
    ),
    release_version: releaseVersion,
    release_url: `${siteBaseUrl}/${releaseVersion}/models/${model}/`,
    doi: isRelease ? release?.doi || zenodoConceptDoi : "",
  };
}

// Minimal Jinja2 subset: ``{{ path.to.value }}`` variables,
// ``{% if [not] path %} ... {% endif %}`` blocks and
// ``{% for item in list.path %} ... {% endfor %}`` loops, inline or spanning
// whole lines. An unknown variable is an error rather than a published page
// that keeps a literal ``{{ ... }}``.
function templateValue(values, path, source) {
  let current = values;
  for (const part of path.split(".")) {
    if (
      current === null ||
      current === undefined ||
      (typeof current !== "object" && typeof current !== "function") ||
      !(part in current)
    ) {
      throw new Error(
        `prepare-docs: ${source}: unknown template variable ${path}`,
      );
    }
    current = current[part];
  }
  return current;
}

// Render a parameter example, stored once as plain JSON in config.json, as a
// literal for each usage language. JSON object/array syntax is also valid
// Python; R needs its own list(...) form, hence the derivation. Mirrors
// example_literals in scripts/process_graphs.py.
function exampleJson(value) {
  if (Array.isArray(value)) {
    return `[${value.map(exampleJson).join(", ")}]`;
  }
  if (value !== null && typeof value === "object") {
    return `{${Object.entries(value)
      .map(([key, item]) => `${JSON.stringify(key)}: ${exampleJson(item)}`)
      .join(", ")}}`;
  }
  return JSON.stringify(value);
}

function examplePython(value) {
  if (Array.isArray(value)) {
    return `[${value.map(examplePython).join(", ")}]`;
  }
  if (value !== null && typeof value === "object") {
    return `{${Object.entries(value)
      .map(([key, item]) => `${JSON.stringify(key)}: ${examplePython(item)}`)
      .join(", ")}}`;
  }
  if (typeof value === "string") return JSON.stringify(value);
  if (typeof value === "boolean") return value ? "True" : "False";
  if (value === null) return "None";
  return String(value);
}

function exampleR(value) {
  if (Array.isArray(value)) {
    return `list(${value.map(exampleR).join(", ")})`;
  }
  if (value !== null && typeof value === "object") {
    return `list(${Object.entries(value)
      .map(([key, item]) => `${rName(key)} = ${exampleR(item)}`)
      .join(", ")})`;
  }
  if (typeof value === "string") return JSON.stringify(value);
  if (typeof value === "boolean") return value ? "TRUE" : "FALSE";
  if (value === null) return "NULL";
  return String(value);
}

function rName(key) {
  return /^[A-Za-z.][A-Za-z0-9._]*$/.test(key) ? key : `\`${key}\``;
}

function renderModelTemplate(text, version, model, source, config, stac, benchmarks) {
  // config.json is the model's single source of truth; the page reads e.g.
  // config.name, config.description, config.parameters and config.links from
  // it instead of duplicating them. stac.json names the generated Item so the
  // page links the same file build-stac.py writes.
  const itemId = typeof stac?.id === "string" && stac.id ? stac.id : model;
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
    ...modelTemplateValues(version, model, itemId),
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

function renderTemplate(text, values, source) {
  const render = (template, scope) => {
    // Loops that occupy their own lines own those lines. The body is rendered
    // recursively, so nested blocks and the loop variable resolve in scope.
    const expandLoop = (item, path, body) => {
      const items = templateValue(scope, path, source);
      if (!Array.isArray(items)) {
        throw new Error(
          `prepare-docs: ${source}: ${path} must be a list to iterate over`,
        );
      }
      return items
        .map((entry, index) =>
          render(body, {
            ...scope,
            [item]: entry,
            // Jinja's loop object, so templates can separate items.
            loop: {
              index: index + 1,
              index0: index,
              first: index === 0,
              last: index === items.length - 1,
              length: items.length,
            },
          }),
        )
        .join("");
    };
    template = template.replace(
      /^[ \t]*\{%\s*for\s+([A-Za-z_][A-Za-z0-9_]*)\s+in\s+([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)\s*%\}[ \t]*\n([\s\S]*?)^[ \t]*\{%\s*endfor\s*%\}[ \t]*\n/gm,
      (match, item, path, body) => expandLoop(item, path, body),
    );
    // Inline tags are part of a line, so keep the rest of it, newline included.
    template = template.replace(
      /\{%\s*for\s+([A-Za-z_][A-Za-z0-9_]*)\s+in\s+([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)\s*%\}([\s\S]*?)\{%\s*endfor\s*%\}/g,
      (match, item, path, body) => expandLoop(item, path, body),
    );

    const shown = (negated, path) => {
      const current = templateValue(scope, path, source);
      // Jinja treats an empty list as falsy; JavaScript arrays are always truthy.
      const truthy = Array.isArray(current)
        ? current.length > 0
        : Boolean(current);
      return negated ? !truthy : truthy;
    };
    // Tags that occupy their own lines own those lines, so a hidden block
    // leaves no blank line behind.
    let rendered = template.replace(
      /^[ \t]*\{%\s*if\s+(not\s+)?([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)\s*%\}[ \t]*\n([\s\S]*?)^[ \t]*\{%\s*endif\s*%\}[ \t]*\n/gm,
      (match, negated, path, body) => (shown(negated, path) ? body : ""),
    );
    rendered = rendered.replace(
      /\{%\s*if\s+(not\s+)?([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)\s*%\}([\s\S]*?)\{%\s*endif\s*%\}/g,
      (match, negated, path, body) => (shown(negated, path) ? body : ""),
    );
    return rendered.replace(
      /\{\{\s*([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)\s*\}\}/g,
      (match, path) => templateValue(scope, path, source),
    );
  };

  return render(text, values);
}

// Benchmark runs are written by .github/workflows/_benchmark.yml as
// results/<run-id>.json on this orphan branch, which holds no site. Manual
// runs appear on main only; a release tag's page shows the run its release
// triggered (see benchmarkRunsFor). Set
// DOCS_BENCHMARK_RESULTS_DIR to read result files from a local directory
// instead, e.g. to preview a local scripts/benchmark.py run.
const benchmarkBranch = "benchmark-results";

function loadBenchmarkRuns() {
  const documents = [];
  const directory = process.env.DOCS_BENCHMARK_RESULTS_DIR;
  if (directory) {
    const root = resolve(directory);
    for (const file of filesBelow(root)) {
      if (file.endsWith(".json")) {
        documents.push([file, readFileSync(join(root, file), "utf8")]);
      }
    }
  } else {
    const ref = [`origin/${benchmarkBranch}`, benchmarkBranch].find(hasRef);
    if (!ref) {
      warn(`no ${benchmarkBranch} branch; the Benchmarks page lists no runs`);
      return [];
    }
    const files = git(["ls-tree", "-r", "--name-only", ref, "--", "results"])
      .split("\n")
      .filter((file) => file.endsWith(".json"));
    for (const file of files) {
      documents.push([file, git(["show", `${ref}:${file}`])]);
    }
  }

  const runs = [];
  for (const [file, text] of documents) {
    try {
      const run = JSON.parse(text);
      if (
        typeof run?.run?.date !== "string" ||
        !(Array.isArray(run.tasks) || Array.isArray(run.results))
      ) {
        throw new Error("not a benchmark result");
      }
      runs.push(normalizeRun(run));
    } catch (error) {
      warn(`skipping benchmark result ${file}: ${error.message}`);
    }
  }
  runs.sort((a, b) => b.run.date.localeCompare(a.run.date));
  console.log(`prepare-docs: read ${runs.length} benchmark run(s)`);
  return runs;
}

// The home page map (EmbeddingMap.vue) shows the first three principal
// components of each model's embeddings, rendered by scripts/render-previews.py and written
// by .github/workflows/_previews.yml as previews/<model>.{tif,json} on this
// orphan branch, like the benchmark results. Set DOCS_EMBEDDING_PREVIEWS_DIR
// to read them from a local directory instead; without the branch, a local
// render-previews.py run in previews-output/ is used.
const previewsBranch = "embedding-previews";

function loadEmbeddingPreviews() {
  const read = [];
  const ref = [`origin/${previewsBranch}`, previewsBranch].find(hasRef);
  const local = join(repoRoot, "previews-output");
  const directory =
    process.env.DOCS_EMBEDDING_PREVIEWS_DIR || (!ref && existsSync(local) ? local : "");
  if (directory) {
    if (!process.env.DOCS_EMBEDDING_PREVIEWS_DIR) {
      warn(`no ${previewsBranch} branch; reading embedding previews from ${relative(repoRoot, local)}/`);
    }
    // Only the top level: render-previews.py keeps raw job downloads below.
    const root = resolve(directory);
    for (const file of existsSync(root) ? readdirSync(root) : []) {
      if (!file.endsWith(".json")) continue;
      read.push([file, () => readFileSync(join(root, file), "utf8"), (name) => {
        const path = join(root, name);
        return existsSync(path) ? readFileSync(path) : null;
      }]);
    }
  } else {
    if (!ref) {
      warn(`no ${previewsBranch} branch; the home page shows no embedding map`);
      return [];
    }
    const files = git(["ls-tree", "-r", "--name-only", ref, "--", "previews"]).split("\n");
    for (const file of files.filter((name) => name.endsWith(".json"))) {
      read.push([file, () => git(["show", `${ref}:${file}`]), (name) => {
        const path = join(dirname(file), name);
        if (!files.includes(path)) return null;
        return execFileSync("git", ["show", `${ref}:${path}`], {
          cwd: repoRoot,
          maxBuffer: 256 * 1024 * 1024,
        });
      }]);
    }
  }

  const previews = [];
  for (const [file, text, binary] of read) {
    try {
      const meta = JSON.parse(text());
      if (!/^\w+$/.test(meta?.model ?? "") || typeof meta.file !== "string") {
        throw new Error("not an embedding preview");
      }
      const tif = binary(meta.file);
      if (!tif) throw new Error(`${meta.file} is missing`);
      previews.push({ meta, tif });
    } catch (error) {
      warn(`skipping embedding preview ${file}: ${error.message}`);
    }
  }
  // Models by name, then the Sentinel-2 baseline, as on the Benchmarks page.
  const rank = ({ meta }) => (meta.kind === "baseline" ? 1 : 0);
  previews.sort((a, b) => rank(a) - rank(b) || a.meta.name.localeCompare(b.meta.name));
  console.log(`prepare-docs: read ${previews.length} embedding preview(s)`);
  return previews;
}

// Previews are not versioned: every version's home page loads them from the
// site root, and offers the models that version has, plus the baseline.
function writeEmbeddingPreviews() {
  const target = join(siteRootDir, "previews");
  rmSync(target, { recursive: true, force: true });
  if (allEmbeddingPreviews.length === 0) return;
  mkdirSync(target, { recursive: true });
  for (const { meta, tif } of allEmbeddingPreviews) {
    writeFileSync(join(target, `${meta.model}.tif`), tif);
  }
  console.log(`prepare-docs: wrote ${allEmbeddingPreviews.length} embedding preview(s) under ${relative(repoRoot, target)}`);
}

// The figures of the tutorial pages: what each page's plt.show() displayed
// when scripts/test-tutorials.py ran its code, written by
// .github/workflows/_tutorials.yml as tutorials/<id>/figure_<n>.png on this
// orphan branch. Set DOCS_TUTORIAL_FIGURES_DIR to read <id>/figure_<n>.png
// from a local directory instead; without the branch, a local
// test-tutorials.py --output-dir tutorials-output run is used. Each version
// copies them next to its tutorial pages, as guide/tutorials/<id>/figures/.
const tutorialFiguresBranch = "tutorial-figures";

function writeTutorialFigures() {
  const ref = [`origin/${tutorialFiguresBranch}`, tutorialFiguresBranch].find(hasRef);
  const local = join(repoRoot, "tutorials-output");
  const directory =
    process.env.DOCS_TUTORIAL_FIGURES_DIR || (!ref && existsSync(local) ? local : "");
  const figures = [];
  if (directory) {
    if (!process.env.DOCS_TUTORIAL_FIGURES_DIR) {
      warn(`no ${tutorialFiguresBranch} branch; reading tutorial figures from ${relative(repoRoot, local)}/`);
    }
    for (const file of filesBelow(resolve(directory))) {
      figures.push([file, () => readFileSync(join(resolve(directory), file))]);
    }
  } else if (ref) {
    for (const path of git(["ls-tree", "-r", "--name-only", ref, "--", "tutorials"]).split("\n")) {
      if (!path) continue;
      figures.push([relative("tutorials", path), () =>
        execFileSync("git", ["show", `${ref}:${path}`], { cwd: repoRoot, maxBuffer: 64 * 1024 * 1024 })]);
    }
  } else {
    warn(`no ${tutorialFiguresBranch} branch; the tutorial pages show no figures`);
    return;
  }
  let count = 0;
  for (const [file, read] of figures) {
    const match = /^([\w-]+)\/(figure_\d+\.png)$/.exec(file.split("\\").join("/"));
    if (!match) continue;
    const target = join(publicDir, "guide", "tutorials", match[1], "figures", match[2]);
    mkdirSync(dirname(target), { recursive: true });
    writeFileSync(target, read());
    count += 1;
  }
  console.log(`prepare-docs: wrote ${count} tutorial figure(s)`);
}

// The coverage map of a frozen embedding product's model page
// (CoverageMap.vue), built by scripts/build-coverage.py and written by
// .github/workflows/_coverage.yml as coverage/<model>.{json,png} on this orphan
// branch, like the embedding previews. Set DOCS_EMBEDDING_COVERAGE_DIR to read
// them from a local directory instead; without the branch, a local
// build-coverage.py run in coverage-output/ is used.
const coverageBranch = "embedding-coverage";

function loadEmbeddingCoverage() {
  const read = [];
  const ref = [`origin/${coverageBranch}`, coverageBranch].find(hasRef);
  const local = join(repoRoot, "coverage-output");
  const directory =
    process.env.DOCS_EMBEDDING_COVERAGE_DIR || (!ref && existsSync(local) ? local : "");
  if (directory) {
    if (!process.env.DOCS_EMBEDDING_COVERAGE_DIR) {
      warn(`no ${coverageBranch} branch; reading coverage maps from ${relative(repoRoot, local)}/`);
    }
    const root = resolve(directory);
    for (const file of existsSync(root) ? readdirSync(root) : []) {
      if (!file.endsWith(".json")) continue;
      read.push([file, () => readFileSync(join(root, file), "utf8"), (name) => {
        const path = join(root, name);
        return existsSync(path) ? readFileSync(path) : null;
      }]);
    }
  } else {
    if (!ref) {
      warn(`no ${coverageBranch} branch; model pages show no coverage map`);
      return [];
    }
    const files = git(["ls-tree", "-r", "--name-only", ref, "--", "coverage"]).split("\n");
    for (const file of files.filter((name) => name.endsWith(".json"))) {
      read.push([file, () => git(["show", `${ref}:${file}`]), (name) => {
        const path = join(dirname(file), name);
        if (!files.includes(path)) return null;
        return execFileSync("git", ["show", `${ref}:${path}`], {
          cwd: repoRoot,
          maxBuffer: 64 * 1024 * 1024,
        });
      }]);
    }
  }

  const coverage = [];
  for (const [file, text, binary] of read) {
    try {
      const meta = JSON.parse(text());
      if (!/^\w+$/.test(meta?.model ?? "") || typeof meta.file !== "string") {
        throw new Error("not a coverage map");
      }
      const png = binary(meta.file);
      if (!png) throw new Error(`${meta.file} is missing`);
      coverage.push({ meta, png });
    } catch (error) {
      warn(`skipping coverage map ${file}: ${error.message}`);
    }
  }
  console.log(`prepare-docs: read ${coverage.length} coverage map(s)`);
  return coverage;
}

// Coverage is not versioned: it describes the external product as it is now,
// so every version's model page loads it from the site root.
function writeEmbeddingCoverage() {
  const target = join(siteRootDir, "coverage");
  rmSync(target, { recursive: true, force: true });
  if (allEmbeddingCoverage.length === 0) return;
  mkdirSync(target, { recursive: true });
  for (const { meta, png } of allEmbeddingCoverage) {
    writeFileSync(join(target, `${meta.model}.json`), `${JSON.stringify(meta, null, 2)}\n`);
    writeFileSync(join(target, `${meta.model}.png`), png);
  }
  console.log(`prepare-docs: wrote ${allEmbeddingCoverage.length} coverage map(s) under ${relative(repoRoot, target)}`);
}

function embeddingPreviews(root) {
  const models = allEmbeddingPreviews
    .filter(
      ({ meta }) =>
        meta.kind === "baseline" || existsSync(join(root, "models", meta.model, "config.json")),
    )
    .map(({ meta }) => ({
      id: meta.model,
      name: meta.name,
      kind: meta.kind ?? "model",
      // Below the site root (EmbeddingMap.vue).
      url: `previews/${meta.model}.tif`,
      extent: meta.spatial_extent,
      explained_variance: meta.explained_variance ?? null,
    }));
  return {
    has_models: models.length > 0,
    data: escapeHtml(JSON.stringify({ models })),
  };
}

// A size CDSE reports (e.g. usage.max_executor_memory) in GB, or null.
function usageGigabytes(entry) {
  const factor = { b: 1024 ** -3, kb: 1024 ** -2, mb: 1 / 1024, gb: 1, tb: 1024 };
  const unit = factor[String(entry?.unit ?? "").toLowerCase()];
  return isNumber(entry?.value) && unit ? entry.value * unit : null;
}

// The Optimization guide's bar chart (BenchmarkBars.vue): the resources each
// preview job (scripts/render-previews.py) took, i.e. what creating one
// model's embeddings of the example area and year costs. Previews written
// before render-previews.py recorded the usage have only their credits.
function previewUsage(root, has, up) {
  const bars = allEmbeddingPreviews
    .filter(
      ({ meta }) =>
        meta.kind === "baseline" || existsSync(join(root, "models", meta.model, "config.json")),
    )
    .map(({ meta }) => {
      // The processing time is recorded but not shown: it mostly reflects
      // CDSE's load, as on the benchmark pages (formatDuration).
      const usage = meta.usage ?? {};
      const values = {
        credits: meta.credits,
        cpu: usageHours(usage.cpu?.value, usage.cpu?.unit, "cpu"),
        memory: usageHours(usage.memory?.value, usage.memory?.unit, "memory"),
        peak_memory: usageGigabytes(usage.max_executor_memory),
      };
      return {
        id: meta.model,
        name: meta.name,
        baseline: meta.kind === "baseline",
        link: has(`models/${meta.model}/index.md`) ? `${up}models/${meta.model}/` : null,
        values: Object.fromEntries(Object.entries(values).filter(([, value]) => isNumber(value))),
      };
    })
    .filter((bar) => Object.keys(bar.values).length > 0);
  return {
    has_bars: bars.length > 0,
    data: escapeHtml(JSON.stringify({ bars })),
  };
}

// Text for Markdown prose and for a table cell (no column separators). Inline
// code shows entities literally, so it only drops the backticks.
function prose(value) {
  return escapeHtml(value ?? "");
}

function cell(value) {
  return prose(value).replace(/\|/g, "\\|");
}

function code(value) {
  return String(value ?? "").replace(/[`|]/g, "");
}

function isNumber(value) {
  return typeof value === "number" && Number.isFinite(value);
}

// A metric with its uncertainty on a second line: the standard deviation over
// label draws, or for runs from before those, a 95% bootstrap interval.
function formatMetric(value, sd, interval) {
  if (!isNumber(value)) return "—";
  const text = value.toFixed(2);
  if (isNumber(sd)) return `${text}<br><small>± ${sd.toFixed(2)}</small>`;
  if (!Array.isArray(interval) || !interval.every(isNumber)) return text;
  return `${text}<br><small>${interval[0].toFixed(2)}–${interval[1].toFixed(2)}</small>`;
}

// CDSE reports job usage integrated over time: CPU in cpu-seconds and memory
// in mb-seconds. Hours read better; other units are shown as reported.
function formatUsage(value, unit) {
  if (!isNumber(value)) return "—";
  const normalized = String(unit ?? "").toLowerCase();
  if (normalized === "cpu-seconds") return `${(value / 3600).toFixed(2)} CPU-h`;
  if (normalized === "mb-seconds") {
    return `${(value / 1024 / 3600).toFixed(2)} GB-h`;
  }
  return `${value} ${cell(unit)}`.trim();
}

// Only the templates of releases up to v0.5 show the processing time; it
// mostly measures CDSE queueing, so the current pages leave it out.
function formatDuration(seconds) {
  if (!isNumber(seconds)) return "—";
  const total = Math.round(seconds);
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")} min`;
}

function formatCredits(value) {
  return isNumber(value) ? value.toFixed(1) : "—";
}

function formatDate(value) {
  const match = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})/.exec(value ?? "");
  return match ? `${match[1]} ${match[2]} UTC` : cell(value);
}

function runLink(run) {
  return typeof run.run_url === "string" && /^https:\/\//.test(run.run_url)
    ? `[workflow run](${run.run_url})`
    : "local run";
}

const repositoryUrl = "https://github.com/danlooo/fair-geo-fm";

// Runs written before the trigger was recorded were all started by hand.
function runTrigger(run) {
  return run.run?.trigger === "release" ? "release" : "manual";
}

// The benchmarks a version documents, each with its own pages under
// /benchmarks/<id>/: every directory benchmarks/<id>/ with a config.json.
// The directory name is the benchmark's id.
function benchmarkConfigs(root) {
  const directory = join(root, "benchmarks");
  if (!existsSync(directory)) return [];
  const configs = readdirSync(directory, { withFileTypes: true })
    .filter((entry) => entry.isDirectory())
    .map((entry) => ({ id: entry.name, file: join(directory, entry.name, "config.json") }))
    .filter(({ file }) => existsSync(file))
    .sort((a, b) => (a.file < b.file ? -1 : a.file > b.file ? 1 : 0))
    .map(({ id, file }) => ({ ...JSON.parse(readFileSync(file, "utf8")), id }));
  return configs;
}

function benchmarkTemplate(root, name) {
  return join(root, "benchmarks", name);
}

// Runs written before results recorded the benchmark's id all belong to the
// first benchmark.
function runBenchmarkId(run) {
  return run.benchmark?.id ?? benchmarkConfigs(repoRoot)[0]?.id;
}

// Which run of a benchmark a version's pages show. A manual run is a
// development result: it appears on main, never on a release. A release shows
// only the run its own release triggered.
// A benchmark's runs are those recorded under its id or under one of its
// `former_ids` (a renamed benchmark keeps its earlier runs).
function benchmarkRunsFor(version, bench) {
  const ids = [bench.id, ...(bench.former_ids ?? [])];
  const benchmarkRuns = allBenchmarkRuns.filter((run) => ids.includes(runBenchmarkId(run)));
  if (isReleaseVersion(version)) {
    return {
      latest: benchmarkRuns.find(
        (run) => runTrigger(run) === "release" && run.run.ref === version,
      ),
      empty:
        "No benchmark has been published for this release. Only a run " +
        "triggered by publishing the release appears on its pages; manual " +
        "runs are shown on the development version (`main`).",
    };
  }
  return {
    latest: benchmarkRuns[0],
    empty:
      "No benchmark run has been published yet. Start the `benchmark` " +
      "workflow from the repository's Actions tab, or publish a release.",
  };
}

// Results written before a run could hold several tasks (schema 1: one task,
// its results carrying the job usage) in the schema 2 shape the page reads.
function normalizeRun(run) {
  if (Array.isArray(run.tasks)) return run;
  const task = run.task ?? {};
  return {
    ...run,
    benchmark: {
      name: task.name,
      description: task.description,
      spatial_extent: task.spatial_extent,
      temporal_extent: task.temporal_extent,
      label_source: task.label_source,
      samples: "parcels",
      interior_buffer_m: task.interior_buffer_m,
      block_size_m: task.block_size_m,
      folds: task.folds,
      train_fraction: 1,
    },
    tasks: [{ ...task, negative_class: "other", results: run.results ?? [] }],
    sources: run.results ?? [],
  };
}

// Default row order of the tables (readers can re-sort them): results by
// ROC AUC, best first; resource usage by openEO credits, cheapest first.
// Rows without the value (a failed source) go last.
function orderedBy(rows, value, direction) {
  return [...(rows ?? [])].sort((a, b) => {
    const x = value(a);
    const y = value(b);
    if (!isNumber(x) || !isNumber(y)) return Number(!isNumber(x)) - Number(!isNumber(y));
    return direction === "ascending" ? x - y : y - x;
  });
}

const openeoCredits = (result) => result.credits;

// Benchmark types (`type` in config.json; BENCHMARK_TYPES in
// scripts/benchmark_classifier.py) with their badge text, the metrics their
// result tables show and the one they are sorted by. Configs and runs from
// before the type was recorded are all binary classifications.
const BENCHMARK_TYPES = {
  binary_classification: {
    name: "Binary classification",
    probe: "classifier",
    metrics: ["accuracy", "sensitivity", "specificity", "balanced_accuracy", "roc_auc"],
    sort: ["roc_auc", "descending"],
  },
  regression: {
    name: "Regression",
    probe: "regressor",
    metrics: ["rmse", "r2", "spearman", "pearson"],
    sort: ["r2", "descending"],
  },
};

const METRIC_HEADERS = {
  accuracy: "Accuracy",
  sensitivity: "Sensitivity",
  specificity: "Specificity",
  balanced_accuracy: "Balanced accuracy",
  roc_auc: "ROC AUC",
  rmse: "RMSE",
  r2: "R²",
  spearman: "Spearman ρ",
  pearson: "Pearson r",
};

function benchmarkType(bench) {
  return bench?.type === "regression" ? "regression" : "binary_classification";
}

// A metric's column header; RMSE carries the target's unit.
function metricHeader(name, unit) {
  return name === "rmse" && unit ? `RMSE (${unit})` : METRIC_HEADERS[name];
}

// The baseline's name everywhere on the site, whatever name its runs recorded,
// and its page (benchmarks/baseline.md), served where a model's page would be.
const BASELINE_NAME = "Baseline Sentinel 2";
const BASELINE_PAGE = "models/s2_baseline/index.md";

function displayName(result) {
  return result.kind === "baseline" || result.id === "s2_baseline"
    ? BASELINE_NAME
    : String(result.name ?? result.id);
}

// A source's name, linked to the page `sourceLink` gives for it, if any (an
// older version may predate the model's or the baseline's pages).
// Absolute links get the version prefix from the versioning plugin, like the
// guide's model links.
function sourceName(result, sourceLink) {
  const name = cell(displayName(result));
  const link = sourceLink(result.id);
  return link ? `[${name}](${link})` : name;
}

// "(failed)" after a source's name, with its error (e.g. the CDSE job's
// MemoryError) as the tooltip. Escaped for an HTML attribute in a table cell.
function failedLabel(result) {
  const error = String(result.error ?? "").trim();
  if (!error) return "<small>(failed)</small>";
  const title = escapeHtml(error).replace(/\|/g, "&#124;");
  return `<small title="${title}">(failed)</small>`;
}

// One task's metrics as a Markdown table. The template cannot nest loops, so
// the rows of every task are rendered here.
function resultsTable(results, sourceLink, type = "binary_classification", unit = "") {
  const { metrics, sort } = BENCHMARK_TYPES[type];
  const sortValue = (result) => (result.status === "ok" ? result.metrics?.[sort[0]] : undefined);
  const rows = orderedBy(results, sortValue, sort[1]).map((result) => {
    const ok = result.status === "ok";
    const metric = (name) =>
      ok
        ? formatMetric(result.metrics?.[name], result.sd?.[name], result.ci95?.[name])
        : "—";
    const cells = [
      `${sourceName(result, sourceLink)}${ok ? "" : ` ${failedLabel(result)}`}`,
      ...metrics.map(metric),
    ];
    return `| ${cells.join(" | ")} |`;
  });
  return [
    `| Source | ${metrics.map((name) => metricHeader(name, unit)).join(" | ")} |`,
    `| --- | ${metrics.map(() => "--:").join(" | ")} |`,
    ...rows,
  ].join("\n");
}

// Every metric of every type, for the overview chart.
const METRIC_COLUMNS = [
  ...new Set(Object.values(BENCHMARK_TYPES).flatMap((type) => type.metrics)),
];

// The labels file at the commit a run used: benchmarks/<id>/ since
// benchmarks have their own directories, benchmarks/ for runs from before,
// when that commit (which a shallow clone may lack) still has it there.
function labelsPath(commit, area) {
  const file = area.labels ?? "labels.geojson";
  const legacy = `benchmarks/${file}`;
  if (!/^[0-9a-f]{40}$/.test(commit)) return `benchmarks/${area.id}/${file}`;
  try {
    execFileSync("git", ["cat-file", "-e", `${commit}:${legacy}`], {
      cwd: repoRoot,
      stdio: "ignore",
    });
    return legacy;
  } catch {
    return `benchmarks/${area.id}/${file}`;
  }
}

// Values for the benchmark templates: the selected run in full, with only the
// sources `include` accepts. Every key is always present, so the templates
// render the same way with and without runs.
function benchmarkTemplateValues(
  { latest, empty },
  sourceLink = () => null,
  include = () => true,
  configType = "binary_classification",
) {
  const values = {
    has_runs: Boolean(latest),
    empty_message: empty,
    latest: {
      date: "",
      trigger: "",
      ref: "",
      commit: "",
      commit_url: "",
      run_link: "",
      area_name: "",
      area_description: "",
      samples: "",
      interior_buffer_m: "",
      buffer_sentence: "",
      block_size_m: "",
      folds: "",
      train_fraction: "",
      label_draws: "",
      uncertainty: "",
      extent: "",
      period: "",
      label_source: "",
      labels_url: "",
      is_classification: false,
      is_regression: false,
      tasks: [],
      multiple_tasks: false,
      usage: [],
      has_skipped: false,
      skipped: [],
    },
  };
  if (!latest) return values;

  const area = latest.benchmark ?? {};
  const type = area.type ? benchmarkType(area) : configType;
  const extent = area.spatial_extent ?? {};
  const source = area.label_source ?? {};
  const commit = typeof latest.run.commit === "string" ? latest.run.commit : "";
  const fraction = isNumber(area.train_fraction) ? area.train_fraction : 1;
  values.latest = {
    date: formatDate(latest.run.date),
    trigger: runTrigger(latest) === "release" ? "Release" : "Manual",
    ref: code(latest.run.ref),
    commit: prose(commit.slice(0, 7)),
    commit_url: /^[0-9a-f]{40}$/.test(commit)
      ? `${repositoryUrl}/commit/${commit}`
      : repositoryUrl,
    run_link: runLink(latest.run),
    area_name: prose(area.name),
    area_description: prose(area.description),
    // Runs written before results recorded the samples were all of parcels.
    samples: prose(area.samples ?? "parcels"),
    interior_buffer_m: prose(area.interior_buffer_m),
    // The template language has no nested blocks, so the optional sentence is
    // composed here.
    buffer_sentence:
      isNumber(area.interior_buffer_m) && area.interior_buffer_m > 0
        ? `Every polygon is shrunk by ${prose(area.interior_buffer_m)} m to avoid mixed pixels at its edges. `
        : "",
    block_size_m: prose(area.block_size_m),
    folds: prose(area.folds),
    train_fraction: `${Math.round(fraction * 100)}%`,
    label_draws: prose(isNumber(area.label_draws) ? area.label_draws : 1),
    uncertainty: latest.tasks.some((task) =>
      (task.results ?? []).some((result) => result.sd),
    )
      ? "its standard deviation over the random draws of training labels"
      : "its 95% bootstrap interval over samples",
    extent: ["west", "south", "east", "north"]
      .map((key) => prose(extent[key]))
      .join(", "),
    period: (area.temporal_extent ?? []).map(prose).join(" to "),
    label_source: /^https:\/\//.test(source.url ?? "")
      ? `[${prose(source.title)}](${source.url}) (${prose(source.publisher)}, ${prose(source.license)})`
      : prose(source.title),
    labels_url: `${repositoryUrl}/blob/${commit || "main"}/${labelsPath(commit, area)}`,
    // The methods differ by type; the template cannot nest blocks, so they
    // are only set with a run.
    is_classification: type !== "regression",
    is_regression: type === "regression",
    // A run with several tasks labels each task's table.
    multiple_tasks: latest.tasks.length > 1,
    tasks: latest.tasks.map((task) => ({
      name: prose(task.name),
      description: prose(task.description),
      positive_class: prose(task.positive_class),
      negative_class: prose(task.negative_class),
      unit: prose(task.unit),
      parcels: prose(task.parcels),
      positives: prose(task.positives),
      negatives: prose(task.negatives),
      blocks: prose(task.blocks),
      // The column the table is sorted by at first, as its header reads.
      sort_column: metricHeader(BENCHMARK_TYPES[type].sort[0], task.unit),
      sort_direction: BENCHMARK_TYPES[type].sort[1],
      table: resultsTable((task.results ?? []).filter(include), sourceLink, type, task.unit),
    })),
    usage: orderedBy(
      (latest.sources ?? []).filter(include),
      openeoCredits,
      "ascending",
    ).map((result) => ({
      name: sourceName(result, sourceLink),
      credits: formatCredits(result.credits),
      cpu: formatUsage(result.cpu, result.cpu_unit),
      memory: formatUsage(result.memory, result.memory_unit),
      processing_time: formatDuration(result.processing_time),
    })),
    // The models the run left out (skip_models in the benchmark's config.json
    // when it ran), with the reason; they have no results to show it.
    has_skipped: Object.keys(area.skip_models ?? {}).length > 0,
    skipped: Object.entries(area.skip_models ?? {}).map(([id, reason]) => ({
      name: sourceName(
        { id, name: modelConfig(join(repoRoot, "models", id)).name ?? id },
        sourceLink,
      ),
      reason: prose(reason),
    })),
  };
  return values;
}

// A model's udf-dependency-archives, derived from its config.json because the
// graph templates are only rendered by Python. Mirrors model_archives in
// scripts/benchmark_classifier.py; build-benchmark-classifier.py --check
// compares that derivation with every rendered graph.
function benchmarkDependencyArchives(config, filesBaseUrl) {
  const archives = [];
  const runtime = typeof config?.runtime === "string" ? config.runtime.trim() : "";
  if (runtime) archives.push(`${filesBaseUrl}/runtimes/${runtime}.zip#feature_deps`);
  const weights =
    typeof config?.weights_archive === "string" ? config.weights_archive.trim() : "";
  if (weights) {
    const path =
      typeof config.weights_archive_path === "string" && config.weights_archive_path.trim()
        ? config.weights_archive_path.trim()
        : "weights";
    archives.push(`${filesBaseUrl}/weights/${weights}.zip#${path}`);
  }
  // The classifier's scikit-learn runtime (CLASSIFIER_RUNTIME and
  // CLASSIFIER_ARCHIVE_ALIAS in scripts/benchmark_classifier.py).
  archives.push(`${filesBaseUrl}/runtimes/py311-sklearn.zip#sklearn_deps`);
  return archives;
}

// Where a benchmark's classifier process is published below a base URL or a
// version folder (published_path in scripts/benchmark_classifier.py).
function classifierPath(id) {
  return `benchmarks/${id}/process_graph.json`;
}

// Per benchmark, the models whose classification graph their page shows, with
// the embedding node's namespace and arguments (see writeBenchmarkGraphs).
const benchmarkGraphModels = new Map();
const benchmarkModelCache = new Map();

function benchmarkModelIds(root) {
  const models = join(root, "models");
  if (!existsSync(models)) return [];
  return readdirSync(models, { withFileTypes: true })
    .filter(
      (entry) =>
        entry.isDirectory() &&
        existsSync(join(models, entry.name, "config.json")) &&
        existsSync(join(models, entry.name, "process_graph.json.j2")),
    )
    .map((entry) => entry.name)
    .sort();
}

// Every model of a benchmark's model pages, with its "Run the classifier" tabs
// rendered from benchmarks/usage.md.j2 (mirrors render_usage in
// scripts/benchmark_classifier.py, which test-models.py runs).
function benchmarkModelEntries(root, version, bench) {
  const key = `${root}\0${version}\0${bench.id}`;
  if (benchmarkModelCache.has(key)) return benchmarkModelCache.get(key);
  const template = join(root, "benchmarks", "usage.md.j2");
  const text = readFileSync(template, "utf8");
  const overrides = {
    spatial_extent: bench.spatial_extent,
    temporal_extent: bench.temporal_extent,
    projection: bench.projection,
  };
  // Models the benchmark skips (skip_models) have no page there.
  const skipped = bench.skip_models ?? {};
  const entries = benchmarkModelIds(root)
    .filter((model) => !skipped[model])
    .map((model) => {
      const config = modelConfig(join(root, "models", model));
      const required = (config.parameters ?? [])
        .filter((parameter) => parameter?.required)
        .map((parameter) => ({
          ...parameter,
          example:
            parameter.name in overrides ? overrides[parameter.name] : parameter.example,
        }));
      const base = modelTemplateValues(version, model);
      const usage = renderTemplate(
        text,
        {
          model,
          config,
          process_graph_url: base.process_graph_url,
          classifier_id: `${bench.id}_${BENCHMARK_TYPES[benchmarkType(bench)].probe}`,
          probe: BENCHMARK_TYPES[benchmarkType(bench)].probe,
          result_name: benchmarkType(bench) === "regression" ? "prediction" : "classification",
          classifier_url: `${base.base_url}/${classifierPath(bench.id)}`,
          docs_url: `${siteBaseUrl}/${version}/benchmarks/${bench.id}/`,
          model_docs_url: base.docs_url,
          dependency_archives: benchmarkDependencyArchives(config, base.base_url),
          required_parameters: required.map((parameter) => ({
            ...parameter,
            example_json: exampleJson(parameter.example),
            example_python: examplePython(parameter.example),
            example_r: exampleR(parameter.example),
          })),
        },
        template,
      );
      return {
        model,
        name: prose(config.name ?? model),
        usage,
        graph: {
          model,
          process_graph_url: base.process_graph_url,
          docs_url: base.docs_url,
          arguments: Object.fromEntries(
            required.map((parameter) => [parameter.name, parameter.example]),
          ),
        },
      };
    });
  if (entries.length > 0) {
    benchmarkGraphModels.set(bench.id, entries.map((entry) => entry.graph));
  }
  benchmarkModelCache.set(key, entries);
  return entries;
}

const GEO_BENCH_2_LINKS = [
  { name: "GEO-Bench-2 paper", url: "https://arxiv.org/abs/2511.15658", note: "" },
  { name: "GEO-Bench-2 code", url: "https://github.com/The-AI-Alliance/GEO-Bench-2", note: "" },
];

// The benchmark page's links, from its config.json: GEO-Bench-2 for a
// benchmark adopted from it (its description or label source names it), then
// the label source.
function benchmarkLinks(bench) {
  const source = bench.label_source ?? {};
  const mentions = [bench.description, source.title, source.publisher].some((text) =>
    /GEO-Bench-2/.test(text ?? ""),
  );
  const links = mentions ? [...GEO_BENCH_2_LINKS] : [];
  if (/^https:\/\//.test(source.url ?? "")) {
    links.push({
      name: prose(source.title ?? source.url),
      url: source.url,
      note: [source.publisher, source.license].filter(Boolean).map(prose).join(", "),
    });
  }
  return links;
}

// Values every benchmark template gets for one benchmark: its config, its
// pages and the selected run, restricted to the sources `include` accepts.
function benchmarkValues(bench, version, sourceLink, include) {
  return {
    id: bench.id,
    name: prose(bench.name ?? bench.id),
    description: prose(bench.description),
    // The description for a card on the overview, which is itself a link:
    // Markdown links reduced to their text.
    summary: prose(String(bench.description ?? "").replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")),
    page: `/benchmarks/${bench.id}/`,
    // The same page for a VPButton, which adds the base like a Markdown link.
    page_button: `/benchmarks/${bench.id}/`,
    // The type's badge and the wording that depends on it.
    type: benchmarkType(bench),
    type_name: BENCHMARK_TYPES[benchmarkType(bench)].name,
    is_regression: benchmarkType(bench) === "regression",
    is_classification: benchmarkType(bench) !== "regression",
    probe: BENCHMARK_TYPES[benchmarkType(bench)].probe,
    tasks: (bench.tasks ?? []).map((task) => ({
      name: prose(task.name),
      description: prose(task.description),
    })),
    links: benchmarkLinks(bench),
    ...benchmarkTemplateValues(
      benchmarkRunsFor(version, bench),
      sourceLink,
      include,
      benchmarkType(bench),
    ),
  };
}

// CDSE usage in the units the tables show (formatUsage); other units have no
// common scale, so the overview chart leaves them out.
function usageHours(value, unit, perHour) {
  const normalized = String(unit ?? "").toLowerCase();
  if (!isNumber(value)) return null;
  if (normalized === "cpu-seconds" && perHour === "cpu") return value / 3600;
  if (normalized === "mb-seconds" && perHour === "memory") return value / 1024 / 3600;
  return null;
}

// The overview chart's points (BenchmarkScatter.vue): one per source and task
// of each benchmark's selected run, with its performance metrics, their
// standard deviations, and the source's job usage. `models` fixes the color
// order by model id, so a model keeps its color whichever models have results.
// Links are relative to the page, so they keep the version prefix without the
// versioning plugin's Markdown rewriting: `up` leads from the page to the
// version root ("../" from benchmarks/index.md or a guide page, "./" from
// the home page).
function benchmarkOverviewData(root, version, has, up = "../") {
  const series = new Map();
  const groups = [];
  const points = [];
  for (const bench of benchmarkConfigs(root)) {
    const { latest } = benchmarkRunsFor(version, bench);
    if (!latest) continue;
    const usage = new Map((latest.sources ?? []).map((source) => [source.id, source]));
    const multiple = latest.tasks.length > 1;
    latest.tasks.forEach((task, index) => {
      const group = `${bench.id}/${task.id ?? index}`;
      groups.push({
        id: group,
        benchmark: bench.id,
        type: benchmarkType(bench),
        name: multiple
          ? `${bench.name ?? bench.id}: ${task.name ?? task.id}`
          : String(bench.name ?? bench.id),
        link: has(`benchmarks/${bench.id}/index.md`) ? `${up}benchmarks/${bench.id}/` : null,
      });
      for (const result of task.results ?? []) {
        if (result.status !== "ok") continue;
        const job = usage.get(result.id) ?? {};
        const values = {
          ...Object.fromEntries(
            METRIC_COLUMNS.map((name) => [name, result.metrics?.[name]]),
          ),
          credits: job.credits,
          cpu: usageHours(job.cpu, job.cpu_unit, "cpu"),
          memory: usageHours(job.memory, job.memory_unit, "memory"),
        };
        if (!series.has(result.id)) {
          series.set(result.id, {
            id: result.id,
            name: displayName(result),
            baseline: result.kind === "baseline",
            link: has(`models/${result.id}/index.md`) ? `${up}models/${result.id}/` : null,
          });
        }
        points.push({
          series: result.id,
          group,
          values: Object.fromEntries(
            Object.entries(values).filter(([, value]) => isNumber(value)),
          ),
          sd: Object.fromEntries(
            Object.entries(result.sd ?? {}).filter(([, value]) => isNumber(value)),
          ),
          link: has(`benchmarks/${bench.id}/${result.id}/index.md`)
            ? `${up}benchmarks/${bench.id}/${result.id}/`
            : null,
        });
      }
    });
  }
  // Every model of the ref takes a color slot in id order; the baseline is
  // drawn in neutral gray after them.
  const order = benchmarkModelIds(root);
  const rank = (entry) =>
    entry.baseline ? Infinity : order.includes(entry.id) ? order.indexOf(entry.id) : order.length;
  const models = [...series.values()].sort(
    (a, b) => rank(a) - rank(b) || a.id.localeCompare(b.id),
  );
  for (const model of models) {
    model.slot = model.baseline ? null : order.includes(model.id) ? order.indexOf(model.id) : null;
  }
  let next = order.length;
  for (const model of models) {
    if (!model.baseline && model.slot === null) model.slot = next++;
  }
  const types = Object.keys(BENCHMARK_TYPES)
    .filter((type) => groups.some((group) => group.type === type))
    .map((type) => ({ id: type, name: BENCHMARK_TYPES[type].name }));
  return { has_points: points.length > 0, series: models, groups, points, types };
}

// Values for a template that shows the overview chart: whether there is
// anything to plot, and the data for the chart's one attribute. Vue decodes
// the entities, so the JSON reaches the component unchanged.
function benchmarkOverview(root, version, has, up = "../") {
  const data = benchmarkOverviewData(root, version, has, up);
  return { has_points: data.has_points, data: escapeHtml(JSON.stringify(data)) };
}

// Values for a model page's Benchmarks section: the overview chart, shown
// only when the model has a point to highlight. Links lead from
// models/<id>/index.md to the version root.
function modelBenchmarks(root, version, has, model) {
  const data = benchmarkOverviewData(root, version, has, "../../");
  return {
    has_points: data.points.some((point) => point.series === model),
    data: escapeHtml(JSON.stringify(data)),
  };
}

// Values for a benchmark page's chart: the overview chart, shown only when
// the benchmark has a point to highlight. Links lead from
// benchmarks/<id>/index.md to the version root.
function benchmarkPageOverview(root, version, has, id) {
  const data = benchmarkOverviewData(root, version, has, "../../");
  const groups = new Set(data.groups.filter((group) => group.benchmark === id).map((group) => group.id));
  return {
    has_points: data.points.some((point) => groups.has(point.group)),
    data: escapeHtml(JSON.stringify(data)),
  };
}

// The sentence describing a benchmark run (benchmarks/run.md.j2), or nothing
// without one.
function benchmarkRun(root, values) {
  if (!values?.has_runs) return "";
  const template = benchmarkTemplate(root, "run.md.j2");
  return renderTemplate(readFileSync(template, "utf8"), { run: values }, template).trim();
}

// Render one page under benchmarks/: the overview (benchmarks/index.md, one
// card per benchmark), a benchmark (benchmarks/<id>/index.md) or one model
// on a benchmark (benchmarks/<id>/<model>/index.md).
// The benchmark page's map (BenchmarkMap.vue): the labels file published next
// to the page (siteAssets), the label field and each task's classes, from the
// benchmark's config.json of the rendered ref.
function benchmarkMap(bench, labels = "labels.geojson") {
  const data = {
    labels,
    type: benchmarkType(bench),
    field: bench.label_field,
    samples: bench.samples ?? "samples",
    extent: bench.spatial_extent ?? null,
    year: Number.parseInt(bench.temporal_extent?.[0], 10) || null,
    tasks: (bench.tasks ?? []).map((task) => ({
      id: task.id,
      name: task.name,
      positive_class: task.positive_class,
      negative_class: task.negative_class,
      positive_values: task.positive_values ?? [],
      negative_values: task.negative_values ?? [],
      unit: task.unit ?? "",
    })),
  };
  return { data: escapeHtml(JSON.stringify(data)) };
}

// The overview's map of the benchmark areas (BenchmarkSites.vue): the center
// of each benchmark's spatial extent, linking to its page.
function benchmarkSites(root) {
  const sites = benchmarkConfigs(root)
    .filter((bench) => bench.spatial_extent)
    .map((bench) => {
      const { west, south, east, north } = bench.spatial_extent;
      return {
        id: bench.id,
        name: bench.name ?? bench.id,
        link: `./${bench.id}/`,
        lat: (south + north) / 2,
        lon: (west + east) / 2,
      };
    });
  return { has_sites: sites.length > 0, data: escapeHtml(JSON.stringify(sites)) };
}

function renderBenchmarkPage(text, from, to, root, version, pages) {
  const [, id, model] = to.replace(/\/?index\.md$/, "").split("/");
  const has = (page) => pages.has(page);
  const modelPage = (source) =>
    has(`models/${source}/index.md`) ? `/models/${source}/` : null;

  if (!id) {
    // One card per benchmark, linking to its page, where its results are.
    const benchmarks = benchmarkConfigs(root).map((bench) => {
      benchmarkModelEntries(root, version, bench);
      return benchmarkValues(bench, version, modelPage, () => true);
    });
    // All benchmarks run together for one ref, so the run is described once,
    // by the most recent run shown.
    const [latest] = benchmarks
      .filter((values) => values.has_runs)
      .sort((a, b) => b.latest.date.localeCompare(a.latest.date));
    return renderTemplate(
      text,
      {
        benchmarks,
        overview: benchmarkOverview(root, version, has),
        sites: benchmarkSites(root),
        run: benchmarkRun(root, latest),
      },
      from,
    );
  }

  const bench = benchmarkConfigs(root).find((entry) => entry.id === id);
  const entries = benchmarkModelEntries(root, version, bench);
  const methodsTemplate = benchmarkTemplate(root, "methods.md.j2");
  const methods = (values) =>
    renderTemplate(readFileSync(methodsTemplate, "utf8"), { benchmark: values }, methodsTemplate);
  const resultsTemplate = benchmarkTemplate(root, "results.md.j2");
  const results = (values) =>
    renderTemplate(readFileSync(resultsTemplate, "utf8"), { benchmark: values }, resultsTemplate);
  if (!model) {
    // Its result table links each model to the model's page on the benchmark,
    // as the overview does.
    const link = (source) =>
      has(`benchmarks/${id}/${source}/index.md`) ? `/benchmarks/${id}/${source}/` : modelPage(source);
    const values = benchmarkValues(bench, version, link, () => true);
    return renderTemplate(
      text,
      {
        benchmark: values,
        map: benchmarkMap(bench),
        overview: benchmarkPageOverview(root, version, has, id),
        run: benchmarkRun(root, values),
        results: results(values),
        methods: methods(values),
        models: entries.map((entry) => ({
          name: entry.name,
          page: `/benchmarks/${id}/${entry.model}/`,
        })),
      },
      from,
    );
  }

  // A model's page compares it with the baseline only; the overview has all.
  const entry = entries.find((candidate) => candidate.model === model);
  const values = benchmarkValues(
    bench,
    version,
    modelPage,
    (result) => result.id === model || result.kind === "baseline",
  );
  return renderTemplate(
    text,
    {
      benchmark: values,
      model: {
        id: model,
        name: entry.name,
        page: modelPage(model) ?? "",
        page_button: modelPage(model) ?? "",
        usage: entry.usage,
      },
      run: benchmarkRun(root, values),
      results: results(values),
    },
    from,
  );
}

// The graph the Benchmarks page shows for one model: the model's embedding
// process as one namespaced node, as in the usage examples, followed by the
// classifier process with its `data` parameter bound to the embeddings, and
// save_result.
function benchmarkGraph(classifier, entry) {
  const embeddings = `${entry.model}_embeddings1`;
  const nodes = {
    [embeddings]: {
      process_id: `${entry.model}_embeddings`,
      namespace: entry.process_graph_url,
      description: `Documentation: ${entry.docs_url}`,
      arguments: entry.arguments,
    },
  };
  let classified = null;
  for (const [id, node] of Object.entries(classifier.process_graph ?? {})) {
    const copy = structuredClone(node);
    for (const [name, value] of Object.entries(copy.arguments ?? {})) {
      if (
        value &&
        typeof value === "object" &&
        Object.keys(value).length === 1 &&
        value.from_parameter === "data"
      ) {
        copy.arguments[name] = { from_node: embeddings };
      }
    }
    if (copy.result) {
      delete copy.result;
      classified = id;
    }
    nodes[id] = copy;
  }
  if (!classified) throw new Error("the classifier process has no result node");
  nodes.save1 = {
    process_id: "save_result",
    arguments: { data: { from_node: classified }, format: "NETCDF" },
    result: true,
  };
  return { process_graph: nodes };
}

// Write benchmarks/<id>/<model>/process_graph.json for every model page of a
// benchmark, from the classifier process served next to it (writeStagingFiles,
// writeReleaseProcessGraphs), and the classifier's UDF as
// benchmarks/<id>/classifier-udf.py.
function writeBenchmarkGraphs() {
  let count = 0;
  for (const [id, entries] of benchmarkGraphModels) {
    const directory = join(publicDir, "benchmarks", id);
    const classifierFile = join(publicDir, classifierPath(id));
    if (!existsSync(classifierFile)) {
      warn(`benchmarks/${id}: no classifier process; the model pages show no graph`);
      continue;
    }
    const classifier = JSON.parse(readFileSync(classifierFile, "utf8"));
    // The classifier's UDF as a plain Python file, for readers who want the
    // central step of the benchmark without digging it out of the JSON.
    // Taken from the version's own classifier process, so it is the code
    // that runs.
    const udf = Object.values(classifier.process_graph ?? {})
      .flatMap((node) => Object.values(node.arguments?.process?.process_graph ?? {}))
      .find((node) => node.process_id === "run_udf")?.arguments?.udf;
    if (typeof udf === "string") {
      writeFileSync(join(directory, "classifier-udf.py"), udf);
    } else {
      warn(`benchmarks/${id}: the classifier process has no run_udf code`);
    }
    for (const entry of entries) {
      const target = join(directory, entry.model, "process_graph.json");
      mkdirSync(dirname(target), { recursive: true });
      writeFileSync(target, `${JSON.stringify(benchmarkGraph(classifier, entry), null, 2)}\n`);
      count += 1;
    }
  }
  console.log(`prepare-docs: wrote ${count} benchmark classification graph(s)`);
}

// Map canonical repository paths to site paths for one version.
// The shared model template is the source of truth for every model page, so it
// becomes each model's index.md; VitePress serves them as directory indexes.
function sitePages(root, version) {
  const pages = new Map();
  const add = (from, to) => {
    const file = join(root, from);
    if (existsSync(file)) pages.set(to, file);
  };

  // The home page is a template, for the overview chart.
  add("index.md.j2", "index.md");
  // Guide pages are Markdown, or templates (.md.j2) for the overview chart.
  // Every other file (a tutorial's code and figures) is copied next to its
  // page, for VitePress snippet includes and images.
  for (const file of filesBelow(join(root, "guide"))) {
    if (file.endsWith(".md.j2")) add(join("guide", file), join("guide", file.slice(0, -3)));
    else add(join("guide", file), join("guide", file));
  }
  add("models/index.md.j2", "models/index.md");
  // The benchmarks' baseline is no model, but its name links to a page like a
  // model's (BASELINE_PAGE).
  add("benchmarks/baseline.md", BASELINE_PAGE);

  const models = join(root, "models");
  const template = join(models, "model.md.j2");
  if (existsSync(models) && existsSync(template)) {
    for (const entry of readdirSync(models, { withFileTypes: true })) {
      if (!entry.isDirectory()) continue;
      if (!existsSync(join(models, entry.name, "config.json"))) continue;
      pages.set(join("models", entry.name, "index.md"), template);
    }
  }

  add("CONTRIBUTING.md", "contributing.md");

  // Each benchmark has a page with its methods, and one page per model that
  // shows the model's results and how to run the classifier with it.
  pages.set("benchmarks/index.md", benchmarkTemplate(root, "index.md.j2"));
  const modelIds = benchmarkModelIds(root);
  for (const bench of benchmarkConfigs(root)) {
    pages.set(`benchmarks/${bench.id}/index.md`, benchmarkTemplate(root, "benchmark.md.j2"));
    // A model the benchmark skips (skip_models in its config.json) gets no
    // page: it has no results there.
    for (const model of modelIds.filter((id) => !(bench.skip_models ?? {})[id])) {
      pages.set(`benchmarks/${bench.id}/${model}/index.md`, benchmarkTemplate(root, "model.md.j2"));
    }
  }
  return pages;
}

function writeTree(root, pages, destination, version) {
  rmSync(destination, { recursive: true, force: true });
  mkdirSync(destination, { recursive: true });
  for (const [to, from] of pages) {
    const target = join(destination, to);
    mkdirSync(dirname(target), { recursive: true });
    if (from.endsWith(".md") || from.endsWith(".md.j2")) {
      let text = readFileSync(from, "utf8");
      if (from.endsWith(".md.j2")) {
        if (to === "models/index.md") {
          text = renderModelsIndex(text, from, version);
        } else if (to === "index.md" || to.startsWith("guide/")) {
          const has = (page) => pages.has(page);
          const up = to === "index.md" ? "./" : "../";
          text = renderTemplate(
            text,
            {
              overview: benchmarkOverview(root, version, has, up),
              previews: embeddingPreviews(root),
              usage: previewUsage(root, has, up),
              // Where the examples fetch the published files: a release's
              // Zenodo record (process graphs, runtimes), main's staging
              // files; and this version's own site (benchmark labels, pages).
              files_url: zenodoReleases.get(version)?.filesBase ?? `${siteBaseUrl}/main`,
              site_url: `${siteBaseUrl}/${version}`,
              // A benchmark's labels map, for tutorials built on it; the
              // labels are published next to the benchmark's page.
              benchmark_maps: Object.fromEntries(
                benchmarkConfigs(root).map((bench) => [
                  bench.id,
                  benchmarkMap(
                    bench,
                    relative(dirname(to), join("benchmarks", bench.id, "labels.geojson")),
                  ),
                ]),
              ),
            },
            from,
          );
        } else if (to.startsWith("benchmarks/")) {
          text = renderBenchmarkPage(text, from, to, root, version, pages);
        } else {
          const model = to.split("/")[1];
          const dir = join(root, "models", model);
          const config = modelConfig(dir);
          const stac = stacConfig(dir);
          const has = (page) => pages.has(page);
          const benchmarks = modelBenchmarks(root, version, has, model);
          text = renderModelTemplate(text, version, model, from, config, stac, benchmarks);
        }
      }
      writeFileSync(target, text);
    } else {
      cpSync(from, target);
    }
  }
}

// Resolve the version records before rendering pages, so a release links its
// own record and DOI rather than the concept DOI.
const zenodoReleases = await fetchZenodoReleases();

// Read once; benchmarkRunsFor picks the version's runs from them.
const allBenchmarkRuns = loadBenchmarkRuns();
const allEmbeddingPreviews = loadEmbeddingPreviews();
const allEmbeddingCoverage = loadEmbeddingCoverage();

// For the VitePress config (docs/.vitepress/config.mjs): the version and the
// links of its navbar. The STAC catalog of a release is the one in its Zenodo
// record, as a URL a browser can fetch (stacDocumentUrl); main's is the
// staging tree. The Zenodo link of a release opens its own record, main's the
// concept DOI, which resolves to the latest release.
const release = zenodoReleases.get(siteVersion);
writeFileSync(
  join(docsRoot, ".vitepress", "version.json"),
  `${JSON.stringify(
    {
      version: siteVersion,
      stacCatalog: stacDocumentUrl(siteVersion, "catalog.json"),
      zenodoRecord: release?.recordUrl ?? `https://doi.org/${zenodoConceptDoi}`,
    },
    null,
    2,
  )}\n`,
);

rmSync(publicDir, { recursive: true, force: true });
writeTree(repoRoot, sitePages(repoRoot, siteVersion), sourcesDir, siteVersion);
writeTree(repoRoot, siteAssets(repoRoot), publicDir, siteVersion);
console.log(`prepare-docs: wrote ${siteVersion} to docs/src and docs/public`);

if (isReleaseVersion(siteVersion)) {
  await writeReleaseProcessGraphs();
} else {
  writeStagingFiles();
}
writeBenchmarkGraphs();
writeVueComponents();
writeFontAwesome();
writeThemeAssets();
writeEmbeddingPreviews();
writeEmbeddingCoverage();
writeTutorialFigures();
