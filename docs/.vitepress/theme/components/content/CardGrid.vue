<template>
  <div class="card-grid"><slot /></div>
</template>

<style scoped>
/* One column, so the cards stay full width. */
.card-grid {
  display: grid;
  grid-template-columns: 1fr;
  gap: 16px;
  margin: 24px 0;
}
</style>
