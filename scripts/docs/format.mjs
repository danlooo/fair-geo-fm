// Formatting of benchmark results for the pages.

import { escapeHtml } from "./env.mjs";

// Text for Markdown prose and for a table cell (no column separators). Inline
// code shows entities literally, so it only drops the backticks.
export function prose(value) {
  return escapeHtml(value ?? "");
}

export function cell(value) {
  return prose(value).replace(/\|/g, "\\|");
}

export function code(value) {
  return String(value ?? "").replace(/[`|]/g, "");
}

export function isNumber(value) {
  return typeof value === "number" && Number.isFinite(value);
}

// A metric with its uncertainty on a second line: the standard deviation over
// label draws, or for runs from before those, a 95% bootstrap interval.
export function formatMetric(value, sd, interval) {
  if (!isNumber(value)) return "—";
  const text = value.toFixed(2);
  if (isNumber(sd)) return `${text}<br><small>± ${sd.toFixed(2)}</small>`;
  if (!Array.isArray(interval) || !interval.every(isNumber)) return text;
  return `${text}<br><small>${interval[0].toFixed(2)}–${interval[1].toFixed(2)}</small>`;
}

// CDSE reports job usage integrated over time: CPU in cpu-seconds and memory
// in mb-seconds. Hours read better; other units are shown as reported.
export function formatUsage(value, unit) {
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
export function formatDuration(seconds) {
  if (!isNumber(seconds)) return "—";
  const total = Math.round(seconds);
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")} min`;
}

export function formatCredits(value) {
  return isNumber(value) ? value.toFixed(1) : "—";
}

export function formatDate(value) {
  const match = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})/.exec(value ?? "");
  return match ? `${match[1]} ${match[2]} UTC` : cell(value);
}

export function runLink(run) {
  return typeof run.run_url === "string" && /^https:\/\//.test(run.run_url)
    ? `[workflow run](${run.run_url})`
    : "local run";
}

// Runs written before the trigger was recorded were all started by hand.
export function runTrigger(run) {
  return run.run?.trigger === "release" ? "release" : "manual";
}

// Default row order of the tables (readers can re-sort them): results by
// ROC AUC, best first; resource usage by openEO credits, cheapest first.
// Rows without the value (a failed source) go last.
export function orderedBy(rows, value, direction) {
  return [...(rows ?? [])].sort((a, b) => {
    const x = value(a);
    const y = value(b);
    if (!isNumber(x) || !isNumber(y)) return Number(!isNumber(x)) - Number(!isNumber(y));
    return direction === "ascending" ? x - y : y - x;
  });
}

export const openeoCredits = (result) => result.credits;

// Benchmark types (`type` in config.json; BENCHMARK_TYPES in
// scripts/benchmark_classifier.py) with their badge text, the metrics their
// result tables show and the one they are sorted by. Configs and runs from
// before the type was recorded are all binary classifications.
export const BENCHMARK_TYPES = {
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

export const METRIC_HEADERS = {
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

export function benchmarkType(bench) {
  return bench?.type === "regression" ? "regression" : "binary_classification";
}

// A metric's column header; RMSE carries the target's unit.
export function metricHeader(name, unit) {
  return name === "rmse" && unit ? `RMSE (${unit})` : METRIC_HEADERS[name];
}

// The baseline's name everywhere on the site, whatever name its runs recorded,
// and its page (benchmarks/baseline.md), served where a model's page would be.
export const BASELINE_NAME = "Baseline Sentinel 2";
export const BASELINE_PAGE = "models/s2_baseline/index.md";

export function displayName(result) {
  return result.kind === "baseline" || result.id === "s2_baseline"
    ? BASELINE_NAME
    : String(result.name ?? result.id);
}

// A source's name, linked to the page `sourceLink` gives for it, if any (an
// older version may predate the model's or the baseline's pages).
// Absolute links get the version prefix from the versioning plugin, like the
// guide's model links.
export function sourceName(result, sourceLink) {
  const name = cell(displayName(result));
  const link = sourceLink(result.id);
  return link ? `[${name}](${link})` : name;
}

// "(failed)" after a source's name, with its error (e.g. the CDSE job's
// MemoryError) as the tooltip. Escaped for an HTML attribute in a table cell.
export function failedLabel(result) {
  const error = String(result.error ?? "").trim();
  if (!error) return "<small>(failed)</small>";
  const title = escapeHtml(error).replace(/\|/g, "&#124;");
  return `<small title="${title}">(failed)</small>`;
}

// One task's metrics as a Markdown table. The template cannot nest loops, so
// the rows of every task are rendered here.
export function resultsTable(results, sourceLink, type = "binary_classification", unit = "") {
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
export const METRIC_COLUMNS = [
  ...new Set(Object.values(BENCHMARK_TYPES).flatMap((type) => type.metrics)),
];
