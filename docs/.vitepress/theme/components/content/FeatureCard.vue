<script setup>
// A card of the home page (index.md.j2): an image beside its text (a
// `figure-card` shows the image whole), or a map or chart filling the card
// (`embedding-card`, `benchmark-card`). The content comes from the page.
</script>

<template>
  <div class="feature-card"><slot /></div>
</template>

<!-- The rules reach only the page's content in the card, not the maps
     and charts inside it, and outrank VitePress's .vp-doc styles. -->
<style scoped>
.feature-card {
  display: flex;
  align-items: stretch;
  max-width: 1152px;
  margin: 16px auto;
  padding: 0;
  border: 1px solid var(--vp-c-bg-soft);
  border-radius: 12px;
  background-color: var(--vp-c-bg-soft);
}

.feature-card :slotted(img) {
  flex: 0 0 50%;
  width: 50%;
  border-radius: 11px 0 0 11px;
  object-fit: cover;
}

/* A figure with labels and a legend is shown whole, centered beside the text. */
.feature-card.figure-card :slotted(img) {
  align-self: center;
  height: auto;
  object-fit: contain;
}

.feature-card > :slotted(div) {
  padding: 24px;
}

.feature-card :slotted(h2) {
  margin: 0;
  padding-top: 0;
  border-top: 0;
  font-size: 16px;
  font-weight: 600;
  line-height: 24px;
}

.benchmark-card > :slotted(div) {
  flex: 1;
  min-width: 0;
}

.feature-card :slotted(h2 a) {
  color: inherit;
  text-decoration: none;
}

.feature-card :slotted(p),
.feature-card :slotted(ul) {
  margin: 8px 0 0;
  color: var(--vp-c-text-2);
  font-size: 14px;
  font-weight: 500;
  line-height: 24px;
}

.feature-card :slotted(ul) {
  padding-left: 20px;
  list-style: disc;
}

.feature-card :slotted(li + li) {
  margin-top: 4px;
}

@media (max-width: 639px) {
  .feature-card {
    align-items: stretch;
    flex-direction: column;
  }

  .feature-card :slotted(img) {
    flex-basis: auto;
    width: 100%;
    height: auto;
    aspect-ratio: 16 / 9;
    border-radius: 11px 11px 0 0;
  }

  .feature-card.figure-card :slotted(img) {
    aspect-ratio: auto;
  }
}
</style>
