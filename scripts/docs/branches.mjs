// The CI output kept on orphan branches (benchmark results, embedding
// previews, coverage maps, tutorial figures): reading and copying it.

import { execFileSync } from "node:child_process";
import {
  existsSync,
  mkdirSync,
  readFileSync,
  readdirSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { usageHours } from "./benchmarks.mjs";
import {
  escapeHtml,
  filesBelow,
  git,
  hasRef,
  publicDir,
  repoRoot,
  siteRootDir,
  warn,
} from "./env.mjs";
import { isNumber } from "./format.mjs";
import { state } from "./state.mjs";

// CI output kept on an orphan branch, below `dir`, or a local directory
// instead: the one the environment variable `env` names, or, when there is no
// branch, `local` (where a local run of the script writes) if it exists.
// `topLevel` reads only the top level of a local directory. Returns null, after
// warning that the site goes without `missing`, when there is neither. Paths
// are relative to `dir`; `label` names one in a warning.
function ciOutput({ branch, dir, env, local, topLevel = false, what, missing }) {
  const ref = [`origin/${branch}`, branch].find(hasRef);
  const localDir = local ? join(repoRoot, local) : "";
  const directory =
    process.env[env] || (!ref && localDir && existsSync(localDir) ? localDir : "");
  if (directory) {
    if (!process.env[env]) {
      warn(`no ${branch} branch; reading ${what} from ${relative(repoRoot, localDir)}/`);
    }
    const root = resolve(directory);
    const files = topLevel ? (existsSync(root) ? readdirSync(root) : []) : filesBelow(root);
    return {
      files,
      label: (file) => file,
      read: (file) => {
        const path = join(root, file);
        return existsSync(path) ? readFileSync(path) : null;
      },
    };
  }
  if (!ref) {
    warn(`no ${branch} branch; ${missing}`);
    return null;
  }
  const files = git(["ls-tree", "-r", "--name-only", ref, "--", dir])
    .split("\n")
    .filter(Boolean)
    .map((path) => relative(dir, path));
  const known = new Set(files);
  return {
    files,
    label: (file) => `${dir}/${file}`,
    read: (file) =>
      known.has(file)
        ? execFileSync("git", ["show", `${ref}:${dir}/${file}`], {
            cwd: repoRoot,
            maxBuffer: 256 * 1024 * 1024,
          })
        : null,
  };
}

// The JSON documents of `source` that name a model, each with the file its
// `file` field names next to it (a preview's GeoTIFF, a coverage map's PNG).
function metaWithFile(source, kind) {
  const loaded = [];
  for (const file of source.files.filter((name) => name.endsWith(".json"))) {
    try {
      const meta = JSON.parse(source.read(file).toString("utf8"));
      if (!/^\w+$/.test(meta?.model ?? "") || typeof meta.file !== "string") {
        throw new Error(`not ${kind}`);
      }
      const data = source.read(join(dirname(file), meta.file));
      if (!data) throw new Error(`${meta.file} is missing`);
      loaded.push({ meta, data });
    } catch (error) {
      warn(`skipping ${kind.replace(/^an? /, "")} ${source.label(file)}: ${error.message}`);
    }
  }
  return loaded;
}

// Benchmark runs are written by .github/workflows/_benchmark.yml as
// results/<run-id>.json on this orphan branch, which holds no site. Manual
// runs appear on main only; a release tag's page shows the run its release
// triggered (see benchmarkRunsFor). Set
// DOCS_BENCHMARK_RESULTS_DIR to read result files from a local directory
// instead, e.g. to preview a local scripts/benchmark.py run.
export const benchmarkBranch = "benchmark-results";

export function loadBenchmarkRuns() {
  const source = ciOutput({
    branch: benchmarkBranch,
    dir: "results",
    env: "DOCS_BENCHMARK_RESULTS_DIR",
    missing: "the Benchmarks page lists no runs",
  });
  const runs = [];
  for (const file of source?.files.filter((name) => name.endsWith(".json")) ?? []) {
    try {
      const run = JSON.parse(source.read(file).toString("utf8"));
      if (run?.schema !== 2) throw new Error(`result schema ${run?.schema} is not read`);
      if (typeof run.run?.date !== "string" || !Array.isArray(run.tasks)) {
        throw new Error("not a benchmark result");
      }
      runs.push(run);
    } catch (error) {
      warn(`skipping benchmark result ${source.label(file)}: ${error.message}`);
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
export const previewsBranch = "embedding-previews";

export function loadEmbeddingPreviews() {
  const source = ciOutput({
    branch: previewsBranch,
    dir: "previews",
    env: "DOCS_EMBEDDING_PREVIEWS_DIR",
    local: "previews-output",
    // render-previews.py keeps raw job downloads below the top level.
    topLevel: true,
    what: "embedding previews",
    missing: "the home page shows no embedding map",
  });
  const previews = source ? metaWithFile(source, "an embedding preview") : [];
  // Models by name, then the Sentinel-2 baseline, as on the Benchmarks page.
  const rank = ({ meta }) => (meta.kind === "baseline" ? 1 : 0);
  previews.sort((a, b) => rank(a) - rank(b) || a.meta.name.localeCompare(b.meta.name));
  console.log(`prepare-docs: read ${previews.length} embedding preview(s)`);
  return previews;
}

// Previews are not versioned: every version's home page loads them from the
// site root, and offers the models that version has, plus the baseline.
export function writeEmbeddingPreviews() {
  const target = join(siteRootDir, "previews");
  rmSync(target, { recursive: true, force: true });
  if (state.allEmbeddingPreviews.length === 0) return;
  mkdirSync(target, { recursive: true });
  for (const { meta, data } of state.allEmbeddingPreviews) {
    writeFileSync(join(target, `${meta.model}.tif`), data);
  }
  console.log(`prepare-docs: wrote ${state.allEmbeddingPreviews.length} embedding preview(s) under ${relative(repoRoot, target)}`);
}

// The figures of the tutorial pages: what each page's plt.show() displayed
// when scripts/test-tutorials.py ran its code, written by
// .github/workflows/_tutorials.yml as tutorials/<id>/figure_<n>.png on this
// orphan branch. Set DOCS_TUTORIAL_FIGURES_DIR to read <id>/figure_<n>.png
// from a local directory instead; without the branch, a local
// test-tutorials.py --output-dir tutorials-output run is used. Each version
// copies them next to its tutorial pages, as guide/tutorials/<id>/figures/.
export const tutorialFiguresBranch = "tutorial-figures";

export function writeTutorialFigures() {
  const source = ciOutput({
    branch: tutorialFiguresBranch,
    dir: "tutorials",
    env: "DOCS_TUTORIAL_FIGURES_DIR",
    local: "tutorials-output",
    what: "tutorial figures",
    missing: "the tutorial pages show no figures",
  });
  if (!source) return;
  let count = 0;
  for (const file of source.files) {
    const match = /^([\w-]+)\/(figure_\d+\.png)$/.exec(file.split("\\").join("/"));
    if (!match) continue;
    const target = join(publicDir, "guide", "tutorials", match[1], "figures", match[2]);
    mkdirSync(dirname(target), { recursive: true });
    writeFileSync(target, source.read(file));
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
export const coverageBranch = "embedding-coverage";

export function loadEmbeddingCoverage() {
  const source = ciOutput({
    branch: coverageBranch,
    dir: "coverage",
    env: "DOCS_EMBEDDING_COVERAGE_DIR",
    local: "coverage-output",
    topLevel: true,
    what: "coverage maps",
    missing: "model pages show no coverage map",
  });
  const coverage = source ? metaWithFile(source, "a coverage map") : [];
  console.log(`prepare-docs: read ${coverage.length} coverage map(s)`);
  return coverage;
}

// Coverage is not versioned: it describes the external product as it is now,
// so every version's model page loads it from the site root.
export function writeEmbeddingCoverage() {
  const target = join(siteRootDir, "coverage");
  rmSync(target, { recursive: true, force: true });
  if (state.allEmbeddingCoverage.length === 0) return;
  mkdirSync(target, { recursive: true });
  for (const { meta, data } of state.allEmbeddingCoverage) {
    writeFileSync(join(target, `${meta.model}.json`), `${JSON.stringify(meta, null, 2)}\n`);
    writeFileSync(join(target, `${meta.model}.png`), data);
  }
  console.log(`prepare-docs: wrote ${state.allEmbeddingCoverage.length} coverage map(s) under ${relative(repoRoot, target)}`);
}

export function embeddingPreviews(root) {
  const models = state.allEmbeddingPreviews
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
export function usageGigabytes(entry) {
  const factor = { b: 1024 ** -3, kb: 1024 ** -2, mb: 1 / 1024, gb: 1, tb: 1024 };
  const unit = factor[String(entry?.unit ?? "").toLowerCase()];
  return isNumber(entry?.value) && unit ? entry.value * unit : null;
}

// The Optimization guide's bar chart (BenchmarkBars.vue): the resources each
// preview job (scripts/render-previews.py) took, i.e. what creating one
// model's embeddings of the example area and year costs. Previews written
// before render-previews.py recorded the usage have only their credits.
export function previewUsage(root, has, up) {
  const bars = state.allEmbeddingPreviews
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
