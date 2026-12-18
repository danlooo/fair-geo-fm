<script setup>
// A chart's menu (BenchmarkBars.vue, BenchmarkScatter.vue): a native select
// with a downward triangle at its right end. `options` are { value, label };
// other attributes, such as the `id` a label points at, land on the select.
const model = defineModel({ required: true });
defineProps({
  options: { type: Array, required: true },
});
</script>

<template>
  <select v-model="model" class="chart-select">
    <option v-for="option in options" :key="option.value" :value="option.value">
      {{ option.label }}
    </option>
  </select>
</template>

<style scoped>
.chart-select {
  padding: 2px 22px 2px 6px;
  border: 1px solid var(--vp-c-divider);
  border-radius: 6px;
  background: var(--vp-c-bg)
    url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 10 6'%3E%3Cpath d='M0 0h10L5 6z' fill='%23888'/%3E%3C/svg%3E")
    no-repeat right 6px center / 10px 6px;
  appearance: none;
  color: var(--vp-c-text-1);
  font: inherit;
  font-weight: 500;
  cursor: pointer;
}

.chart-select:focus-visible {
  outline: 2px solid var(--vp-c-brand-1);
  outline-offset: 1px;
}
</style>
