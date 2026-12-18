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
import { normalizeRun, usageHours } from "./benchmarks.mjs";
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

// Benchmark runs are written by .github/workflows/_benchmark.yml as
// results/<run-id>.json on this orphan branch, which holds no site. Manual
// runs appear on main only; a release tag's page shows the run its release
// triggered (see benchmarkRunsFor). Set
// DOCS_BENCHMARK_RESULTS_DIR to read result files from a local directory
// instead, e.g. to preview a local scripts/benchmark.py run.
export const benchmarkBranch = "benchmark-results";

export function loadBenchmarkRuns() {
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
export const previewsBranch = "embedding-previews";

export function loadEmbeddingPreviews() {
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
export function writeEmbeddingPreviews() {
  const target = join(siteRootDir, "previews");
  rmSync(target, { recursive: true, force: true });
  if (state.allEmbeddingPreviews.length === 0) return;
  mkdirSync(target, { recursive: true });
  for (const { meta, tif } of state.allEmbeddingPreviews) {
    writeFileSync(join(target, `${meta.model}.tif`), tif);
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
export const coverageBranch = "embedding-coverage";

export function loadEmbeddingCoverage() {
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
export function writeEmbeddingCoverage() {
  const target = join(siteRootDir, "coverage");
  rmSync(target, { recursive: true, force: true });
  if (state.allEmbeddingCoverage.length === 0) return;
  mkdirSync(target, { recursive: true });
  for (const { meta, png } of state.allEmbeddingCoverage) {
    writeFileSync(join(target, `${meta.model}.json`), `${JSON.stringify(meta, null, 2)}\n`);
    writeFileSync(join(target, `${meta.model}.png`), png);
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
