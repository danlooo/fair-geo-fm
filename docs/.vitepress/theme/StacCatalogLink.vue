<script setup>
// Inline link to the STAC catalog of this version, for pages without template
// variables (e.g. the home page). Same URL as StacNavLink.
import { computed } from "vue";
import { useData } from "vitepress";

const props = defineProps({
  // Text of the link.
  label: { type: String, default: "catalog" },
  // Wrap the catalog URL in the STAC Browser viewer instead of linking JSON.
  browser: { type: Boolean, default: false },
});

const { theme } = useData();

const target = computed(
  () => theme.value.stacCatalog || "https://danlooo.github.io/fair-geo-fm/main/stac/catalog.json",
);
const href = computed(() =>
  props.browser
    ? `https://browser.moregeo.it/external/${target.value.replace(/^https?:\/\//, "")}`
    : target.value,
);
</script>

<template>
  <a :href="href">{{ label }}</a>
</template>
