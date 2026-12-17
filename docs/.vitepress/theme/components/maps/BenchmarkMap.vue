<template>
  <figure class="benchmark-map">
    <label v-if="tasks.length > 1" class="benchmark-map-task">
      <span>Task</span>
      <select v-model="taskIndex">
        <option v-for="(task, index) in tasks" :key="task.id ?? index" :value="index">
          {{ task.name }}
        </option>
      </select>
    </label>
    <div ref="container" class="benchmark-map-canvas" role="img" :aria-label="ariaLabel" />
    <Teleport v-if="legendTarget" :to="legendTarget">
      <div v-if="scale || legend.length > 0" class="benchmark-map-legend">
        <div v-if="scale" class="benchmark-map-title">{{ scale.title }}</div>
        <div v-if="scale" class="benchmark-map-scale">
          <canvas ref="rampCanvas" class="benchmark-map-ramp" aria-hidden="true" />
          <ul class="benchmark-map-ticks">
            <li v-for="tick in scale.ticks" :key="tick.position">
              {{ tick.label }}
            </li>
          </ul>
        </div>
        <div v-if="scale" class="benchmark-map-count">n = {{ scale.count }}</div>
        <ul v-if="legend.length > 0" class="benchmark-map-classes">
          <li v-for="entry in legend" :key="entry.key">
            <span class="benchmark-map-swatch" :class="`benchmark-map-swatch-${entry.key}`" aria-hidden="true" />
            {{ entry.label }}
            <span class="benchmark-map-count">n = {{ entry.count }}</span>
          </li>
        </ul>
      </div>
    </Teleport>
    <div class="benchmark-map-toolbar">
      <VPButton
        class="benchmark-map-download"
        tag="a"
        theme="alt"
        :text="labelsName"
        :href="labelsHref"
        :download="labelsName"
      />
    </div>
  </figure>
</template>

<script setup>
// Map of a benchmark's labeled samples (benchmarks/<id>/labels.geojson,
// published next to the page), colored by the class each sample has in the
// selected task: positive, negative, or not part of the task. In a regression
// they are colored continuously by their target value instead, on a linear
// scale from its 2.5 % to its 97.5 % quantile (acton), or, if the targets
// have both signs, symmetric around 0 (vik). Samples are drawn
// as outlines without fill, so the imagery underneath stays visible. The legend
// is a map control in the bottom-right corner. Leaflet needs a browser, so it is
// loaded on mount; the server-rendered page shows the task selector and an
// empty frame.
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useData } from "vitepress";
import { VPButton } from "vitepress/theme";
import "leaflet/dist/leaflet.css";

const props = defineProps({
  data: { type: String, required: true },
});

const { isDark } = useData();

const config = computed(() => {
  try {
    return JSON.parse(props.data);
  } catch {
    return { tasks: [] };
  }
});
const tasks = computed(() => config.value.tasks ?? []);
const regression = computed(() => config.value.type === "regression");
// A regression's target is colored with acton (Crameri, Scientific colour
// maps, https://doi.org/10.5281/zenodo.1243862): perceptually uniform,
// readable with color-vision deficiencies, and muted. It has no greens, so
// samples do not blend into vegetation; its darkest 30 % are left out, so low
// values do not vanish on dark imagery. Stops are evenly spaced, sampled from
// cmcrameri 1.8; colors in between are interpolated.
const ACTON = [
  "#665e8a", "#72628d", "#7e638e", "#8a648e", "#97658f", "#a56690", "#b46791",
  "#c26b94", "#cd749b", "#d381a6", "#d78eb1", "#db9bbc", "#dfa8c7", "#e2b5d1",
  "#e5c1db", "#e8cde4", "#ebd8ec", "#eee2f3", "#f0eafa",
];
// Targets with both signs (e.g. a carbon flux) are colored with the diverging
// vik instead (same source), centered on 0: blue below, brown above, near
// white at 0. Its darkest 10 % at both ends are left out, for the same reason.
const VIK = [
  "#243c5b", "#304f6e", "#3d6381", "#487493", "#5484a3", "#6996b1", "#85aac0",
  "#a2becf", "#bfd2de", "#dee8ee", "#f7f5f4", "#eee1db", "#e1cabf", "#d4b4a3",
  "#c89e89", "#bb876d", "#ad7459", "#9b654d", "#885542", "#724235", "#5d3028",
];
const toRgb = (hex) => [1, 3, 5].map((start) => parseInt(hex.slice(start, start + 2), 16));
const RAMPS = {
  acton: { colors: ACTON, rgb: ACTON.map(toRgb) },
  vik: { colors: VIK, rgb: VIK.map(toRgb) },
};

