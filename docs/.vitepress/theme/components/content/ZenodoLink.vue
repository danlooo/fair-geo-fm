<script setup>
// Inline link to the Zenodo record of this version, for use in page text. Same
// URL as ZenodoNavLink.
import { computed } from "vue";
import { useData } from "vitepress";

defineProps({
  // Text of the link.
  label: { type: String, default: "Zenodo" },
});

const { theme } = useData();

// Always set by prepare-docs.mjs, from the concept DOI in CITATION.cff.
const href = computed(() => theme.value.zenodoRecord);
</script>

<template>
  <a :href="href">{{ label }}</a>
</template>
