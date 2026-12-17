<script setup>
// A card that links to a page: the title, a short description (default slot)
// and badges (`badges` slot), e.g. on the Models, Benchmarks and Tutorials
// pages, inside a CardGrid. Other attributes, such as the data-* attributes
// ModelFilter.vue reads, land on the link. `href` is used as given, so keep
// it relative (./<page>/): an absolute path would miss the version's base.
defineProps({
  href: { type: String, required: true },
  title: { type: String, required: true },
});
</script>

<template>
  <a class="card" :href="href">
    <h3 class="title">{{ title }}</h3>
    <p v-if="$slots.default" class="description"><slot /></p>
    <p v-if="$slots.badges" class="badges"><slot name="badges" /></p>
  </a>
</template>

<style scoped>
/* The whole card is the link. Display block outranks the UA [hidden] rule
   that ModelFilter.vue hides cards with, so restore it. */
.card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 16px;
  border: 1px solid var(--vp-c-divider);
  border-radius: 12px;
  background-color: var(--vp-c-bg-soft);
  color: inherit;
  font-weight: inherit;
  text-decoration: none;
  transition: border-color 0.2s, box-shadow 0.2s;
}

.card[hidden] {
  display: none;
}

.card:hover {
  border-color: var(--vp-c-brand-2);
  box-shadow: var(--vp-shadow-2);
}

.title {
  margin: 0;
  padding: 0;
  border: 0;
  color: var(--vp-c-text-1);
  font-size: 1.1rem;
  line-height: 1.4;
}

.card:hover .title {
  color: var(--vp-c-brand-2);
}

.description {
  display: -webkit-box;
  margin: 0;
  overflow: hidden;
  color: var(--vp-c-text-2);
  font-size: 0.9rem;
  line-height: 1.5;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 3;
}

.badges {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin: 0;
}
</style>