// The color at position t (0 to 1) of the ramp.
function rampColor(t) {
  const { rgb } = ramp.value;
  const scaled = Math.min(Math.max(t, 0), 1) * (rgb.length - 1);
  const index = Math.min(Math.floor(scaled), rgb.length - 2);
  const fraction = scaled - index;
  const [a, b] = [rgb[index], rgb[index + 1]];
  const channels = a.map((value, channel) => Math.round(value + (b[channel] - value) * fraction));
  return `rgb(${channels.join(", ")})`;
}
const taskIndex = ref(0);
const task = computed(() => tasks.value[taskIndex.value] ?? null);
const container = ref(null);
// The legend control's element, once the map exists.
const legendTarget = ref(null);
const features = ref([]);
const labelsHref = ref(config.value.labels ?? "labels.geojson");
const labelsName = computed(() => (config.value.labels ?? "labels.geojson").split("/").at(-1));
let map = null;
let locator = null;
let layer = null;
let L = null;

function targetOf(feature) {
  const value = Number(feature.properties?.[config.value.field]);
  return Number.isFinite(value) ? value : null;
}

// The ramp maps values linearly from the 2.5 % to the 97.5 % quantile of the
// targets, so a few extreme values do not squeeze the others into one color;
// values beyond either end take its color.
const STRETCH = [0.025, 0.975];

// The p quantile of sorted values, interpolated between the closest ranks.
function quantile(sorted, p) {
  const position = p * (sorted.length - 1);
  const below = Math.floor(position);
  const above = Math.min(below + 1, sorted.length - 1);
  return sorted[below] + (sorted[above] - sorted[below]) * (position - below);
}

const range = computed(() => {
  const values = features.value
    .map(targetOf)
    .filter((value) => value !== null)
    .sort((a, b) => a - b);
  if (values.length === 0) return null;
  const [low, high] = STRETCH.map((p) => quantile(values, p));
  // Both signs: symmetric around 0, so 0 is the middle of the diverging ramp.
  const diverging = low < 0 && high > 0;
  const bound = Math.max(-low, high);
  const [min, max] = diverging ? [-bound, bound] : [low, high];
  return { min, max, diverging, count: values.length };
});
const ramp = computed(() => (range.value?.diverging ? RAMPS.vik : RAMPS.acton));

// A value's position on the ramp, 0 (2.5 % quantile or below) to 1 (97.5 % or above).
function positionOf(value) {
  const { min, max } = range.value;
  return max > min ? Math.min(Math.max((value - min) / (max - min), 0), 1) : 0.5;
}

function classOf(feature) {
  const current = task.value;
  if (!current) return "other";
  if (regression.value) {
    return targetOf(feature) === null ? "other" : "value";
  }
  const value = feature.properties?.[config.value.field];
  if (current.positive_values.includes(value)) return "positive";
  // Without negative values, every sample that is not positive is negative.
  if (current.negative_values.length === 0 || current.negative_values.includes(value)) {
    return "negative";
  }
  return "other";
}

const counts = computed(() => {
  const result = { positive: 0, negative: 0, other: 0 };
  for (const feature of features.value) {
    const kind = classOf(feature);
    result[kind] = (result[kind] ?? 0) + 1;
  }
  return result;
});

