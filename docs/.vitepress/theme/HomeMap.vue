<script setup>
// The land-cover map behind the home page (home-map.svg), inlined so that
// hovering a class colors it (custom.css) and names it in a label next to the
// pointer.
import { computed, ref } from "vue";
import map from "./home-map.svg?raw";
import { activeClasses, labels } from "./landCover.mjs";

const layer = ref(null);
const hovered = ref(null);

function onMove(event) {
  const rect = layer.value.getBoundingClientRect();
  const landCover = event.target?.getAttribute?.("class")?.match(/\blc-(\w+)/)?.[1];
  // Relative to the layer, which starts at the top of the home page, like the
  // label; on the pointer's left near the right edge.
  const x = event.clientX - rect.left;
  hovered.value = landCover
    ? { landCover, x, y: event.clientY - rect.top, flip: x > rect.width - 160 }
    : null;
}

const labelStyle = computed(() => {
  if (!hovered.value) return {};
  const { x, y, flip } = hovered.value;
  return {
    left: `${flip ? x - 12 : x + 12}px`,
    top: `${y + 12}px`,
    transform: flip ? "translateX(-100%)" : undefined,
  };
});
</script>

<template>
  <div
    ref="layer"
    class="home-map-layer land-cover"
    :class="activeClasses(hovered ? [hovered.landCover] : [])"
    @mousemove="onMove"
    @mouseleave="hovered = null"
    v-html="map"
  />
  <div v-if="hovered" class="home-map-label" :style="labelStyle">
    {{ labels[hovered.landCover] }}
  </div>
</template>
