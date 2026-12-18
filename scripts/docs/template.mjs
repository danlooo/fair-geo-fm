// The pages rendered from Markdown templates (*.md.j2). prepare-docs collects
// each page's values; scripts/render-pages.py renders them all with Jinja2,
// in the same environment as the model READMEs.

import { relative } from "node:path";
import { repoRoot, runScript } from "./env.mjs";

// pages: [{ template, target, values }], template and target as absolute
// paths. A value JavaScript leaves undefined is passed as null, so a template
// can test it.
export function renderPages(pages) {
  if (!pages.length) return;
  const input = JSON.stringify(
    {
      pages: pages.map(({ template, target, values }) => ({
        template: relative(repoRoot, template),
        target,
        values,
      })),
    },
    (key, value) => (value === undefined ? null : value),
  );
  runScript("render-pages.py", [], input);
}
