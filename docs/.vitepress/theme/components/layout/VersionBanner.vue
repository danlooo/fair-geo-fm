<script setup>
// Shown above the h1 on every page that is not the latest release, linking to
// the same page there (or its home page). An older release is outdated; main
// is a preview of the next release. The latest release comes from
// versions.json at runtime (versions.mjs), so a frozen release learns that it
// became outdated. The home page uses VitePress's home layout, which does not
// render the doc slots, so the banner never appears there.
import { computed } from "vue";
import { isRelease, useVersions } from "../../lib/versions.mjs";

const { siteRoot, version, latest, pageUrl, open } = useVersions();

const isOutdated = computed(
  () => isRelease(version.value) && latest.value !== "" && version.value !== latest.value,
);
const isPreview = computed(() => !isRelease(version.value));
// Before the latest release is known, the site root redirects to it.
const target = computed(() => (latest.value ? pageUrl(latest.value) : siteRoot.value));

function follow(event) {
  if (latest.value) open(latest.value, event);
}
</script>

<template>
  <div v-if="isOutdated" class="version-banner">
    This is an outdated version. See the
    <a :href="target" @click="follow">latest stable release</a> for the current documentation.
  </div>
  <div v-else-if="isPreview" class="version-banner">
    This is a preview version. See the
    <a :href="target" @click="follow">latest stable release</a> for production workflows.
  </div>
</template>

<style scoped>
/* Styled like a VitePress warning custom block. */
.version-banner {
  margin: 0 0 16px;
  padding: 12px 16px;
  border-left: 4px solid var(--vp-c-warning-1);
  border-radius: 4px;
  background-color: var(--vp-c-warning-soft);
  color: var(--vp-c-text-1);
  font-size: 14px;
  line-height: 1.5;
}

.version-banner a {
  color: var(--vp-c-brand-1);
  font-weight: 600;
  text-decoration: underline;
}
</style>