// A target value as the tooltip shows it, with the task's unit.
function formatTarget(value) {
  const unit = task.value?.unit ? ` ${task.value.unit}` : "";
  return `${Number(value.toFixed(1))}${unit}`;
}

// Positions labeled on the vertical ramp, evenly spaced in value; the highest
// is at the top. The ends cover everything beyond them: ≥ top, ≤ bottom.
const TICKS = [1, 0.75, 0.5, 0.25, 0];

const scale = computed(() => {
  const extent = range.value;
  if (!task.value || !regression.value || !extent) return null;
  const unit = task.value.unit ? ` (${task.value.unit})` : "";
  const prefix = (position) => (position === 1 ? "≥ " : position === 0 ? "≤ " : "");
  return {
    title: `${task.value.name}${unit}`,
    count: extent.count,
    ticks: TICKS.map((position) => ({
      position,
      // Three significant digits: 143 rather than 142.9, 10.8, 1230.
      label: prefix(position) + Number((extent.min + position * (extent.max - extent.min)).toPrecision(3)),
    })),
  };
});

// The ramp's size in CSS pixels, as the stylesheet lays it out.
const RAMP_WIDTH = 12;
const RAMP_HEIGHT = 120;
const rampCanvas = ref(null);

// The ramp, its frame and its ticks are painted on a canvas in device
// pixels. The ticks cross the ramp rather than stand next to their labels,
// so a dash cannot be read as a minus sign. Drawn as boxes, 1 px lines fall
// on fractional device pixels at 110 to 175 % zoom, and the browser rounds
// each to one, two or three device pixels, so the ticks look unequally thick.
// Here every line is one device pixel thick (from 150 %, the nearest whole
// number of them), and the canvas is moved by less than a device pixel to
// start on a whole one: otherwise the browser may stretch or squeeze it by a
// device pixel, again thickening some ticks.
function drawRamp() {
  const canvas = rampCanvas.value;
  if (!canvas) return;
  const ratio = window.devicePixelRatio || 1;
  canvas.style.transform = "";
  const { left, top } = canvas.getBoundingClientRect();
  const shift = (value) => `${Math.round(value * ratio) / ratio - value}px`;
  canvas.style.transform = `translate(${shift(left)}, ${shift(top)})`;
  const width = Math.round(RAMP_WIDTH * ratio);
  const height = Math.round(RAMP_HEIGHT * ratio);
  const line = Math.max(1, Math.round(ratio));
  canvas.width = width;
  canvas.height = height;
  canvas.style.width = `${width / ratio}px`;
  canvas.style.height = `${height / ratio}px`;
  const context = canvas.getContext("2d");
  context.fillStyle = "#333333";
  context.fillRect(0, 0, width, height);
  const gradient = context.createLinearGradient(0, height - line, 0, line);
  const { colors } = ramp.value;
  colors.forEach((color, index) => gradient.addColorStop(index / (colors.length - 1), color));
  context.fillStyle = gradient;
  context.fillRect(line, line, width - 2 * line, height - 2 * line);
  context.fillStyle = "#333333";
  const gaps = TICKS.length - 1;
  for (let index = 1; index < gaps; index += 1) {
    context.fillRect(0, Math.round((index * (height - line)) / gaps), width, line);
  }
}

const legend = computed(() => {
  const current = task.value;
  if (!current) return [];
  const entries = regression.value
    ? []
    : [
        { key: "positive", label: current.positive_class, count: counts.value.positive },
        { key: "negative", label: current.negative_class, count: counts.value.negative },
      ];
  if (counts.value.other > 0) {
    entries.push({ key: "other", label: "not in this task", count: counts.value.other });
  }
  return entries;
});

