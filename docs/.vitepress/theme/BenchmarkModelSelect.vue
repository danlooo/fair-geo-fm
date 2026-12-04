<template>
  <div v-if="models.length" class="benchmark-model-select">
    <label for="benchmark-model-select">Model</label>
    <select id="benchmark-model-select" v-model="selected">
      <option v-for="model in models" :key="model.id" :value="model.id">
        {{ model.name }}
      </option>
    </select>
  </div>
</template>

<script setup>
// Model selector for the Benchmarks page's usage examples. prepare-docs.mjs
// renders one block per model from benchmarks/usage.md.j2 as static HTML, each
// carrying data-benchmark-model and data-benchmark-name; this component reads
// those blocks, so the options cannot drift from the rendered examples, and
// shows only the selected model's block. Without JavaScript every block stays
// visible.
import { onMounted, ref, watch } from "vue";

const SELECTOR = ".benchmark-usage[data-benchmark-model]";

const models = ref([]);
const selected = ref("");

function show(model) {
  for (const block of document.querySelectorAll(SELECTOR)) {
    block.hidden = block.dataset.benchmarkModel !== model;
  }
}

onMounted(() => {
  models.value = [...document.querySelectorAll(SELECTOR)].map((block) => ({
    id: block.dataset.benchmarkModel,
    name: block.dataset.benchmarkName || block.dataset.benchmarkModel,
  }));
  if (models.value.length) selected.value = models.value[0].id;
});

watch(selected, show);
</script>

<style scoped>
.benchmark-model-select {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  margin: 1rem 0;
}

.benchmark-model-select label {
  font-weight: 600;
}

.benchmark-model-select select {
  min-width: 14rem;
  max-width: 100%;
  padding: 0.35rem 0.6rem;
  border: 1px solid var(--vp-c-divider);
  border-radius: 6px;
  background: var(--vp-c-bg-soft);
  color: var(--vp-c-text-1);
  font: inherit;
}
</style>
