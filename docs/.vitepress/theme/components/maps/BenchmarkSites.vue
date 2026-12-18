<template>
  <figure class="benchmark-sites">
    <div ref="container" class="benchmark-sites-canvas" role="img" :aria-label="ariaLabel" />
  </figure>
</template>

<script setup>
// World map of the benchmark areas for the Benchmarks overview
// (benchmarks/index.md.j2): one dot per benchmark, like the locator inset of
// each benchmark's map (BenchmarkMap.vue), linking to the benchmark's page.
// `data` is the JSON benchmarkSites in scripts/docs/benchmarks.mjs writes:
//   [{ id, name, link, lat, lon }], links relative to the overview page.
// Leaflet needs a browser, so it is loaded on mount.
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { useRouter } from "vitepress";
import "leaflet/dist/leaflet.css";

const props = defineProps({
  data: { type: String, required: true },
});

const sites = computed(() => {
  try {
    return JSON.parse(props.data);
  } catch {
    return [];
  }
});
const ariaLabel = computed(
  () => `Map of the benchmark areas: ${sites.value.map((site) => site.name).join("; ")}`,
);

const container = ref(null);
const router = useRouter();
let map = null;

onMounted(async () => {
  const L = (await import("leaflet")).default;
  map = L.map(container.value, {
    scrollWheelZoom: false,
    zoomSnap: 0,
    worldCopyJump: true,
  });
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
  }).addTo(map);
  const escape = (text) => String(text).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
  for (const site of sites.value) {
    L.circleMarker([site.lat, site.lon], {
      radius: 6,
      color: "#ffffff",
      weight: 2,
      fillColor: "#d6336c",
      fillOpacity: 1,
    })
      .bindTooltip(escape(site.name), { direction: "top", offset: [0, -6] })
      .on("click", () => router.go(new URL(site.link, window.location.href).pathname))
      .addTo(map);
  }
  // The whole world, as wide as the map.
  map.setView([20, 0], Math.log2(container.value.clientWidth / 256));
});

onBeforeUnmount(() => {
  map?.remove();
  map = null;
});
</script>

<style scoped>
.benchmark-sites {
  margin: 16px 0;
}

.benchmark-sites-canvas {
  aspect-ratio: 2/1;
  border: 1px solid var(--vp-c-divider);
  border-radius: 8px;
  overflow: hidden;
  background: #aad3df;
  /* Leaflet's panes use z-indexes up to 1000; keep them below the navbar. */
  isolation: isolate;
  z-index: 0;
}

.benchmark-sites-canvas :deep(.leaflet-interactive) {
  cursor: pointer;
}
</style>
