<script setup>
// A grey strip of the home page's land-cover map behind the top of every doc
// page; the Guide, Models and Benchmarks sections each show their own part of
// the map, other pages the fields.
import { computed } from "vue";
import { useData } from "vitepress";
import { mapSvg } from "./landCover.mjs";

// Top of the 200 px tall crop of the 1440 x 640 map, per section.
const crops = { guide: 40, models: 420, benchmarks: 280 };
const otherCrop = 160;

const { page } = useData();

const section = computed(
  () => page.value.relativePath.match(/(?:^|\/)(guide|models|benchmarks)\//)?.[1],
);

const svg = computed(() => mapSvg(crops[section.value] ?? otherCrop, 200));
</script>

<template>
  <div class="map-banner land-cover" aria-hidden="true" v-html="svg" />
</template>

<style scoped>
.map-banner {
  position: absolute;
  inset: 0 0 auto 0;
  height: 200px;
  z-index: -1;
  opacity: 0.6;
  pointer-events: none;
  -webkit-mask-image: linear-gradient(to bottom, #000 30%, transparent 100%);
  mask-image: linear-gradient(to bottom, #000 30%, transparent 100%);
}

.dark .map-banner {
  opacity: 0.3;
}

/* All grey, the ocean too. */
.map-banner :deep(.home-map) {
  --lc-ocean: #cccccc;
}
</style>
