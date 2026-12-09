<template>
  <figure ref="root" class="benchmark-scatter">
    <div class="benchmark-scatter-body">
    <div class="benchmark-scatter-legend">
      <span id="benchmark-scatter-models" class="benchmark-scatter-legend-title">Models</span>
      <ul class="benchmark-scatter-models" aria-labelledby="benchmark-scatter-models">
        <li
          v-for="entry in data.series"
          :key="entry.id"
          @mouseenter="highlight = { series: entry.id }"
          @mouseleave="highlight = null"
          @focusin="highlight = { series: entry.id }"
          @focusout="highlight = null"
        >
          <svg class="benchmark-scatter-key" viewBox="-6 -6 12 12" aria-hidden="true">
            <circle r="4.5" :fill="colorOf(entry)" />
          </svg>
          <a v-if="entry.link" :href="entry.link">{{ entry.name }}</a>
          <span v-else>{{ entry.name }}</span>
        </li>
      </ul>
      <span id="benchmark-scatter-groups" class="benchmark-scatter-legend-title">Benchmarks</span>
      <ul class="benchmark-scatter-groups" aria-labelledby="benchmark-scatter-groups">
        <li
          v-for="(group, index) in data.groups"
          :key="group.id"
          @mouseenter="highlight = { group: group.id }"
          @mouseleave="highlight = null"
          @focusin="highlight = { group: group.id }"
          @focusout="highlight = null"
        >
          <svg class="benchmark-scatter-key" viewBox="-7 -7 14 14" aria-hidden="true">
            <path :d="shapePath(index, 5)" />
          </svg>
          <a v-if="group.link" :href="group.link">{{ group.name }}</a>
          <span v-else>{{ group.name }}</span>
        </li>
      </ul>
    </div>

    <div class="benchmark-scatter-plot">
      <label class="benchmark-scatter-axis benchmark-scatter-axis-y">
        <span class="visually-hidden">Y axis</span>
        <select v-model="yKey">
          <option v-for="metric in METRICS" :key="metric.key" :value="metric.key">
            {{ metric.label }}
          </option>
        </select>
      </label>

      <svg
        :width="width"
        :height="height"
        :viewBox="`0 0 ${width} ${height}`"
        role="img"
        :aria-label="`${yMetric.label} against ${xMetric.label} for every source and benchmark`"
        @mouseleave="active = null"
      >
        <g class="benchmark-scatter-grid">
          <line
            v-for="tick in yTicks"
            :key="`gy${tick}`"
            :x1="PAD.left"
            :x2="width - PAD.right"
            :y1="yScale(tick)"
            :y2="yScale(tick)"
          />
          <line
            v-for="tick in xTicks"
            :key="`gx${tick}`"
            :x1="xScale(tick)"
            :x2="xScale(tick)"
            :y1="PAD.top"
            :y2="height - PAD.bottom"
          />
        </g>
        <g class="benchmark-scatter-ticks">
          <text
            v-for="tick in yTicks"
            :key="`ty${tick}`"
            :x="PAD.left - 8"
            :y="yScale(tick)"
            text-anchor="end"
            dominant-baseline="middle"
          >
            {{ formatTick(tick, yDomain) }}
          </text>
          <text
            v-for="tick in xTicks"
            :key="`tx${tick}`"
            :x="xScale(tick)"
            :y="height - PAD.bottom + 18"
            text-anchor="middle"
          >
            {{ formatTick(tick, xDomain) }}
          </text>
        </g>
        <line
          class="benchmark-scatter-baseline"
          :x1="PAD.left"
          :x2="width - PAD.right"
          :y1="height - PAD.bottom"
          :y2="height - PAD.bottom"
        />
        <line
          class="benchmark-scatter-baseline"
          :x1="PAD.left"
          :x2="PAD.left"
          :y1="PAD.top"
          :y2="height - PAD.bottom"
        />

        <g
          v-for="point in ordered"
          :key="point.key"
          class="benchmark-scatter-point"
          :class="{
            'is-active': active?.key === point.key,
            'is-muted': active && active.key !== point.key,
            'is-dimmed': point.dimmed,
          }"
          :transform="`translate(${point.px} ${point.py})`"
          :tabindex="point.link ? 0 : -1"
          :role="point.link ? 'link' : undefined"
          :aria-label="describe(point)"
          @mouseenter="active = point"
          @focus="active = point"
          @blur="active = null"
          @click="open(point)"
          @keydown.enter="open(point)"
        >
          <line
            v-if="point.ySd"
            class="benchmark-scatter-whisker"
            :stroke="point.fill"
            x1="0"
            x2="0"
            :y1="point.ySd[0]"
            :y2="point.ySd[1]"
          />
          <line
            v-if="point.xSd"
            class="benchmark-scatter-whisker"
            :stroke="point.fill"
            :x1="point.xSd[0]"
            :x2="point.xSd[1]"
            y1="0"
            y2="0"
          />
          <circle class="benchmark-scatter-hit" r="12" />
          <path class="benchmark-scatter-mark" :d="shapePath(point.shape, 7)" :fill="point.fill" />
        </g>
      </svg>

      <label class="benchmark-scatter-axis benchmark-scatter-axis-x">
        <span class="visually-hidden">X axis</span>
        <select v-model="xKey">
          <option v-for="metric in METRICS" :key="metric.key" :value="metric.key">
            {{ metric.label }}
          </option>
        </select>
      </label>

      <div
        v-if="active"
        class="benchmark-scatter-tooltip"
        :style="tooltipStyle"
        role="status"
      >
        <strong>{{ active.name }}</strong>
        <span>{{ active.groupName }}</span>
        <span>{{ xMetric.label }}: {{ formatValue(xMetric, active.point, xKey) }}</span>
        <span>{{ yMetric.label }}: {{ formatValue(yMetric, active.point, yKey) }}</span>
      </div>
    </div>
    </div>

    <figcaption>
      Whiskers span ± one standard deviation over the label draws.
      Hover on a model or benchmark at the legend to highlight them.
      <template v-if="missing > 0">
        {{ missing }} point{{ missing === 1 ? "" : "s" }} without both values
        {{ missing === 1 ? "is" : "are" }} not shown.
      </template>
    </figcaption>

  </figure>