const ariaLabel = computed(() => {
  const current = task.value;
  if (!current) return "Map of the labeled samples";
  if (regression.value) {
    return (
      `Map of the ${features.value.length} labeled ${config.value.samples ?? "samples"}, ` +
      `colored by ${scale.value?.title}, from ${scale.value?.ticks.at(-1).label.slice(2)} or less ` +
      `to ${scale.value?.ticks[0].label.slice(2)} or more`
    );
  }
  return (
    `Map of the ${features.value.length} labeled ${config.value.samples ?? "samples"}: ` +
    `${counts.value.positive} ${current.positive_class}, ` +
    `${counts.value.negative} ${current.negative_class}`
  );
});

// Leaflet styles take colors, not CSS variables: read them off the figure so
// the light and dark values both come from the stylesheet below.
function colors() {
  const style = getComputedStyle(container.value);
  const read = (name) => style.getPropertyValue(name).trim();
  return {
    positive: read("--bm-positive"),
    negative: read("--bm-negative"),
    other: read("--bm-other"),
  };
}

// An invisible fill (not fill: false) keeps the interior hoverable. Points
// (e.g. flux towers) are filled dots with a white outline instead.
function styleFor(feature) {
  const kind = classOf(feature);
  const color = kind === "value" ? rampColor(positionOf(targetOf(feature))) : colors()[kind];
  if (feature.geometry?.type === "Point") {
    return { color: "#ffffff", weight: 1.5, opacity: 1, fill: true, fillColor: color, fillOpacity: 1 };
  }
  return {
    color,
    weight: 2,
    opacity: kind === "other" ? 0.6 : 1,
    fill: true,
    fillOpacity: 0,
  };
}

function tooltipFor(feature) {
  const value = feature.properties?.[config.value.field];
  const current = task.value;
  const kind = classOf(feature);
  const target = regression.value ? targetOf(feature) : null;
  const name = regression.value
    ? target === null
      ? "no value"
      : `${current.name}: ${formatTarget(target)}`
    : kind === "positive"
      ? current.positive_class
      : kind === "negative"
        ? current.negative_class
        : "not in this task";
  const id = feature.properties?.parcel_id ?? feature.properties?.name ?? "";
  const escape = (text) =>
    String(text).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
  return `<strong>${escape(name)}</strong><br>${escape(config.value.field)}: ${escape(value)}<br>${escape(id)}`;
}

function restyle() {
  if (!layer) return;
  layer.eachLayer((item) => {
    item.setStyle(styleFor(item.feature));
    item.setTooltipContent(tooltipFor(item.feature));
  });
}

// The yearly Sentinel-2 cloudless mosaic closest to the benchmark's year: EOX
// publishes one per year since 2017.
const SENTINEL2_YEARS = [2017, 2025];

function sentinel2Year(year) {
  const [first, last] = SENTINEL2_YEARS;
  return Number.isInteger(year) ? Math.min(Math.max(year, first), last) : last;
}

// Resolve the labels next to the page rather than against the document base:
// the site is served under a base path and several version folders.
function pageRelative(src) {
  const page = new URL(window.location.href);
  if (!page.pathname.endsWith("/")) {
    page.pathname = page.pathname.replace(/[^/]*$/, "");
  }
  return new URL(src, page).href;
}

