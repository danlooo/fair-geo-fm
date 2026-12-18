#!/usr/bin/env node
// Assemble the documentation site from the builds of its versions.
//
//   node scripts/assemble-site.mjs [dist]    (default docs/.vitepress/dist)
//
// Every version is its own VitePress build (docs/.vitepress/config.mjs):
// dist/main/ from `npm run build`, and dist/<tag>/ for every release, whose
// frozen build _site.yml unpacks there from the release's site.tar.gz.
// This script adds what belongs to no single version, at the site root:
//
//   versions.json   the latest release and the versions in menu order, read
//                   at runtime by every version (theme/lib/versions.mjs)
//   index.html      redirect to the latest release
//   <page>          a redirect to the latest release for each of its pages, so
//                   unversioned URLs such as /fair-geo-fm/models/ keep working
//   404.html        the latest release's not-found page
//   sitemap.xml     the sitemaps of all versions
//   previews/, coverage/  files every version reads from the site root, as
//                   prepare-docs.mjs wrote them to docs/.vitepress/site-root/
//   .nojekyll       so GitHub Pages serves folders starting with _

import {
  cpSync,
  existsSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  statSync,
  writeFileSync,
} from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { isRelease } from "../docs/.vitepress/theme/lib/release.mjs";

const dist = resolve(process.argv[2] || "docs/.vitepress/dist");
const siteRoot = join(resolve("docs"), ".vitepress", "site-root");
// Path of the site root on its host, e.g. /fair-geo-fm.
const basePath = new URL(
  process.env.DOCS_SITE_BASE_URL || "https://danlooo.github.io/fair-geo-fm",
).pathname.replace(/\/+$/, "");

const parts = (name) => name.slice(1).split(".").map(Number);
function newerFirst(a, b) {
  const [x, y] = [parts(a), parts(b)];
  for (let i = 0; i < Math.max(x.length, y.length); i += 1) {
    if ((x[i] ?? 0) !== (y[i] ?? 0)) return (y[i] ?? 0) - (x[i] ?? 0);
  }
  return 0;
}

function filesBelow(dir, base = dir) {
  const files = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const full = join(dir, entry.name);
    if (entry.isDirectory()) files.push(...filesBelow(full, base));
    else if (entry.isFile()) files.push(relative(base, full));
  }
  return files;
}

const built = readdirSync(dist, { withFileTypes: true })
  .filter((entry) => entry.isDirectory() && existsSync(join(dist, entry.name, "index.html")))
  .map((entry) => entry.name);
const releases = built.filter(isRelease).sort(newerFirst);
if (!built.includes("main")) throw new Error(`assemble-site: ${dist}/main has no build`);
const latest = releases[0] ?? "main";
// The latest release first, then the preview of the next one, then the older
// releases, newest first.
const versions = [...new Set([latest, "main", ...releases])];

writeFileSync(join(dist, "versions.json"), `${JSON.stringify({ latest, versions }, null, 2)}\n`);
console.log(`assemble-site: ${versions.join(", ")} (latest ${latest})`);

function redirectPage(target) {
  const href = target.replace(/&/g, "&amp;").replace(/"/g, "&quot;");
  return `<!DOCTYPE html>
<html lang="en">
  <head>
    <meta charset="utf-8">
    <title>Redirecting to the latest release</title>
    <link rel="canonical" href="${href}">
    <script>location.replace(${JSON.stringify(target)} + location.search + location.hash)</script>
    <meta http-equiv="refresh" content="0; url=${href}">
  </head>
  <body>
    <p>Redirecting to the <a href="${href}">latest release</a>.</p>
  </body>
</html>
`;
}

// The site root and every page of the latest release without its version.
let redirects = 0;
for (const file of filesBelow(join(dist, latest))) {
  if (!file.endsWith(".html") || file === "404.html") continue;
  const route = file === "index.html" ? "" : file.replace(/(^|\/)index\.html$/, "$1");
  const target = join(dist, file);
  mkdirSync(dirname(target), { recursive: true });
  writeFileSync(target, redirectPage(`${basePath}/${latest}/${route}`));
  redirects += 1;
}
console.log(`assemble-site: wrote ${redirects} redirect(s) to ${latest}`);

// GitHub Pages serves the root 404.html for every missing path. Its asset URLs
// are absolute, so the page works from the root.
const notFound = [latest, "main"].map((name) => join(dist, name, "404.html")).find(existsSync);
if (notFound) cpSync(notFound, join(dist, "404.html"));

const urls = built
  .map((name) => join(dist, name, "sitemap.xml"))
  .filter(existsSync)
  .flatMap((file) => readFileSync(file, "utf8").match(/<url>[\s\S]*?<\/url>/g) ?? []);
writeFileSync(
  join(dist, "sitemap.xml"),
  '<?xml version="1.0" encoding="UTF-8"?>\n' +
    '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' +
    `${urls.join("\n")}\n</urlset>\n`,
);
console.log(`assemble-site: wrote ${urls.length} URL(s) to sitemap.xml`);

if (existsSync(siteRoot) && statSync(siteRoot).isDirectory()) {
  cpSync(siteRoot, dist, { recursive: true });
  console.log(`assemble-site: copied ${relative(process.cwd(), siteRoot)}/ to the site root`);
} else {
  console.warn("assemble-site: no docs/.vitepress/site-root; run prepare-docs.mjs first");
}

writeFileSync(join(dist, ".nojekyll"), "");
