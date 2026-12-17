<template>
  <img v-if="!missing" class="tutorial-figure" :src="href" :alt="alt" @error="missing = true" />
</template>

<script setup>
// A figure that a tutorial page's code displays with plt.show(), saved by
// scripts/test-tutorials.py and copied next to the page as
// figures/<src> by scripts/prepare-docs.mjs. The path is bound, not written
// into the template, so the build does not import it: a figure that is not
// published yet (e.g. in a local build) is hidden instead of failing the build.
import { computed, ref } from "vue";

const props = defineProps({
  src: { type: String, required: true },
  alt: { type: String, default: "" },
});

const missing = ref(false);
// Relative to the page, where the figures are published.
const href = computed(() => `figures/${props.src}`);
</script>

<style scoped>
.tutorial-figure {
  display: block;
  width: 100%;
  max-width: 400px;
}
</style>