onMounted(async () => {
  labelsHref.value = pageRelative(config.value.labels ?? "labels.geojson");
  L = (await import("leaflet")).default;
  // Fractional zoom so fitBounds fills the canvas instead of rounding down to
  // the next whole zoom level, which can leave up to half the height unused.
  map = L.map(container.value, { preferCanvas: true, scrollWheelZoom: false, zoomSnap: 0.1 });
  const year = sentinel2Year(config.value.year);
  const imagery = L.tileLayer(
    `https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless-${year}_3857/default/GoogleMapsCompatible/{z}/{y}/{x}.jpg`,
    {
      maxZoom: 19,
      maxNativeZoom: 17,
      attribution:
        `&copy; ` +
        `<a href="https://eox.at">EOX IT Services GmbH</a> for ` +
        `<a href="https://s2maps.eu">Sentinel-2 cloudless ${year}</a>`

    },
  );
  const streets = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
  });
  imagery.addTo(map);
  L.control.layers({ "Sentinel-2": imagery, OpenStreetMap: streets }, null, { position: "topright" }).addTo(map);
  addLegend();

  const extent = config.value.extent;
  if (extent) {
    map.fitBounds([
      [extent.south, extent.west],
      [extent.north, extent.east],
    ]);
  }

  try {
    const response = await fetch(labelsHref.value);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const geojson = await response.json();
    features.value = geojson.features ?? [];
    layer = L.geoJSON(geojson, {
      style: styleFor,
      pointToLayer: (feature, latlng) => L.circleMarker(latlng, { radius: 7 }),
      onEachFeature: (feature, item) => item.bindTooltip(tooltipFor(feature), { sticky: true }),
    }).addTo(map);
    // Without an extent, fit the samples with the same margin on every side,
    // 5 % of the map's larger side, plus the attribution bar at the bottom, so
    // none sits on the edge.
    if (!extent) {
      const size = map.getSize();
      const margin = 0.05 * Math.max(size.x, size.y);
      const attribution = map.attributionControl.getContainer().offsetHeight;
      map.fitBounds(layer.getBounds(), {
        paddingTopLeft: [margin, margin],
        paddingBottomRight: [margin, margin + attribution],
      });
    }
  } catch (error) {
    console.warn(`BenchmarkMap: could not load ${labelsHref.value}: ${error.message}`);
  }
  addLocator(layer?.getBounds() ?? (extent && L.latLngBounds([extent.south, extent.west], [extent.north, extent.east])));
});

// An empty control the template teleports the legend into.
function addLegend() {
  const Legend = L.Control.extend({
    onAdd() {
      const div = L.DomUtil.create("div", "benchmark-map-legend-control");
      L.DomEvent.disableClickPropagation(div);
      L.DomEvent.disableScrollPropagation(div);
      return div;
    },
  });
  legendTarget.value = new Legend({ position: "bottomright" }).addTo(map).getContainer();
}

// Inset map of the surrounding continent in the bottom-left corner marking
// where the samples are. It shares the bottom-right corner with the
// attribution, which the stylesheet stretches to the full width: Leaflet stacks
// a later control above the earlier ones of its corner, so the inset always
// sits on top of the attribution, however many lines that wraps to.
// The mark is the bounding box of all samples (the extent if the labels do not
// load). One smaller than LOCATOR_MIN_SPAN_M would be a speck at this scale,
// so it is a dot in its middle instead.
const LOCATOR_MIN_SPAN_M = 500_000;

function addLocator(bounds) {
  if (!bounds?.isValid()) return;
  const Locator = L.Control.extend({
    onAdd() {
      const div = L.DomUtil.create("div", "benchmark-map-locator");
      div.title = "Location of the benchmark area";
      L.DomEvent.disableClickPropagation(div);
      return div;
    },
  });
  const control = new Locator({ position: "bottomright" }).addTo(map);
  const div = control.getContainer();
  locator = L.map(div, {
    attributionControl: false,
    zoomControl: false,
    dragging: false,
    scrollWheelZoom: false,
    doubleClickZoom: false,
    boxZoom: false,
    keyboard: false,
    touchZoom: false,
    zoomSnap: 0,
    // Keeps the view from running past the poles; longitude wraps freely.
    maxBounds: [[-85, -540], [85, 540]],
    maxBoundsViscosity: 1,
  });
  // About a region of a continent: the world at about 4 times the inset's
  // width, centered on the samples, or farther out if their box would not fit.
  // Leaflet scales the nearest tiles rather than hide the layer between whole
  // zoom levels.
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    minZoom: -2,
    minNativeZoom: 0,
    maxNativeZoom: 2,
    maxZoom: 2,
  }).addTo(locator);
  const center = bounds.getCenter();
  const regionZoom = Math.log2((div.clientWidth / 256) * 2 * 1.2 * 1.3 * 1.3);
  locator.setView(center, Math.min(regionZoom, locator.getBoundsZoom(bounds.pad(0.15))));
  const span = Math.max(
    L.latLng(center.lat, bounds.getWest()).distanceTo(L.latLng(center.lat, bounds.getEast())),
    L.latLng(bounds.getSouth(), center.lng).distanceTo(L.latLng(bounds.getNorth(), center.lng)),
  );
  const style = { weight: 2, fillColor: "#d6336c", interactive: false };
  const mark = span < LOCATOR_MIN_SPAN_M
    ? L.circleMarker(center, { ...style, radius: 4, color: "#ffffff", fillOpacity: 1 })
    : L.rectangle(bounds, { ...style, color: "#d6336c", fillOpacity: 0.2 });
  mark.addTo(locator);
  map.attributionControl.addAttribution(
    '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
  );
}

