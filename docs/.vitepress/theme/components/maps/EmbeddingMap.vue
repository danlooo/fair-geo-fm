<template>
  <figure class="embedding-map">
    <div class="embedding-map-frame">
      <div ref="container" class="embedding-map-canvas" role="img" :aria-label="ariaLabel" />
      <select v-if="models.length > 1" v-model="modelId" class="embedding-map-select" aria-label="Model">
        <option v-for="model in models" :key="model.id" :value="model.id">{{ model.name }}</option>
      </select>
      <span v-if="status" class="embedding-map-status">{{ status }}</span>
    </div>
    <figcaption v-if="model?.kind === 'baseline'">
      Sentinel-2 true color (red, green, blue) for comparison.
    </figcaption>
    <figcaption v-else>
      Principal components 1, 2 and 3 as red, green and blue<template v-if="explained">,
        explaining {{ explained.total }} of the variance ({{ explained.parts }})</template>.
    </figcaption>
  </figure>
</template>

<script setup>
// The first three principal components of a model's embeddings as red, green
// and blue over the documented example area, without a base map. The GeoTIFFs
// are rendered by scripts/render-previews.py and served under /previews/ by
// prepare-docs.mjs, with the share of the variance each component explains.
// Each band is stretched between its 2nd and 98th percentile (the Sentinel-2
// baseline's true colors share one stretch over all three bands), and the raster is
// warped from its CRS to Web Mercator, the projection of the map.
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useData } from "vitepress";
import "leaflet/dist/leaflet.css";

const { theme } = useData();

const props = defineProps({
  data: { type: String, required: true },
  // Model shown first; the first model when it has no preview.
  defaultModel: { type: String, default: "" },
});

const models = computed(() => {
  try {
    return JSON.parse(props.data).models ?? [];
  } catch {
    return [];
  }
});
const modelId = ref(
  models.value.find((entry) => entry.id === props.defaultModel)?.id ?? models.value[0]?.id ?? null,
);
const model = computed(() => models.value.find((entry) => entry.id === modelId.value) ?? null);
const status = ref("");
const container = ref(null);
const ariaLabel = computed(
  () => `First three principal components of ${model.value?.name ?? ""} embeddings as red, green and blue`,
);
const percent = (ratio) => `${Math.round(ratio * 100)}%`;
const explained = computed(() => {
  const ratios = model.value?.explained_variance;
  if (!Array.isArray(ratios) || ratios.length !== 3) return null;
  return {
    total: percent(ratios.reduce((sum, ratio) => sum + ratio, 0)),
    parts: ratios.map(percent).join(", "),
  };
});

let L = null;
let map = null;
let overlay = null;
let covered = null;
const images = new Map();

// EPSG codes proj4 does not know by default: the WGS84 UTM zones.
function projection(proj4, epsg) {
  if (epsg === 4326 || epsg === 3857) return `EPSG:${epsg}`;
  const zone = epsg % 100;
  if ((epsg - zone === 32600 || epsg - zone === 32700) && zone >= 1 && zone <= 60) {
    const south = epsg >= 32700 ? " +south" : "";
    return `+proj=utm +zone=${zone}${south} +datum=WGS84 +units=m +no_defs`;
  }
  throw new Error(`unsupported CRS EPSG:${epsg}`);
}

function stretch(values, nodata) {
  const sample = [];
  const step = Math.max(1, Math.floor(values.length / 100000));
  for (let i = 0; i < values.length; i += step) {
    const value = values[i];
    if (Number.isFinite(value) && value !== nodata) sample.push(value);
  }
  sample.sort((a, b) => a - b);
  const low = sample[Math.floor(sample.length * 0.02)] ?? 0;
  const high = sample[Math.floor(sample.length * 0.98)] ?? 1;
  return [low, high > low ? high - low : 1];
}

