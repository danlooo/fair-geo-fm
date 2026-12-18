// Files copied next to the pages: model files, staging or release files, and
// vendored front-end assets.

import {
  cpSync,
  existsSync,
  mkdirSync,
  readdirSync,
  statSync,
  writeFileSync,
} from "node:fs";
import { dirname, join } from "node:path";
import {
  benchmarkConfigs,
  benchmarkModelIds,
  classifierPath,
} from "./benchmarks.mjs";
import {
  assetsDir,
  filesBelow,
  publicDir,
  repoRoot,
  siteVersion,
  warn,
} from "./env.mjs";
import { state } from "./state.mjs";

// Non-markdown, non-template files in each model directory
// (process_graph.json, udf.py, config.json, stac.json). They are served next
// to the model page, e.g. /<version>/models/tessera_v2/process_graph.json.
// config.json is the model's single source of truth (display name, runtime,
// badge tags) and doubles as the published model record. The .j2 source
// templates are build inputs, not public assets.
export function siteAssets(root) {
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
export function runtimeAssets() {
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
export function weightAssets() {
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
export function writeStagingFiles() {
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
export async function writeReleaseProcessGraphs() {
  const release = state.zenodoReleases.get(siteVersion);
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
export const vueComponentsAssets = join(
  repoRoot,
  "node_modules",
  "@openeo",
  "vue-components",
  "assets",
);

export function writeVueComponents() {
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
export const fontAwesomeDir = join(
  repoRoot,
  "node_modules",
  "@fortawesome",
  "fontawesome-free",
);
export const fontAwesomeFiles = [
  "css/all.min.css",
  "webfonts/fa-brands-400.woff2",
  "webfonts/fa-regular-400.woff2",
  "webfonts/fa-solid-900.woff2",
];

export function writeFontAwesome() {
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
export function writeThemeAssets() {
  mkdirSync(publicDir, { recursive: true });
  const files = readdirSync(assetsDir).filter((file) => statSync(join(assetsDir, file)).isFile());
  for (const file of files) cpSync(join(assetsDir, file), join(publicDir, file));
  console.log(`prepare-docs: wrote ${files.join(", ")}`);
}
