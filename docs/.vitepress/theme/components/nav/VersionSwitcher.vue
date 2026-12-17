<script setup>
// Navbar menu of the site's versions (versions.mjs). Each entry opens the
// current page in that version, or its home page where the page is missing.
// The entries are plain links rather than VPMenuLink: that would prefix the
// URL with this build's base, which belongs to the current version only.
import { computed, ref } from "vue";
import VPFlyout from "vitepress/dist/client/theme-default/components/VPFlyout.vue";
import { useVersions } from "../../lib/versions.mjs";

defineProps({
  // Set by VitePress when the item is rendered in the mobile screen menu.
  screenMenu: { type: Boolean, default: false },
});

const { version, latest, versions, pageUrl, open } = useVersions();
const others = computed(() => versions.value.filter((name) => name !== version.value));
const label = (name) => (name === latest.value ? `${name} (latest)` : name);
const isOpen = ref(false);
</script>

<template>
  <!-- Without other versions (e.g. no versions.json in `vitepress dev`) the
       button only names the version. -->
  <VPFlyout
    v-if="!screenMenu"
    class="version-switcher"
    :class="{ alone: others.length === 0 }"
    icon="vpi-versioning"
    :button="label(version)"
    label="Switch version"
  >
    <div v-for="name in others" :key="name" class="version-item">
      <a class="version-link" :href="pageUrl(name)" @click="open(name, $event)">
        {{ label(name) }}
      </a>
    </div>
  </VPFlyout>

  <div v-else-if="others.length > 0" class="version-screen" :class="{ open: isOpen }">
    <button
      class="version-screen-button"
      type="button"
      aria-controls="version-screen-items"
      :aria-expanded="isOpen"
      @click="isOpen = !isOpen"
    >
      <span><span class="vpi-versioning version-screen-icon" />{{ label(version) }}</span>
      <span class="vpi-plus version-screen-toggle" />
    </button>
    <div id="version-screen-items" class="version-screen-items">
      <a
        v-for="name in others"
        :key="name"
        class="version-screen-link"
        :href="pageUrl(name)"
        @click="open(name, $event)"
      >
        {{ label(name) }}
      </a>
    </div>
  </div>
</template>

<style scoped>
.version-switcher {
  display: flex;
  align-items: center;
}

.version-switcher.alone :deep(.menu),
.version-switcher.alone :deep(.text-icon) {
  display: none;
}

/* As VitePress's VPMenuLink. */
.version-link {
  display: block;
  border-radius: 6px;
  padding: 0 12px;
  line-height: 32px;
  font-size: 14px;
  font-weight: 500;
  color: var(--vp-c-text-1);
  white-space: nowrap;
  transition:
    background-color 0.25s,
    color 0.25s;
}

.version-link:hover {
  color: var(--vp-c-brand-1);
  background-color: var(--vp-c-default-soft);
}

/* As VitePress's VPScreenMenuGroup. */
.version-screen {
  border-bottom: 1px solid var(--vp-c-divider);
  height: 48px;
  overflow: hidden;
  transition: border-color 0.5s;
}

.version-screen.open {
  padding-bottom: 10px;
  height: auto;
}

.version-screen-button {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 12px 4px 11px 0;
  width: 100%;
  line-height: 24px;
  font-size: 14px;
  font-weight: 500;
  color: var(--vp-c-text-1);
  transition: color 0.25s;
}

.version-screen-button:hover,
.version-screen.open .version-screen-button {
  color: var(--vp-c-brand-1);
}

.version-screen-icon {
  margin-right: 8px;
}

.version-screen-toggle {
  transition: transform 0.25s;
}

.version-screen.open .version-screen-toggle {
  transform: rotate(45deg);
}

.version-screen-items {
  visibility: hidden;
}

.version-screen.open .version-screen-items {
  visibility: visible;
}

.version-screen-link {
  display: block;
  padding-left: 12px;
  line-height: 32px;
  font-size: 14px;
  font-weight: 400;
  color: var(--vp-c-text-1);
}

.version-screen-link:hover {
  color: var(--vp-c-brand-1);
}
</style>

<style>
/* Branching icon, used by VPFlyout outside this component's scope. */
.vpi-versioning {
  --icon: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='%23000' stroke-width='2.2' stroke-linecap='round' stroke-linejoin='round'%3E%3Ccircle cx='17' cy='5' r='2'/%3E%3Ccircle cx='7' cy='5' r='2'/%3E%3Ccircle cx='7' cy='19' r='2'/%3E%3Cpath d='M7 7v10M17 7v1c0 2.5-2 3-2 3l-6 2s-2 .5-2 3v1'/%3E%3C/svg%3E");
}
</style>