// Decode the GeoTIFF and draw it on a canvas whose pixels are a regular Web
// Mercator grid; returns a data URL and its geographic bounds.
async function render(url, joint) {
  const [{ fromArrayBuffer }, { default: proj4 }] = await Promise.all([
    import("geotiff"),
    import("proj4"),
  ]);
  const response = await fetch(url);
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const tiff = await fromArrayBuffer(await response.arrayBuffer());
  const image = await tiff.getImage();
  // CDSE writes BitsPerSample and SampleFormat once instead of per band,
  // which geotiff.js rejects: repeat the value for every band.
  const directory = image.fileDirectory;
  for (const tag of ["BitsPerSample", "SampleFormat"]) {
    const value = directory[tag];
    if (value && value.length < directory.SamplesPerPixel) {
      directory[tag] = Array.from({ length: directory.SamplesPerPixel }, (_, i) => value[i] ?? value[0]);
    }
  }
  const keys = image.getGeoKeys();
  const epsg = keys.ProjectedCSTypeGeoKey ?? keys.GeographicTypeGeoKey;
  const transform = proj4(projection(proj4, epsg), "EPSG:3857");
  const bands = await image.readRasters({ samples: [0, 1, 2] });
  const nodata = image.getGDALNoData();
  let scales = bands.map((band) => stretch(band, nodata));
  if (joint) {
    const low = Math.min(...scales.map(([value]) => value));
    const high = Math.max(...scales.map(([value, range]) => value + range));
    scales = scales.map(() => [low, high - low]);
  }
  const width = image.getWidth();
  const height = image.getHeight();
  const [x0, y0] = image.getOrigin();
  const [dx, dy] = image.getResolution();

  // Mercator envelope of the raster, from points along its edges, and the
  // largest axis-aligned box inside it: the raster is slightly rotated in Web
  // Mercator, so its corners leave gaps the map view must not show.
  let [xmin, ymin, xmax, ymax] = [Infinity, Infinity, -Infinity, -Infinity];
  let [innerW, innerS, innerE, innerN] = [-Infinity, -Infinity, Infinity, Infinity];
  const edge = (col, row) => transform.forward([x0 + col * dx, y0 + row * dy]);
  for (let i = 0; i <= 20; i++) {
    const top = edge((width * i) / 20, 0);
    const bottom = edge((width * i) / 20, height);
    const left = edge(0, (height * i) / 20);
    const right = edge(width, (height * i) / 20);
    for (const [x, y] of [top, bottom, left, right]) {
      xmin = Math.min(xmin, x);
      xmax = Math.max(xmax, x);
      ymin = Math.min(ymin, y);
      ymax = Math.max(ymax, y);
    }
    innerN = Math.min(innerN, top[1]);
    innerS = Math.max(innerS, bottom[1]);
    innerW = Math.max(innerW, left[0]);
    innerE = Math.min(innerE, right[0]);
  }
  const size = Math.min(1024, Math.max(width, height));
  const scale = Math.max(xmax - xmin, ymax - ymin) / size;
  const outWidth = Math.ceil((xmax - xmin) / scale);
  const outHeight = Math.ceil((ymax - ymin) / scale);

  const canvas = document.createElement("canvas");
  canvas.width = outWidth;
  canvas.height = outHeight;
  const context = canvas.getContext("2d");
  const pixels = context.createImageData(outWidth, outHeight);
  for (let row = 0; row < outHeight; row++) {
    for (let col = 0; col < outWidth; col++) {
      const [x, y] = transform.inverse([xmin + (col + 0.5) * scale, ymax - (row + 0.5) * scale]);
      const sourceCol = Math.floor((x - x0) / dx);
      const sourceRow = Math.floor((y - y0) / dy);
      if (sourceCol < 0 || sourceRow < 0 || sourceCol >= width || sourceRow >= height) continue;
      const index = sourceRow * width + sourceCol;
      const offset = (row * outWidth + col) * 4;
      let valid = true;
      for (let band = 0; band < 3; band++) {
        const value = bands[band][index];
        if (!Number.isFinite(value) || value === nodata) {
          valid = false;
          break;
        }
        const [low, range] = scales[band];
        pixels.data[offset + band] = Math.min(255, Math.max(0, ((value - low) / range) * 255));
      }
      pixels.data[offset + 3] = valid ? 255 : 0;
    }
  }
  context.putImageData(pixels, 0, 0);
  const mercator = L.Projection.SphericalMercator;
  const box = (w, s, e, n) =>
    L.latLngBounds(mercator.unproject(L.point(w, s)), mercator.unproject(L.point(e, n)));
  return {
    url: canvas.toDataURL(),
    bounds: box(xmin, ymin, xmax, ymax),
    inner: box(innerW, innerS, innerE, innerN),
  };
}

