<script setup>
// Navbar link to the STAC catalog of this version, in STAC Browser. A release
// opens the catalog in its Zenodo record, main the staging tree. The URL
// (stacCatalog in config.mjs) is written by prepare-docs.mjs; Zenodo releases
// use the API's CORS-enabled /content route.
import { computed, inject } from "vue";
import { useData } from "vitepress";

defineProps({
  // Set by VitePress when the item is rendered in the mobile screen menu.
  screenMenu: { type: Boolean, default: false },
});

const { theme } = useData();
const closeScreen = inject("close-screen", () => {});

const target = computed(
  () => theme.value.stacCatalog || "https://danlooo.github.io/fair-geo-fm/main/stac/catalog.json",
);
const href = computed(
  () =>
    `https://browser.moregeo.it/external/${target.value.replace(/^https?:\/\//, "")}`,
);
</script>

<template>
  <a
    class="stac-nav-link"
    :class="{ screen: screenMenu }"
    :href="href"
    tabindex="0"
    @click="closeScreen"
  >
    STAC
  </a>
</template>

<style scoped>
.stac-nav-link {
  display: flex;
  align-items: center;
  padding: 0 12px;
  line-height: var(--vp-nav-height);
  font-size: 14px;
  font-weight: 500;
  color: var(--vp-c-text-1);
  transition: color 0.25s;
}

.stac-nav-link:hover {
  color: var(--vp-c-brand-1);
}

.stac-nav-link.screen {
  display: block;
  border-bottom: 1px solid var(--vp-c-divider);
  padding: 12px 0 11px;
  line-height: 24px;
}
</style>