</template>

<script setup>
// Scatter plot of every source on every benchmark for the Benchmarks overview
// (benchmarks/index.md.j2). Both axes pick any performance or usage metric
// from the menu at their label. Color marks the source (fixed slot by model
// id, gray for the baseline), shape the benchmark (or benchmark task).
// `data` is the JSON benchmarkOverviewData in scripts/prepare-docs.mjs writes:
//   { series: [{ id, name, baseline, slot, link }],
//     groups: [{ id, name }],
//     points: [{ series, group, values: { <metric>: n }, sd: { <metric>: n }, link }] }
// Links are relative to the overview page.
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { useRouter } from "vitepress";

const props = defineProps({
  data: { type: String, required: true },
  x: { type: String, default: "credits" },
  y: { type: String, default: "roc_auc" },
});

const METRICS = [
  { key: "roc_auc", label: "ROC AUC", kind: "score" },
  { key: "accuracy", label: "Accuracy", kind: "score" },
  { key: "balanced_accuracy", label: "Balanced accuracy", kind: "score" },
  { key: "sensitivity", label: "Sensitivity", kind: "score" },
  { key: "specificity", label: "Specificity", kind: "score" },
  { key: "credits", label: "openEO credits", kind: "usage", digits: 1 },
  { key: "cpu", label: "CPU (CPU-h)", kind: "usage", digits: 2 },
  { key: "memory", label: "Memory (GB-h)", kind: "usage", digits: 2 },
];

// The reference categorical palette, in its fixed slot order; the dark steps
// live in the CSS below. Past eight models the hues repeat, which the legend,
// tooltip and table disambiguate.
const SLOTS = 8;
// Largest side of the square plot area, in px.
const MAX_SIDE = 480;
const PAD = { top: 12, right: 16, bottom: 36, left: 52 };

const data = computed(() => {
  try {
    const parsed = JSON.parse(props.data);
    return {
      series: parsed.series ?? [],
      groups: parsed.groups ?? [],
      points: parsed.points ?? [],
    };
  } catch {
    return { series: [], groups: [], points: [] };
  }
});

const known = (key, fallback) => (METRICS.some((metric) => metric.key === key) ? key : fallback);
const xKey = ref(known(props.x, "credits"));
const yKey = ref(known(props.y, "roc_auc"));
const xMetric = computed(() => METRICS.find((metric) => metric.key === xKey.value));
const yMetric = computed(() => METRICS.find((metric) => metric.key === yKey.value));

const active = ref(null);
// Hovering a legend entry keeps that model's or benchmark's points in color
// and grays out every other point: { series: id } or { group: id }.
const highlight = ref(null);