// The fixed view: the smallest zoom at which the embeddings fill the map.
function cover() {
  if (!map || !covered) return;
  map.setView(covered.getCenter(), map.getBoundsZoom(covered, true), { animate: false });
}

async function show() {
  const current = model.value;
  if (!map || !current) return;
  status.value = "Loading…";
  try {
    if (!images.has(current.id)) images.set(current.id, render(`${theme.value.siteRoot}${current.url}`, current.kind === "baseline"));
    const { url, bounds, inner } = await images.get(current.id);
    if (current !== model.value) return;
    overlay?.remove();
    overlay = L.imageOverlay(url, bounds, { className: "embedding-map-overlay" }).addTo(map);
    covered = inner;
    cover();
    status.value = "";
  } catch (error) {
    images.delete(current.id);
    status.value = `Could not load ${current.name}`;
    console.warn(`EmbeddingMap: ${current.url}: ${error.message}`);
  }
}

onMounted(async () => {
  L = (await import("leaflet")).default;
  map = L.map(container.value, {
    zoomControl: false,
    dragging: false,
    scrollWheelZoom: false,
    doubleClickZoom: false,
    touchZoom: false,
    boxZoom: false,
    keyboard: false,
    attributionControl: false,
    zoomSnap: 0,
  });
  const extent = model.value?.extent;
  if (extent) {
    map.fitBounds([
      [extent.south, extent.west],
      [extent.north, extent.east],
    ]);
  }
  map.on("resize", cover);
  await show();
});

watch(modelId, show);

onBeforeUnmount(() => {
  map?.remove();
  map = null;
});
</script>

<style scoped>
.embedding-map {
  margin: 0;
}

.embedding-map-frame {
  position: relative;
  height: 38.4rem;
}

/* Like the benchmark chart's whisker note. */
.embedding-map figcaption {
  padding: 8px 24px 12px;
  color: var(--vp-c-text-2);
  font-size: 13px;
}

.embedding-map-canvas {
  position: absolute;
  inset: 0;
  border-radius: 11px 11px 0 0;
  overflow: hidden;
  background: var(--vp-c-bg-soft);
  /* Leaflet's panes use z-indexes up to 1000; keep them below the navbar. */
  isolation: isolate;
  z-index: 0;
}

.embedding-map-canvas :deep(.embedding-map-overlay) {
  image-rendering: pixelated;
}

.embedding-map-select,
.embedding-map-status {
  position: absolute;
  z-index: 1;
  border: 1px solid var(--vp-c-divider);
  border-radius: 4px;
  padding: 2px 6px;
  font-size: 14px;
  color: var(--vp-c-text-1);
  background: var(--vp-c-bg);
}

/* Same menu arrow as the benchmark chart's axis menus. */
.embedding-map-select {
  top: 10px;
  left: 10px;
  padding-right: 22px;
  border-radius: 6px;
  background: var(--vp-c-bg)
    url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 10 6'%3E%3Cpath d='M1 1l4 4 4-4' fill='none' stroke='%23888' stroke-width='1.5'/%3E%3C/svg%3E")
    no-repeat right 6px center / 10px 6px;
  appearance: none;
  font-weight: 500;
  cursor: pointer;
}

.embedding-map-select:focus-visible {
  outline: 2px solid var(--vp-c-brand-1);
  outline-offset: 1px;
}

.embedding-map-status {
  bottom: 10px;
  left: 10px;
}

@media (max-width: 639px) {
  .embedding-map-frame {
    height: 24rem;
  }
}

/* In the home page's card (index.md.j2) the map fills the card. */
.embedding-card .embedding-map {
  flex: 1;
  min-width: 0;
}
</style>
