#!/usr/bin/env node
// Freeze the releases published by the former single documentation build.
//
//   node freeze.mjs <dist> <out> [--only v0.1,v0.2] [--verify <live site URL>]
//
// Until per-version builds, one VitePress build (@viteplus/versions) rendered
// every version of the site, and old tags cannot be rebuilt from their own
// scripts, which do not read today's benchmark results. So
// .github/workflows/freeze-legacy-docs.yml runs that build one last time, at
// the commit before the switch, with this kit's version switcher and banner
// (versions.json at runtime), and this script cuts its output <dist> into one
// <out>/<version>/site.tar.gz per release, laid out like the releases built
// since: unpacked at the site root by publish-staging.yml.
//
// Every archive holds its version's folder plus the files the pages load from
// the site root: the build's assets/ and vendor/, icons and images. Those are
// the same in every archive, as they come from the one build. The root
// 404.html and the version's part of the sitemap go into the version folder,
// where scripts/assemble-site.mjs looks for them.
//
// --verify compares every page's Zenodo record and DOI links with the page on
// the live site and fails on any difference, so the frozen pages link exactly
// what is published today.

import { execFileSync } from "node:child_process";
import { cpSync, mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join, relative, resolve } from "node:path";

const [distArg, outArg] = process.argv.slice(2);
const option = (name) =>
  process.argv.includes(name) ? process.argv[process.argv.indexOf(name) + 1] : "";
const verifyAt = option("--verify").replace(/\/+$/, "");
const only = option("--only").split(/[\s,]+/).filter(Boolean);
if (!distArg || !outArg) {
  console.error("usage: node freeze.mjs <dist> <out> [--only v0.1,v0.2] [--verify <live site URL>]");
  process.exit(2);
}
const dist = resolve(distArg);
const out = resolve(outArg);

const isRelease = (name) => /^v\d+(?:\.\d+)*$/.test(name);

function filesBelow(dir, base = dir) {
  const files = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const full = join(dir, entry.name);
    if (entry.isDirectory()) files.push(...filesBelow(full, base));
    else if (entry.isFile()) files.push(relative(base, full));
  }
  return files;
}

const entries = readdirSync(dist, { withFileTypes: true });
const releases = entries
  .filter((entry) => entry.isDirectory() && isRelease(entry.name))
  .map((entry) => entry.name)
  .filter((name) => only.length === 0 || only.includes(name));
const absent = only.filter((name) => !releases.includes(name));
if (absent.length) {
  console.error(`freeze: no folder for ${absent.join(", ")} in ${dist}`);
  process.exit(1);
}
// Shared by the pages: the build's assets and vendored bundles, and every
// root file that is no page (icons, images, vp-icons.css, hashmap.json). The
// root pages are redirects, rewritten on every deployment.
const shared = entries
  .filter((entry) =>
    entry.isDirectory()
      ? ["assets", "vendor"].includes(entry.name)
      : !/\.(html|xml)$/.test(entry.name),
  )
  .map((entry) => entry.name);
const sitemap = readFileSync(join(dist, "sitemap.xml"), "utf8").match(/<url>[\s\S]*?<\/url>/g) ?? [];

const zenodoLinks = (html) =>
  new Set(
    html.match(/https:\/\/(?:doi\.org\/10\.5281\/zenodo\.\d+|zenodo\.org\/(?:api\/)?records\/\d+)/g) ??
      [],
  );

let failed = false;
rmSync(out, { recursive: true, force: true });
for (const version of releases) {
  const stage = join(out, version, "site");
  mkdirSync(stage, { recursive: true });
  cpSync(join(dist, version), join(stage, version), { recursive: true });
  for (const name of shared) cpSync(join(dist, name), join(stage, name), { recursive: true });
  cpSync(join(dist, "404.html"), join(stage, version, "404.html"));
  const urls = sitemap.filter((url) => url.includes(`/${version}/`));
  writeFileSync(
    join(stage, version, "sitemap.xml"),
    '<?xml version="1.0" encoding="UTF-8"?>\n' +
      '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' +
      `${urls.join("\n")}\n</urlset>\n`,
  );
  execFileSync("tar", ["-czf", join(out, version, "site.tar.gz"), "-C", stage, "."]);
  console.log(`freeze: ${version}: ${urls.length} page(s) in ${relative(process.cwd(), out)}/${version}/site.tar.gz`);

  if (!verifyAt) continue;
  const pages = filesBelow(join(dist, version)).filter((file) => file.endsWith(".html"));
  let differing = 0;
  for (const page of pages) {
    const frozen = zenodoLinks(readFileSync(join(dist, version, page), "utf8"));
    const url = `${verifyAt}/${version}/${page.replace(/(^|\/)index\.html$/, "$1")}`;
    const response = await fetch(url);
    if (!response.ok) {
      console.error(`freeze: ${url}: HTTP ${response.status} on the live site`);
      differing += 1;
      continue;
    }
    const live = zenodoLinks(await response.text());
    const missing = [...live].filter((link) => !frozen.has(link));
    const added = [...frozen].filter((link) => !live.has(link));
    if (missing.length || added.length) {
      console.error(
        `freeze: ${version}/${page}: Zenodo links differ from the live page` +
          (missing.length ? `; missing ${missing.join(", ")}` : "") +
          (added.length ? `; added ${added.join(", ")}` : ""),
      );
      differing += 1;
    }
  }
  console.log(`freeze: ${version}: ${pages.length - differing} of ${pages.length} page(s) link the same Zenodo records as the live site`);
  if (differing) failed = true;
}
if (releases.length === 0) {
  console.error(`freeze: no release folders in ${dist}`);
  failed = true;
}
process.exit(failed ? 1 : 0);
