<script setup>
// A grey strip of the home page's land-cover map behind the top of every doc
// page, and with `bottom` behind its end, above the footer (on the home page
// too); the Guide, Models and Benchmarks sections each show their own part of
// the map, other pages the fields.
import { computed } from "vue";
import { useData } from "vitepress";
import { mapSvg } from "./landCover.mjs";

// Top of the 200 px tall crop of the 1440 x 640 map, per section.
const crops = { guide: 40, models: 420, benchmarks: 280 };
const otherCrop = 160;

const props = defineProps({ bottom: Boolean });

const { page } = useData();

const section = computed(
  () => page.value.relativePath.match(/(?:^|\/)(guide|models|benchmarks)\//)?.[1],
);

// The bottom strip shows another part of the map than the top one: 220 px
// further down, wrapping within the 440 px a crop can start at.
const svg = computed(() => {
  const top = crops[section.value] ?? otherCrop;
  return mapSvg(props.bottom ? (top + 220) % 440 : top, 200);
});
</script>

<template>
  <div
    class="map-banner land-cover"
    :class="{ bottom: props.bottom }"
    aria-hidden="true"
    v-html="svg"
  />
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

/* Fades upwards from the footer. */
.map-banner.bottom {
  inset: auto 0 0 0;
  -webkit-mask-image: linear-gradient(to top, #000 30%, transparent 100%);
  mask-image: linear-gradient(to top, #000 30%, transparent 100%);
}

.dark .map-banner {
  opacity: 0.3;
}

/* All grey, the ocean too. */
.map-banner :deep(.home-map) {
  --lc-ocean: #cccccc;
}
</style>
