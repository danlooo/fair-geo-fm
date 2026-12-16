<template>
  <figure class="benchmark-bars">
    <div class="benchmark-bars-controls">
      <label for="benchmark-bars-metric">Resource</label>
      <select id="benchmark-bars-metric" v-model="key">
        <option v-for="metric in metrics" :key="metric.key" :value="metric.key">
          {{ metric.label }}
        </option>
      </select>
    </div>
    <ol class="benchmark-bars-list" :aria-label="`${metric.label} per model`">
      <li v-for="bar in shown" :key="bar.id" :class="{ 'is-baseline': bar.baseline }">
        <a v-if="bar.link" :href="bar.link" class="benchmark-bars-name">{{ bar.name }}</a>
        <span v-else class="benchmark-bars-name">{{ bar.name }}</span>
        <span class="benchmark-bars-track">
          <span class="benchmark-bars-bar" :style="{ width: `${bar.share * 100}%` }">
            <span class="benchmark-bars-value">{{ bar.text }}</span>
          </span>
        </span>
      </li>
    </ol>
    <figcaption v-if="missing > 0">
      {{ missing }} model{{ missing === 1 ? "" : "s" }} without this value
      {{ missing === 1 ? "is" : "are" }} not shown.
    </figcaption>
  </figure>
</template>

<script setup>
// Horizontal bar chart of the resources each model's preview job took (the
// home page map's embeddings of the example area and year, rendered by
// scripts/render-previews.py), cheapest first, for the Optimization guide
// (guide/optimization.md.j2). The menu picks the resource; only resources
// with a value are offered.
// `data` is the JSON previewUsage in scripts/prepare-docs.mjs writes:
//   { bars: [{ id, name, baseline, link, values: { <metric>: n } }] }
// Links are relative to the page.
import { computed, ref } from "vue";

const props = defineProps({
  data: { type: String, required: true },
  metric: { type: String, default: "credits" },
});

const METRICS = [
  { key: "credits", label: "openEO credits", digits: 1 },
  { key: "cpu", label: "CPU (CPU-h)", digits: 2 },
  { key: "memory", label: "Memory (GB-h)", digits: 2 },
  { key: "peak_memory", label: "Busiest worker's peak memory (GB)", digits: 1 },
  { key: "duration", label: "Processing time (min)", digits: 0 },
];

const bars = computed(() => {
  try {
    return JSON.parse(props.data).bars ?? [];
  } catch {
    return [];
  }
});

const finite = (value) => typeof value === "number" && Number.isFinite(value);

const metrics = computed(() =>
  METRICS.filter((metric) => bars.value.some((bar) => finite(bar.values?.[metric.key]))),
);
const key = ref(
  metrics.value.some((metric) => metric.key === props.metric)
    ? props.metric
    : (metrics.value[0]?.key ?? "credits"),
);
const metric = computed(() => METRICS.find((entry) => entry.key === key.value) ?? METRICS[0]);

const withValue = computed(() => bars.value.filter((bar) => finite(bar.values?.[key.value])));
const missing = computed(() => bars.value.length - withValue.value.length);

const shown = computed(() => {
  const max = Math.max(0, ...withValue.value.map((bar) => bar.values[key.value]));
  return withValue.value
    .map((bar) => {
      const value = bar.values[key.value];
      return {
        ...bar,
        value,
        share: max > 0 ? value / max : 0,
        text: value.toFixed(metric.value.digits),
      };
    })
    .sort((a, b) => a.value - b.value || a.name.localeCompare(b.name));
});
</script>

<style scoped>
/* Bars in acton, the site's palette (BenchmarkMap.vue); the baseline gray. */
.benchmark-bars {
  --bb-bar: #665e8a;
  --bb-baseline: #a3a3a3;
  margin: 16px 0 24px;
  font-size: 14px;
}

html.dark .benchmark-bars {
  --bb-bar: #b46791;
  --bb-baseline: #6b6b6b;
}

.benchmark-bars-controls {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
}

.benchmark-bars-controls label {
  color: var(--vp-c-text-2);
}

/* Menus show a downward triangle at their right end (as BenchmarkScatter.vue). */
.benchmark-bars select {
  padding: 2px 22px 2px 6px;
  border: 1px solid var(--vp-c-divider);
  border-radius: 6px;
  background: var(--vp-c-bg)
    url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 10 6'%3E%3Cpath d='M0 0h10L5 6z' fill='%23888'/%3E%3C/svg%3E")
    no-repeat right 6px center / 10px 6px;
  appearance: none;
  color: var(--vp-c-text-1);
  font: inherit;
  font-weight: 500;
  cursor: pointer;
}

.benchmark-bars select:focus-visible {
  outline: 2px solid var(--vp-c-brand-1);
  outline-offset: 1px;
}

/* One row per model: its name, then the bar with the value at its end. */
.benchmark-bars-list {
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  align-items: center;
  gap: 6px 12px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.benchmark-bars-list li {
  display: contents;
}

.benchmark-bars-name {
  line-height: 20px;
}

/* The longest bar leaves room for its value. */
.benchmark-bars-track {
  display: block;
  min-width: 0;
  padding-right: 64px;
}

.benchmark-bars-bar {
  position: relative;
  display: block;
  min-width: 2px;
  height: 16px;
  border-radius: 0 3px 3px 0;
  background: var(--bb-bar);
}

.is-baseline .benchmark-bars-bar {
  background: var(--bb-baseline);
}

.benchmark-bars-value {
  position: absolute;
  top: 50%;
  left: 100%;
  margin-left: 6px;
  transform: translateY(-50%);
  color: var(--vp-c-text-2);
  font-size: 13px;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.benchmark-bars figcaption {
  margin-top: 8px;
  color: var(--vp-c-text-2);
  font-size: 13px;
}
</style>
