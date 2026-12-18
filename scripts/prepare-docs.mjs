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
// Benchmarks page is filled from the `benchmark-results` branch, the home page
// map from the `embedding-previews` branch and the model pages' coverage maps
// from the `embedding-coverage` branch (see scripts/docs/branches.mjs). The
// rest lives in scripts/docs/ too; this file only collects the pages and
// writes them. Written:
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

import {
  cpSync,
  existsSync,
  mkdirSync,
  readFileSync,
  readdirSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import { dirname, join, relative } from "node:path";
import {
  siteAssets,
  writeFontAwesome,
  writeReleaseProcessGraphs,
  writeStagingFiles,
  writeThemeAssets,
  writeVueComponents,
} from "./docs/assets.mjs";
import {
  benchmarkConfigs,
  benchmarkMap,
  benchmarkModelIds,
  benchmarkOverview,
  benchmarkTemplate,
  modelBenchmarks,
  renderBenchmarkPage,
  writeBenchmarkGraphs,
} from "./docs/benchmarks.mjs";
import {
  embeddingPreviews,
  loadBenchmarkRuns,
  loadEmbeddingCoverage,
  loadEmbeddingPreviews,
  previewUsage,
  writeEmbeddingCoverage,
  writeEmbeddingPreviews,
  writeTutorialFigures,
} from "./docs/branches.mjs";
import {
  docsRoot,
  filesBelow,
  isReleaseVersion,
  publicDir,
  repoRoot,
  siteBaseUrl,
  siteVersion,
  sourcesDir,
} from "./docs/env.mjs";
import { BASELINE_PAGE } from "./docs/format.mjs";
import {
  modelConfig,
  renderModelTemplate,
  renderModelsIndex,
} from "./docs/models.mjs";
import { state } from "./docs/state.mjs";
import { renderTemplate } from "./docs/template.mjs";
import {
  fetchZenodoReleases,
  stacDocumentUrl,
  zenodoConceptDoi,
} from "./docs/zenodo.mjs";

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
              files_url: state.zenodoReleases.get(version)?.filesBase ?? `${siteBaseUrl}/main`,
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
          const has = (page) => pages.has(page);
          const benchmarks = modelBenchmarks(root, version, has, model);
          text = renderModelTemplate(text, version, model, from, config, benchmarks);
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
state.zenodoReleases = await fetchZenodoReleases();

// Read once; benchmarkRunsFor picks the version's runs from them.
state.allBenchmarkRuns = loadBenchmarkRuns();
state.allEmbeddingPreviews = loadEmbeddingPreviews();
state.allEmbeddingCoverage = loadEmbeddingCoverage();

// For the VitePress config (docs/.vitepress/config.mjs): the version and the
// links of its navbar. The STAC catalog of a release is the one in its Zenodo
// record, as a URL a browser can fetch (stacDocumentUrl); main's is the
// staging tree. The Zenodo link of a release opens its own record, main's the
// concept DOI, which resolves to the latest release.
const release = state.zenodoReleases.get(siteVersion);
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