// The plot area is square: as wide as the page column allows, up to MAX_SIDE,
// next to the legend (LEGEND px wide, GAP px apart, as in the CSS) unless that
// leaves the plot less than MIN_BESIDE px, when the legend wraps below the
// plot. Text keeps its size.
const LEGEND = 220;
const GAP = 24;
const MIN_BESIDE = 280;
const root = ref(null);
const available = ref(688);
const side = computed(() => {
  const full = Math.max(320, available.value) - PAD.left - PAD.right;
  const beside = full - GAP - LEGEND;
  return Math.min(MAX_SIDE, beside >= MIN_BESIDE ? beside : full);
});
const width = computed(() => side.value + PAD.left + PAD.right);
const height = computed(() => side.value + PAD.top + PAD.bottom);
let observer = null;
onMounted(() => {
  const measure = () => {
    const columnWidth = root.value?.clientWidth;
    if (columnWidth) available.value = Math.round(columnWidth);
  };
  measure();
  observer = new ResizeObserver(measure);
  observer.observe(root.value);
});
onBeforeUnmount(() => observer?.disconnect());

function colorOf(entry) {
  if (!entry || entry.baseline || entry.slot == null) return "var(--bs-baseline)";
  return `var(--bs-series-${(entry.slot % SLOTS) + 1})`;
}

const seriesById = computed(() => new Map(data.value.series.map((entry) => [entry.id, entry])));
const groupIndex = computed(() => new Map(data.value.groups.map((group, index) => [group.id, index])));

const finite = (value) => typeof value === "number" && Number.isFinite(value);

// Points with both selected values.
const plotted = computed(() =>
  data.value.points.filter(
    (point) => finite(point.values?.[xKey.value]) && finite(point.values?.[yKey.value]),
  ),
);
const missing = computed(() => data.value.points.length - plotted.value.length);

function niceStep(span, count) {
  const raw = span / Math.max(1, count);
  const power = 10 ** Math.floor(Math.log10(raw));
  const fraction = raw / power;
  return (fraction <= 1 ? 1 : fraction <= 2 ? 2 : fraction <= 2.5 ? 2.5 : fraction <= 5 ? 5 : 10) * power;
}

// Usage starts at zero (a magnitude); scores zoom to the data within [0, 1],
// with room for the whiskers.
function domainFor(metric, points) {
  const values = points.flatMap((point) => {
    const value = point.values[metric.key];
    const sd = point.sd?.[metric.key];
    return finite(sd) ? [value - sd, value + sd] : [value];
  });
  if (values.length === 0) return metric.kind === "score" ? [0, 1] : [0, 1];
  let low = Math.min(...values);
  let high = Math.max(...values);
  if (metric.kind === "usage") low = 0;
  if (high === low) high = low + (low === 0 ? 1 : Math.abs(low) * 0.1);
  const step = niceStep(high - low, 5);
  low = Math.floor(low / step) * step;
  high = Math.ceil(high / step) * step;
  if (metric.kind === "score") {
    low = Math.max(0, low);
    high = Math.min(1, high);
  }
  return [low, high, step];
}

const xDomain = computed(() => domainFor(xMetric.value, plotted.value));
const yDomain = computed(() => domainFor(yMetric.value, plotted.value));

function ticks([low, high, step]) {
  if (!step) return [low, high];
  const result = [];
  for (let value = low; value <= high + step / 2; value += step) {
    result.push(Number(value.toFixed(10)));
  }
  return result;
}
const xTicks = computed(() => ticks(xDomain.value));
const yTicks = computed(() => ticks(yDomain.value));

function xScale(value) {
  const [low, high] = xDomain.value;
  return PAD.left + ((value - low) / (high - low)) * (width.value - PAD.left - PAD.right);
}
function yScale(value) {
  const [low, high] = yDomain.value;
  return height.value - PAD.bottom - ((value - low) / (high - low)) * side.value;
}

function formatTick(value, [, , step]) {
  const digits = step && step < 1 ? Math.min(3, Math.ceil(-Math.log10(step))) : 0;
  return value.toFixed(digits);
}

function formatValue(metric, point, key) {
  const value = point.values?.[key];
  if (!finite(value)) return "—";
  const text = value.toFixed(metric.digits ?? 2);
  const sd = point.sd?.[key];
  return finite(sd) ? `${text} ± ${sd.toFixed(metric.digits ?? 2)}` : text;
}