watch([taskIndex, isDark], restyle, { flush: "post" });
watch([rampCanvas, ramp], drawRamp, { flush: "post" });

// Zooming (which changes devicePixelRatio and fires resize), scrolling and
// layout changes move the ramp off the device pixel grid.
let rampFrame = 0;
function scheduleRamp() {
  if (rampFrame) return;
  rampFrame = requestAnimationFrame(() => {
    rampFrame = 0;
    drawRamp();
  });
}
let resizeObserver = null;
onMounted(() => {
  window.addEventListener("resize", scheduleRamp, { passive: true });
  window.addEventListener("scroll", scheduleRamp, { passive: true, capture: true });
  resizeObserver = new ResizeObserver(scheduleRamp);
  resizeObserver.observe(container.value);
});

onBeforeUnmount(() => {
  window.removeEventListener("resize", scheduleRamp);
  window.removeEventListener("scroll", scheduleRamp, { capture: true });
  resizeObserver?.disconnect();
  if (rampFrame) cancelAnimationFrame(rampFrame);
  legendTarget.value = null;
  locator?.remove();
  locator = null;
  map?.remove();
  map = null;
});
</script>

<style scoped>
/* The classes take the hues and lightness of the regression's ramp (ACTON):
   negative its purple low end, positive its pink middle, as 0 and 1 of a
   target would, with about twice their chroma so they stand out on imagery,
   which looks the same in either theme. */
.benchmark-map {
  --bm-positive: #ec6fac;
  --bm-negative: #6158b1;
  --bm-other: #8a8a8a;
  margin: 16px 0;
}

.dark .benchmark-map {
  --bm-other: #9c9c9c;
}

.benchmark-map-task {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
  font-size: 14px;
  color: var(--vp-c-text-2);
}

.benchmark-map-task select {
  border: 1px solid var(--vp-c-divider);
  border-radius: 4px;
  padding: 2px 6px;
  color: var(--vp-c-text-1);
  background: var(--vp-c-bg);
}

/* A box like Leaflet's own controls, which stay light in the dark theme. */
.benchmark-map-legend {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 6px 10px;
  border-radius: 5px;
  box-shadow: 0 1px 5px rgb(0 0 0 / 40%);
  /* As translucent as Leaflet's attribution. */
  background: rgb(255 255 255 / 80%);
  font-family: var(--vp-font-family-base);
  font-size: 12px;
  line-height: 16px;
  color: #333333;
}

/* Title and count stay close to the ramp, apart from the classes below. */
.benchmark-map-title {
  margin-bottom: -4px;
  font-weight: 600;
}

.benchmark-map-scale + .benchmark-map-count {
  margin: -4px 0 0;
  padding-left: 0;
}

.benchmark-map-scale {
  display: flex;
  gap: 4px;
}

/* Inset by half a label's height, so each label centers on its tick. The
   size matches RAMP_WIDTH and RAMP_HEIGHT; drawRamp paints it. */
.benchmark-map-ramp {
  width: 12px;
  height: 120px;
  margin: 8px 0;
}

.benchmark-map-ticks {
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  margin: 0;
  padding: 0;
  list-style: none;
  font-variant-numeric: tabular-nums;
}

