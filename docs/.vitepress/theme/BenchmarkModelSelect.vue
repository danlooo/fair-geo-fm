<template>
  <div v-if="models.length" class="benchmark-model-select">
    <label for="benchmark-model-select">Model</label>
    <select id="benchmark-model-select" v-model="selectedBenchmarkModel">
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
import { selectedBenchmarkModel } from "./benchmarkSelection.js";

const SELECTOR = ".benchmark-usage[data-benchmark-model]";

const models = ref([]);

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
  const ids = models.value.map((model) => model.id);
  // Keep the selection when the page is revisited (e.g. a version switch) if
  // that version has the model.
  if (!ids.includes(selectedBenchmarkModel.value)) {
    selectedBenchmarkModel.value = ids[0] ?? "";
  }
  show(selectedBenchmarkModel.value);
});

watch(selectedBenchmarkModel, show);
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
  /* A classic dropdown: the native control with a drawn triangle, because the
     site's reset removes the browser's own arrow. */
  appearance: none;
  min-width: 14rem;
  max-width: 100%;
  padding: 0.4rem 2.25rem 0.4rem 0.75rem;
  border: 1px solid var(--vp-c-divider);
  border-radius: 6px;
  background-color: var(--vp-c-bg-soft);
  background-image:
    linear-gradient(45deg, transparent 50%, var(--vp-c-text-2) 50%),
    linear-gradient(135deg, var(--vp-c-text-2) 50%, transparent 50%);
  background-position:
    calc(100% - 1.1rem) 50%,
    calc(100% - 0.75rem) 50%;
  background-size: 0.35rem 0.35rem;
  background-repeat: no-repeat;
  color: var(--vp-c-text-1);
  font: inherit;
  cursor: pointer;
}

.benchmark-model-select select:hover,
.benchmark-model-select select:focus {
  border-color: var(--vp-c-brand-1);
}
</style>
