<script setup>
// The page's type (Tutorial, Model, Benchmark, ...) above its h1, from the
// `kicker` frontmatter that config.mjs sets by path.
import { useData } from "vitepress";

const { frontmatter } = useData();
</script>

<template>
  <p v-if="frontmatter.kicker" class="page-kicker">{{ frontmatter.kicker }}</p>
</template>

<style scoped>
.page-kicker {
  margin: 0 0 4px;
  color: var(--vp-c-brand-2);
  font-size: inherit;
  font-weight: 700;
  letter-spacing: 0.08em;
  line-height: inherit;
  text-transform: uppercase;
}
</style>
