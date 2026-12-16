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

const href = computed(
  () => theme.value.zenodoRecord || "https://doi.org/10.5281/zenodo.24275707",
);
</script>

<template>
  <a :href="href">{{ label }}</a>
</template>
