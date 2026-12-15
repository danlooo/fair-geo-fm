<script setup>
// Replaces VitePress's VPFooter (aliased in config.mjs): a strip of the
// land-cover map (MapBanner.vue) fading in upwards, then the same message and
// copyright on a grey band below it. The site has no sidebar, so the
// default footer's has-sidebar variant is left out.
import { useData } from "vitepress";
import MapBanner from "./MapBanner.vue";

const { theme, frontmatter } = useData();
</script>

<template>
  <footer v-if="theme.footer && frontmatter.footer !== false" class="VPFooter">
    <div class="map">
      <MapBanner bottom />
    </div>
    <div class="band">
      <div class="container">
        <p v-if="theme.footer.message" class="message" v-html="theme.footer.message"></p>
        <p v-if="theme.footer.copyright" class="copyright" v-html="theme.footer.copyright"></p>
      </div>
    </div>
  </footer>
</template>

<style scoped>
.VPFooter {
  position: relative;
  z-index: var(--vp-z-index-footer);
}

/* The map strip's 200 px, above the band. */
.map {
  position: relative;
  isolation: isolate;
  height: 200px;
}

/* The grey of the map's cities (landCover.css). */
.band {
  padding: 32px 24px;
  background-color: var(--lc-city);
}

@media (min-width: 768px) {
  .band {
    padding: 32px;
  }
}

.VPFooter :deep(a) {
  text-decoration-line: underline;
  text-underline-offset: 2px;
  transition: color 0.25s;
}

.container {
  margin: 0 auto;
  max-width: var(--vp-layout-max-width);
  text-align: center;
}

.message,
.copyright {
  line-height: 24px;
  font-size: 14px;
  font-weight: 500;
  color: var(--vp-c-text-1);
}

/* The NFDI4Earth logo (set in config.mjs) sits inline in the message's line:
   an inline image stands on the text baseline, which every browser places the
   same way (flex baseline alignment differs). The wordmark's own baseline is
   5.7 px (17.7 %) above the image's bottom edge, so it is lowered by as much
   to line the two up. VitePress makes images blocks by default. */
.message :deep(.footer-logo) {
  display: inline;
  height: 32px;
  width: auto;
  margin-right: 16px;
  vertical-align: -5.7px;
}
</style>