.benchmark-map-ticks li {
  margin: 0;
  white-space: nowrap;
}

.benchmark-map-classes {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.benchmark-map-classes li {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 0;
}

/* Outlined like the samples on the map. */
.benchmark-map-swatch {
  box-sizing: border-box;
  width: 12px;
  height: 12px;
  border: 2px solid;
  border-radius: 3px;
}

.benchmark-map-swatch-positive {
  border-color: var(--bm-positive);
}

.benchmark-map-swatch-negative {
  border-color: var(--bm-negative);
}

.benchmark-map-swatch-other {
  border-color: var(--bm-other);
  opacity: 0.6;
}

.benchmark-map-count {
  margin-left: auto;
  padding-left: 8px;
  color: #666666;
  font-variant-numeric: tabular-nums;
}

/* At least as tall as the zoom buttons, the locator, the legend and a
   two-line attribution stacked, so they do not overlap on a narrow map. */
.benchmark-map-canvas {
  aspect-ratio: 16 / 9;
  min-height: 360px;
  /* A definite width: with an automatic one, the aspect ratio turns the
     minimum height into a width of 640 px, wider than a phone's column. */
  box-sizing: border-box;
  width: 100%;
  /* For the narrow-map rule of the locator. */
  container-type: inline-size;
  border: 1px solid var(--vp-c-divider);
  border-radius: 8px;
  overflow: hidden;
  /* Leaflet's panes use z-indexes up to 1000; keep them below the navbar. */
  isolation: isolate;
  z-index: 0;
}

/* Leaflet's controls are created inside the map, outside this component's
   scope. The bottom-right corner spans the map's width: the attribution fills
   it as a ribbon, and above it the locator sits at the left end and the
   legend at the right, both aligned to the ribbon. */
.benchmark-map-canvas :deep(.leaflet-bottom.leaflet-right) {
  left: 0;
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
}

.benchmark-map-canvas :deep(.leaflet-bottom.leaflet-right > .leaflet-control) {
  float: none;
  clear: none;
}

.benchmark-map-canvas :deep(.leaflet-control-attribution) {
  order: 2;
  box-sizing: border-box;
  width: 100%;
  text-align: center;
}

/* The layer selection and the zoom buttons are as translucent as the
   attribution (Leaflet's rgba(255, 255, 255, 0.8)); background-color keeps
   the layers toggle's icon. */
.benchmark-map-canvas :deep(.leaflet-control-layers),
.benchmark-map-canvas :deep(.leaflet-bar a) {
  background-color: rgb(255 255 255 / 80%);
}

.benchmark-map-canvas :deep(.leaflet-bar a:hover),
.benchmark-map-canvas :deep(.leaflet-bar a:focus),
.benchmark-map-canvas :deep(.leaflet-bar a.leaflet-disabled) {
  background-color: rgb(244 244 244 / 80%);
}

.benchmark-map-canvas :deep(.leaflet-right .benchmark-map-legend-control) {
  order: 1;
}

.benchmark-map-canvas :deep(.leaflet-right .benchmark-map-locator) {
  order: 0;
  margin: 0 auto 10px 10px;
  width: 160px;
  height: 100px;
  border: 2px solid #ffffff;
  border-radius: 4px;
  box-shadow: 0 1px 4px rgb(0 0 0 / 40%);
  background: #aad3df;
}

/* On a narrow map (phones, or a narrow window) the locator shrinks, so it
   and the legend still fit side by side. */
@container (max-width: 560px) {
  .benchmark-map-canvas :deep(.leaflet-right .benchmark-map-locator) {
    width: 96px;
    height: 64px;
  }
}

/* A download button like ProcessGraph's, right-aligned under the map. */
.benchmark-map-toolbar {
  display: flex;
  justify-content: flex-end;
  margin-top: 8px;
}

/* A link inside the page content, which VitePress would underline. */
.benchmark-map-download {
  text-decoration: none;
}
</style>
