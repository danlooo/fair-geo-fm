<template>
  <figure class="coverage-map">
    <div class="coverage-map-frame">
      <div ref="container" class="coverage-map-canvas" role="img" :aria-label="ariaLabel" />
      <span v-if="status" class="coverage-map-status">{{ status }}</span>
    </div>
    <div class="coverage-map-toolbar">
      <label class="coverage-map-year">
        <span>Year</span>
        <input
          v-model.number="yearIndex"
          type="range"
          min="0"
          :max="Math.max(years.length - 1, 0)"
          step="1"
          :disabled="years.length < 2"
          aria-label="Year"
        />
        <output>{{ year ?? "–" }}</output>
      </label>
      <div class="coverage-map-legend">
        <span>0%</span>
        <span class="coverage-map-ramp" aria-hidden="true" />
        <span>100%</span>
        <span class="coverage-map-legend-title">of each {{ resolution }}° cell covered</span>
      </div>
    </div>
  </figure>
</template>

<script setup>
// Where and when a frozen embedding product has embeddings, as built by
// scripts/build-coverage.py and served by prepare-docs.mjs from the
// embedding-coverage branch under /coverage/: <model>.json names the years and
// <model>.png holds, per year, the covered share (0-100 %) of
// every cell of a global equirectangular grid, the years stacked from top to
// bottom. The selected year is warped to Web Mercator and drawn over
// OpenStreetMap; cells without coverage stay transparent. Leaflet needs a
// browser, so the map is created on mount.
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useData } from "vitepress";
import "leaflet/dist/leaflet.css";

const { theme } = useData();

const props = defineProps({
  model: { type: String, required: true },
});

// acton (Crameri, Scientific colour maps, https://doi.org/10.5281/zenodo.1243862),
// the palette of the benchmark maps (BenchmarkMap.vue) without its darkest
// 30 %, reversed so that a little coverage is light and full coverage dark.
// Stops are evenly spaced, sampled from cmcrameri 1.8; colors in between are
// interpolated.
const RAMP = [
  "#f0eafa", "#eee2f3", "#ebd8ec", "#e8cde4", "#e5c1db", "#e2b5d1", "#dfa8c7",
  "#db9bbc", "#d78eb1", "#d381a6", "#cd749b", "#c26b94", "#b46791", "#a56690",
  "#97658f", "#8a648e", "#7e638e", "#72628d", "#665e8a",
];
const RAMP_RGB = RAMP.map((hex) => [1, 3, 5].map((start) => parseInt(hex.slice(start, start + 2), 16)));
// Lookup table from percent (0-100) to RGB.
const LUT = Array.from({ length: 101 }, (_, value) => {
  const scaled = (value / 100) * (RAMP.length - 1);
  const index = Math.min(Math.floor(scaled), RAMP.length - 2);
  const fraction = scaled - index;
  const [a, b] = [RAMP_RGB[index], RAMP_RGB[index + 1]];
  return a.map((channel, i) => Math.round(channel + (b[i] - channel) * fraction));
});
const MAX_LAT = 85.0511287798;
// The view spans all longitudes at twice its height, the frame's aspect
// ratio: in Web Mercator that is π of y from just south of Cape Horn (56° S,
// leaving out Antarctica), up to about 73.9° N.
const SOUTH = -56;
const NORTH =
  (Math.atan(Math.sinh(Math.log(Math.tan(Math.PI / 4 + (SOUTH * Math.PI) / 360)) + Math.PI)) * 180) /
  Math.PI;
const VIEW = [
  [SOUTH, -180],
  [NORTH, 180],
];

const container = ref(null);
const status = ref("");
const meta = ref(null);
const yearIndex = ref(0);
const years = computed(() => meta.value?.years ?? []);
const year = computed(() => years.value[yearIndex.value] ?? null);
const resolution = computed(() => meta.value?.resolution ?? 0.5);
const ariaLabel = computed(() => `Coverage of the embeddings in ${year.value ?? ""}`);

let L = null;
let map = null;
let overlay = null;
let grid = null; // grayscale values of coverage.png, one byte per pixel
const images = new Map();

async function loadGrid(url) {
  const image = new Image();
  image.decoding = "async";
  image.src = url;
  await image.decode();
  const canvas = document.createElement("canvas");
  canvas.width = image.naturalWidth;
  canvas.height = image.naturalHeight;
  const context = canvas.getContext("2d", { willReadFrequently: true });
  context.drawImage(image, 0, 0);
  const rgba = context.getImageData(0, 0, canvas.width, canvas.height).data;
  const values = new Uint8Array(canvas.width * canvas.height);
  for (let i = 0; i < values.length; i++) values[i] = rgba[i * 4];
  return { values, width: canvas.width, rowsPerYear: canvas.width / 2 };
}

