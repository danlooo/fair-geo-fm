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

<style scoped>
/* Behind the hero, from the top of the home page; a mask fades out the
   bottom edge. */
.home-map-layer {
  position: absolute;
  inset: 0 0 auto 0;
  /* The map's own aspect ratio (1440 x 640), so the mountains stay in view. */
  height: max(640px, 44.44vw);
  z-index: -1;
  opacity: 0.75;
  -webkit-mask-image: linear-gradient(to bottom, #000 85%, transparent 100%);
  mask-image: linear-gradient(to bottom, #000 85%, transparent 100%);
}

.dark .home-map-layer {
  opacity: 0.4;
}

/* Label next to the pointer naming the hovered class. */
.home-map-label {
  position: absolute;
  z-index: 20;
  padding: 4px 10px;
  border: 1px solid var(--vp-c-divider);
  border-radius: 8px;
  background-color: var(--vp-c-bg-elv);
  box-shadow: var(--vp-shadow-2);
  font-size: 13px;
  font-weight: 600;
  pointer-events: none;
}
</style>
