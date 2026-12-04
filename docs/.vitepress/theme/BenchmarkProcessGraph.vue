<template>
  <ProcessGraph
    v-if="selectedBenchmarkModel"
    :key="selectedBenchmarkModel"
    :id="`process-graph-benchmark-${selectedBenchmarkModel}`"
    :src="`${selectedBenchmarkModel}/process_graph.json`"
    :downloads="['classifier-udf.py']"
  />
</template>

<script setup>
// The Benchmarks page's process graph for the model selected in
// BenchmarkModelSelect: the model's embedding process as one node, followed by
// the classifier process with its `data` parameter bound to the embeddings.
// prepare-docs.mjs writes one graph per model next to the page
// (writeBenchmarkGraphs), plus classifier-udf.py, the classifier's UDF source
// as a readable Python file. The key remounts the viewer when the model changes.
import ProcessGraph from "./ProcessGraph.vue";
import { selectedBenchmarkModel } from "./benchmarkSelection.js";
</script>
