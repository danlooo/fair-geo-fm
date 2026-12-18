// Benchmark pages: runs, results, usage examples, maps and classifier graphs.

import { execFileSync } from "node:child_process";
import {
  existsSync,
  mkdirSync,
  readFileSync,
  readdirSync,
  writeFileSync,
} from "node:fs";
import { dirname, join } from "node:path";
import {
  escapeHtml,
  isReleaseVersion,
  publicDir,
  repoRoot,
  repositoryUrl,
  siteBaseUrl,
  warn,
} from "./env.mjs";
import {
  BENCHMARK_TYPES,
  METRIC_COLUMNS,
  benchmarkType,
  code,
  displayName,
  formatCredits,
  formatDate,
  formatDuration,
  formatUsage,
  isNumber,
  metricHeader,
  openeoCredits,
  orderedBy,
  prose,
  resultsTable,
  runLink,
  runTrigger,
  sourceName,
} from "./format.mjs";
import { modelConfig, modelTemplateValues } from "./models.mjs";
import { state } from "./state.mjs";
import {
  exampleJson,
  examplePython,
  exampleR,
  renderTemplate,
} from "./template.mjs";

// The benchmarks a version documents, each with its own pages under
// /benchmarks/<id>/: every directory benchmarks/<id>/ with a config.json.
// The directory name is the benchmark's id.
export function benchmarkConfigs(root) {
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

export function benchmarkTemplate(root, name) {
  return join(root, "benchmarks", name);
}

// Runs written before results recorded the benchmark's id all belong to the
// first benchmark.
export function runBenchmarkId(run) {
  return run.benchmark?.id ?? benchmarkConfigs(repoRoot)[0]?.id;
}

// Which run of a benchmark a version's pages show. A manual run is a
// development result: it appears on main, never on a release. A release shows
// only the run its own release triggered.
// A benchmark's runs are those recorded under its id or under one of its
// `former_ids` (a renamed benchmark keeps its earlier runs).
export function benchmarkRunsFor(version, bench) {
  const ids = [bench.id, ...(bench.former_ids ?? [])];
  const benchmarkRuns = state.allBenchmarkRuns.filter((run) => ids.includes(runBenchmarkId(run)));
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
export function normalizeRun(run) {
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

// The labels file at the commit a run used: benchmarks/<id>/ since
// benchmarks have their own directories, benchmarks/ for runs from before,
// when that commit (which a shallow clone may lack) still has it there.
export function labelsPath(commit, area) {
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
export function benchmarkTemplateValues(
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
export function benchmarkDependencyArchives(config, filesBaseUrl) {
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
export function classifierPath(id) {
  return `benchmarks/${id}/process_graph.json`;
}

// benchmarkModelEntries by root, version and benchmark: the overview, each
// benchmark page and writeBenchmarkGraphs all read them.
const benchmarkModelCache = new Map();

export function benchmarkModelIds(root) {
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
// scripts/benchmark_classifier.py, which test-models.py runs) and the
// embedding node's namespace and arguments of its classification graph.
export function benchmarkModelEntries(root, version, bench) {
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
  benchmarkModelCache.set(key, entries);
  return entries;
}

export const GEO_BENCH_2_LINKS = [
  { name: "GEO-Bench-2 paper", url: "https://arxiv.org/abs/2511.15658", note: "" },
  { name: "GEO-Bench-2 code", url: "https://github.com/The-AI-Alliance/GEO-Bench-2", note: "" },
];

// The benchmark page's links, from its config.json: GEO-Bench-2 for a
// benchmark adopted from it (its description or label source names it), then
// the label source.
export function benchmarkLinks(bench) {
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
export function benchmarkValues(bench, version, sourceLink, include) {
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
export function usageHours(value, unit, perHour) {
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
export function benchmarkOverviewData(root, version, has, up = "../") {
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
export function benchmarkOverview(root, version, has, up = "../") {
  const data = benchmarkOverviewData(root, version, has, up);
  return { has_points: data.has_points, data: escapeHtml(JSON.stringify(data)) };
}

// Values for a model page's Benchmarks section: the overview chart, shown
// only when the model has a point to highlight. Links lead from
// models/<id>/index.md to the version root.
export function modelBenchmarks(root, version, has, model) {
  const data = benchmarkOverviewData(root, version, has, "../../");
  return {
    has_points: data.points.some((point) => point.series === model),
    data: escapeHtml(JSON.stringify(data)),
  };
}

// Values for a benchmark page's chart: the overview chart, shown only when
// the benchmark has a point to highlight. Links lead from
// benchmarks/<id>/index.md to the version root.
export function benchmarkPageOverview(root, version, has, id) {
  const data = benchmarkOverviewData(root, version, has, "../../");
  const groups = new Set(data.groups.filter((group) => group.benchmark === id).map((group) => group.id));
  return {
    has_points: data.points.some((point) => groups.has(point.group)),
    data: escapeHtml(JSON.stringify(data)),
  };
}

// The sentence describing a benchmark run (benchmarks/run.md.j2), or nothing
// without one.
export function benchmarkRun(root, values) {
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
export function benchmarkMap(bench, labels = "labels.geojson") {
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
export function benchmarkSites(root) {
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

export function renderBenchmarkPage(text, from, to, root, version, pages) {
  const [, id, model] = to.replace(/\/?index\.md$/, "").split("/");
  const has = (page) => pages.has(page);
  const modelPage = (source) =>
    has(`models/${source}/index.md`) ? `/models/${source}/` : null;

  if (!id) {
    // One card per benchmark, linking to its page, where its results are.
    const benchmarks = benchmarkConfigs(root).map((bench) =>
      benchmarkValues(bench, version, modelPage, () => true),
    );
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
export function benchmarkGraph(classifier, entry) {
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
export function writeBenchmarkGraphs(root, version) {
  let count = 0;
  for (const bench of benchmarkConfigs(root)) {
    const { id } = bench;
    const entries = benchmarkModelEntries(root, version, bench).map((entry) => entry.graph);
    if (entries.length === 0) continue;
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