// The year's grid warped to a square Web Mercator canvas from -180 to 180°
// longitude and -MAX_LAT to MAX_LAT latitude; returns a data URL.
function render(index) {
  const { values, width, rowsPerYear } = grid;
  const size = width;
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  const context = canvas.getContext("2d");
  const pixels = context.createImageData(size, size);
  const step = 180 / rowsPerYear;
  for (let row = 0; row < size; row++) {
    const y = Math.PI * (1 - (2 * (row + 0.5)) / size);
    const lat = (Math.atan(Math.sinh(y)) * 180) / Math.PI;
    const sourceRow = Math.min(rowsPerYear - 1, Math.floor((90 - lat) / step)) + index * rowsPerYear;
    for (let col = 0; col < size; col++) {
      const value = values[sourceRow * width + col];
      if (!value) continue;
      const offset = (row * size + col) * 4;
      const [r, g, b] = LUT[Math.min(value, 100)];
      pixels.data[offset] = r;
      pixels.data[offset + 1] = g;
      pixels.data[offset + 2] = b;
      pixels.data[offset + 3] = 230;
    }
  }
  context.putImageData(pixels, 0, 0);
  return canvas.toDataURL();
}

function show() {
  if (!map || !grid || year.value === null) return;
  const index = yearIndex.value;
  if (!images.has(index)) images.set(index, render(index));
  const bounds = [
    [-MAX_LAT, -180],
    [MAX_LAT, 180],
  ];
  if (overlay) overlay.setUrl(images.get(index));
  else overlay = L.imageOverlay(images.get(index), bounds, { className: "coverage-map-overlay" }).addTo(map);
}

onMounted(async () => {
  L = (await import("leaflet")).default;
  map = L.map(container.value, {
    scrollWheelZoom: false,
    minZoom: 0,
    maxZoom: 6,
    zoomSnap: 0,
    worldCopyJump: false,
    // Pannable up to the northern end of the products' coverage (84° N).
    maxBounds: [
      [SOUTH, -180],
      [84, 180],
    ],
    maxBoundsViscosity: 1,
  });
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    noWrap: true,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
  }).addTo(map);
  // The view fills the frame exactly at every width; zooming out stops there.
  const fit = () => {
    map.setMinZoom(0);
    map.fitBounds(VIEW, { animate: false });
    map.setMinZoom(map.getZoom());
  };
  fit();
  map.on("resize", fit);
  status.value = "Loading…";
  try {
    // Shared by every version at the site root, not below this version.
    const url = new URL(`${theme.value.siteRoot}coverage/${props.model}.json`, window.location.href).href;
    const response = await fetch(url);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    grid = await loadGrid(new URL(data.file, url).href);
    meta.value = data;
    // Select the latest year only once the slider has its new max: set in
    // the same update, the browser clamps the value to the old max of 0.
    await nextTick();
    yearIndex.value = Math.max(0, (data.years?.length ?? 1) - 1);
    show();
    status.value = "";
  } catch (error) {
    status.value = "Could not load the coverage";
    console.warn(`CoverageMap: ${props.model}: ${error.message}`);
  }
});

watch(yearIndex, show);

onBeforeUnmount(() => {
  map?.remove();
  map = null;
});
</script>

<style scoped>
.coverage-map {
  margin: 16px 0;
}

.coverage-map-frame {
  position: relative;
  aspect-ratio: 2 / 1;
}

.coverage-map-canvas {
  position: absolute;
  inset: 0;
  border-radius: 8px 8px 0 0;
  overflow: hidden;
  background: var(--vp-c-bg-soft);
  /* Leaflet's panes use z-indexes up to 1000; keep them below the navbar. */
  isolation: isolate;
  z-index: 0;
}

.coverage-map-canvas :deep(.coverage-map-overlay) {
  image-rendering: pixelated;
}

.coverage-map-status {
  position: absolute;
  bottom: 10px;
  left: 10px;
  z-index: 1;
  border: 1px solid var(--vp-c-divider);
  border-radius: 4px;
  padding: 2px 6px;
  font-size: 14px;
  color: var(--vp-c-text-1);
  background: var(--vp-c-bg);
}

.coverage-map-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 24px;
  padding: 10px 12px;
  border: 1px solid var(--vp-c-divider);
  border-top: none;
  border-radius: 0 0 8px 8px;
  font-size: 13px;
  color: var(--vp-c-text-2);
}

.coverage-map-year {
  display: flex;
  align-items: center;
  gap: 10px;
  flex: 1 1 240px;
}

.coverage-map-year input {
  flex: 1;
  accent-color: var(--vp-c-brand-1);
}

.coverage-map-year output {
  min-width: 3em;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  color: var(--vp-c-text-1);
}

.coverage-map-legend {
  display: flex;
  align-items: center;
  gap: 6px;
}

.coverage-map-ramp {
  width: 120px;
  height: 10px;
  border-radius: 2px;
  background: linear-gradient(
    to right,
    #f0eafa, #eee2f3, #ebd8ec, #e8cde4, #e5c1db, #e2b5d1, #dfa8c7, #db9bbc, #d78eb1, #d381a6,
    #cd749b, #c26b94, #b46791, #a56690, #97658f, #8a648e, #7e638e, #72628d, #665e8a
  );
}

.coverage-map-legend-title {
  margin-left: 4px;
}

</style>