const shown = computed(() =>
  plotted.value.map((point) => {
    const entry = seriesById.value.get(point.series);
    const group = data.value.groups[groupIndex.value.get(point.group)];
    const px = xScale(point.values[xKey.value]);
    const py = yScale(point.values[yKey.value]);
    const whisker = (key, scale, center) => {
      const sd = point.sd?.[key];
      if (!finite(sd) || sd <= 0) return null;
      const value = point.values[key];
      return [scale(value - sd) - center, scale(value + sd) - center];
    };
    return {
      key: `${point.group}:${point.series}`,
      point,
      px,
      py,
      xSd: whisker(xKey.value, xScale, px),
      ySd: whisker(yKey.value, yScale, py),
      name: entry?.name ?? point.series,
      groupName: group?.name ?? point.group,
      color: colorOf(entry),
      shape: groupIndex.value.get(point.group) ?? 0,
      link: point.link,
      series: point.series,
      group: point.group,
    };
  }),
);

// Highlighted points drawn last, so the grayed-out ones never cover them.
const ordered = computed(() => {
  const focus = highlight.value;
  const points = shown.value.map((point) => {
    const dimmed =
      !!focus && (focus.series != null ? point.series !== focus.series : point.group !== focus.group);
    return { ...point, dimmed, fill: dimmed ? "var(--bs-dimmed)" : point.color };
  });
  return focus ? [...points.filter((p) => p.dimmed), ...points.filter((p) => !p.dimmed)] : points;
});

function describe(point) {
  return (
    `${point.name}, ${point.groupName}: ` +
    `${xMetric.value.label} ${formatValue(xMetric.value, point.point, xKey.value)}, ` +
    `${yMetric.value.label} ${formatValue(yMetric.value, point.point, yKey.value)}`
  );
}

// Keep the tooltip inside the plot: flip it to the left of points on the right.
const tooltipStyle = computed(() => {
  const point = active.value;
  if (!point) return {};
  const right = point.px > width.value * 0.6;
  return {
    top: `${point.py + 28}px`,
    left: right ? "auto" : `${point.px + 14}px`,
    right: right ? `${width.value - point.px + 14}px` : "auto",
  };
});

const router = useRouter();
function open(point) {
  if (!point.link || typeof window === "undefined") return;
  router.go(new URL(point.link, window.location.href).pathname);
}

// Marker shapes, one per benchmark, all of about the same area. Centered on
// the origin; `r` is the circle's radius.
function shapePath(index, r) {
  const polygon = (corners) =>
    `M${corners.map(([x, y]) => `${x.toFixed(2)},${y.toFixed(2)}`).join("L")}Z`;
  const regular = (sides, radius, rotation) =>
    polygon(
      Array.from({ length: sides }, (_, i) => {
        const angle = rotation + (i * 2 * Math.PI) / sides;
        return [radius * Math.cos(angle), radius * Math.sin(angle)];
      }),
    );
  switch (index % 6) {
    case 0:
      return `M${r},0A${r},${r} 0 1,1 ${-r},0A${r},${r} 0 1,1 ${r},0Z`;
    case 1: {
      const s = r * 0.89;
      return polygon([[-s, -s], [s, -s], [s, s], [-s, s]]);
    }
    case 2:
      return regular(3, r * 1.35, -Math.PI / 2);
    case 3:
      return regular(4, r * 1.25, 0);
    case 4:
      return regular(3, r * 1.35, Math.PI / 2);
    default: {
      const a = r * 1.15;
      const b = r * 0.4;
      return polygon([
        [-b, -a], [b, -a], [b, -b], [a, -b], [a, b], [b, b],
        [b, a], [-b, a], [-b, b], [-a, b], [-a, -b], [-b, -b],
      ]);
    }
  }
}
</script>

<style scoped>
.benchmark-scatter {
  --bs-series-1: #257de0;
  --bs-series-2: #f47230;
  --bs-series-3: #00b894;
  --bs-series-4: #f2a600;
  --bs-series-5: #ee7fac;
  --bs-series-6: #008a17;
  --bs-series-7: #6a4ce2;
  --bs-series-8: #ec4647;
  --bs-baseline: #000000;
  --bs-dimmed: #d4d4d4;
  margin: 16px 0 24px;
}

