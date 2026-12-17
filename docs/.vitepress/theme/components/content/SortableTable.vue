<template>
  <div ref="root" class="sortable-table">
    <slot />
  </div>
</template>

<script setup>
// Makes the Markdown table in its slot sortable by clicking a column header.
// The table stays static HTML (readable without JavaScript and by search);
// the headers become buttons once the page is mounted. Blank lines around the
// table are required so VitePress parses it as Markdown:
//
//   <SortableTable>
//
//   | Source | Accuracy |
//   | --- | --: |
//   | ... | ... |
//
//   </SortableTable>
//
// Cells compare by their leading number ("0.91", "1.17 CPU-h"),
// "m:ss" durations by seconds, ISO dates and other text alphabetically. Empty
// cells ("—") always sort last. Rows whose first cell is bold, such as a
// total, stay at the bottom. `sorted` and `direction` name the column the
// rendered rows are already sorted by, e.g.
// <SortableTable sorted="ROC AUC" direction="descending">.
import { onMounted, ref } from "vue";

// The column the server-rendered rows are already sorted by, so its header
// shows the sort indicator from the start (header text and direction).
const props = defineProps({
  sorted: { type: String, default: "" },
  direction: { type: String, default: "descending" },
});

const root = ref(null);
const MISSING = new Set(["", "—", "–", "-"]);

// A cell's own value is the text before its first line break; a second line
// (e.g. a confidence interval) does not take part in sorting.
function leadingText(cell) {
  let text = "";
  for (const node of cell?.childNodes ?? []) {
    if (node.nodeName === "BR") break;
    text += node.textContent;
  }
  return text.trim();
}

function sortKey(cell) {
  const text = leadingText(cell);
  if (MISSING.has(text)) return null;
  if (/^\d{4}-\d{2}-\d{2}/.test(text)) return text;
  const duration = /^(\d+):(\d{2})\b/.exec(text);
  if (duration) return Number(duration[1]) * 60 + Number(duration[2]);
  const number = /^[-+]?\d+(?:\.\d+)?/.exec(text.replace(/,/g, ""));
  if (number) return Number(number[0]);
  return text.toLowerCase();
}

// Numbers before text, so a column mixing both stays readable.
function compare(a, b) {
  if (typeof a === "number" && typeof b === "number") return a - b;
  if (typeof a === "number") return -1;
  if (typeof b === "number") return 1;
  return a.localeCompare(b);
}

function isPinned(row) {
  return row.cells[0]?.querySelector("strong") != null;
}

function sortRows(table, index, direction) {
  const body = table.tBodies[0];
  const rows = [...body.rows];
  const sign = direction === "ascending" ? 1 : -1;
  const keyed = rows
    .filter((row) => !isPinned(row))
    .map((row, position) => ({ row, position, key: sortKey(row.cells[index]) }));
  keyed.sort((x, y) => {
    if (x.key === null || y.key === null) {
      return (x.key === null) - (y.key === null) || x.position - y.position;
    }
    return sign * compare(x.key, y.key) || x.position - y.position;
  });
  for (const { row } of keyed) body.appendChild(row);
  for (const row of rows.filter(isPinned)) body.appendChild(row);
}

onMounted(() => {
  const table = root.value?.querySelector("table");
  if (!table?.tHead || !table.tBodies.length) return;
  const headers = [...table.tHead.rows[0].cells];

  headers.forEach((header, index) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "sortable-table-button";
    while (header.firstChild) button.appendChild(header.firstChild);
    header.appendChild(button);
    const initial =
      props.sorted && button.textContent.trim() === props.sorted
        ? props.direction
        : "none";
    header.setAttribute("aria-sort", initial);

    button.addEventListener("click", () => {
      const current = header.getAttribute("aria-sort");
      // Scores read best first, so a numeric column starts high to low; a
      // text column starts A to Z.
      const numeric = [...table.tBodies[0].rows].some(
        (row) => typeof sortKey(row.cells[index]) === "number",
      );
      const next =
        current === "none"
          ? numeric
            ? "descending"
            : "ascending"
          : current === "ascending"
            ? "descending"
            : "ascending";
      for (const other of headers) other.setAttribute("aria-sort", "none");
      header.setAttribute("aria-sort", next);
      sortRows(table, index, next);
    });
  });
});
</script>

<style scoped>
/* Column headers become buttons with a sort indicator; aria-sort on the
   header carries the state. The table and its buttons are slot content, built
   by the script, so the rules reach them with :deep(). */
.vp-doc .sortable-table :deep(.sortable-table-button) {
  padding: 0;
  border: 0;
  background: none;
  color: inherit;
  font: inherit;
  text-align: inherit;
  cursor: pointer;
}

.vp-doc .sortable-table :deep(.sortable-table-button::after) {
  content: "↕";
  margin-left: 0.3em;
  font-size: 0.85em;
  opacity: 0.35;
}

.vp-doc .sortable-table :deep(th[aria-sort="ascending"] .sortable-table-button::after) {
  content: "▲";
  opacity: 0.8;
}

.vp-doc .sortable-table :deep(th[aria-sort="descending"] .sortable-table-button::after) {
  content: "▼";
  opacity: 0.8;
}

.vp-doc .sortable-table :deep(.sortable-table-button:focus-visible) {
  outline: 2px solid var(--vp-c-brand-1);
  outline-offset: 2px;
  border-radius: 2px;
}
</style>
