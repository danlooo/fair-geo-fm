<script setup>
// Inlined rather than used as a CSS background, so that hovering a land-cover
// class can color it (see .home-map in custom.css).
import map from "./home-map.svg?raw";
</script>

<template>
  <div class="home-map-layer" v-html="map" />
</template>