html.dark .benchmark-scatter {
  --bs-series-1: #338ced;
  --bs-series-2: #e76624;
  --bs-series-3: #00a888;
  --bs-series-4: #d28e05;
  --bs-series-5: #e24d8b;
  --bs-series-6: #0aac23;
  --bs-series-7: #9887ef;
  --bs-series-8: #eb6263;
  --bs-baseline: #ffffff;
  --bs-dimmed: #4a4a4a;
}

/* Plot, then the legend to its right; the legend wraps below the plot when the
   column is too narrow for both (see LEGEND and GAP in the script). */
.benchmark-scatter-body {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  gap: 16px 24px;
}

.benchmark-scatter-legend {
  order: 2;
  flex: 1 1 220px;
  min-width: 220px;
  font-size: 14px;
}

.benchmark-scatter-legend-title {
  display: block;
  margin-bottom: 4px;
  color: var(--vp-c-text-2);
  font-weight: 600;
}

.benchmark-scatter-legend ul {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin: 0 0 12px;
  padding: 0;
  list-style: none;
}

/* A name that wraps keeps its key on the first line. */
.benchmark-scatter-legend li {
  display: flex;
  align-items: flex-start;
  line-height: 20px;
  gap: 6px;
  margin: 0;
}

.benchmark-scatter-key {
  width: 16px;
  height: 16px;
  margin-top: 2px;
  flex: none;
}

.benchmark-scatter-groups path {
  fill: var(--vp-c-text-2);
}

/* As wide as the plot, so the x-axis menu centers under it. */
.benchmark-scatter-plot {
  position: relative;
  width: fit-content;
}

.benchmark-scatter-plot svg {
  display: block;
  overflow: visible;
}

.benchmark-scatter-axis select {
  padding: 2px 22px 2px 6px;
  border: 1px solid var(--vp-c-divider);
  border-radius: 6px;
  background: var(--vp-c-bg)
    url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 10 6'%3E%3Cpath d='M1 1l4 4 4-4' fill='none' stroke='%23888' stroke-width='1.5'/%3E%3C/svg%3E")
    no-repeat right 6px center / 10px 6px;
  appearance: none;
  color: var(--vp-c-text-1);
  font: inherit;
  font-weight: 500;
  cursor: pointer;
}

.benchmark-scatter-axis select:focus-visible {
  outline: 2px solid var(--vp-c-brand-1);
  outline-offset: 1px;
}

.benchmark-scatter-axis-y {
  display: block;
  margin-bottom: 6px;
}

.benchmark-scatter-axis-x {
  display: block;
  margin-top: 4px;
  text-align: center;
}

.benchmark-scatter-grid line {
  stroke: var(--vp-c-divider);
  stroke-width: 1;
}

.benchmark-scatter-baseline {
  stroke: var(--vp-c-text-3);
  stroke-width: 2;
}

.benchmark-scatter-ticks text {
  fill: var(--vp-c-text-2);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
}

.benchmark-scatter-point {
  cursor: default;
  outline: none;
  transition: opacity 0.15s;
}

.benchmark-scatter-point[role="link"] {
  cursor: pointer;
}

.benchmark-scatter-point.is-muted {
  opacity: 0.35;
}

.benchmark-scatter-hit {
  fill: transparent;
}

.benchmark-scatter-mark {
  stroke: var(--vp-c-bg);
  stroke-width: 2;
}

.benchmark-scatter-point.is-active .benchmark-scatter-mark,
.benchmark-scatter-point:focus-visible .benchmark-scatter-mark {
  stroke: var(--vp-c-text-1);
}

.benchmark-scatter-whisker {
  stroke-width: 2;
  stroke-linecap: round;
  opacity: 0.5;
}

.benchmark-scatter-tooltip {
  position: absolute;
  z-index: 2;
  display: flex;
  flex-direction: column;
  gap: 2px;
  max-width: 280px;
  padding: 8px 10px;
  border: 1px solid var(--vp-c-divider);
  border-radius: 8px;
  background: var(--vp-c-bg-elv);
  box-shadow: var(--vp-shadow-2);
  color: var(--vp-c-text-1);
  font-size: 13px;
  line-height: 1.4;
  font-variant-numeric: tabular-nums;
  pointer-events: none;
}

.benchmark-scatter-tooltip span {
  color: var(--vp-c-text-2);
}

.benchmark-scatter figcaption {
  margin-top: 8px;
  color: var(--vp-c-text-2);
  font-size: 13px;
}


.visually-hidden {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0 0 0 0);
  white-space: nowrap;
}
</style>
