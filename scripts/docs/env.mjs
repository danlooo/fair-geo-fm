// Paths, the version being built, git helpers and small utilities shared by
// every module of scripts/prepare-docs.mjs.

import { execFileSync } from "node:child_process";
import { existsSync, readdirSync } from "node:fs";
import { join, relative, resolve } from "node:path";
import { isRelease } from "../../docs/.vitepress/theme/lib/release.mjs";

export const repoRoot = resolve(process.cwd());
export const docsRoot = join(repoRoot, "docs");
export const sourcesDir = join(docsRoot, "src");
// VitePress copies docs/public as-is below the version's base, so model and
// benchmark files end up next to their pages.
export const publicDir = join(docsRoot, "public");
export const siteRootDir = join(docsRoot, ".vitepress", "site-root");
// Site visuals and icons, tracked in the repository, copied to docs/public/.
export const assetsDir = join(docsRoot, "assets");

export function git(args) {
  return execFileSync("git", args, { cwd: repoRoot, encoding: "utf8" }).trim();
}

// Run one of the repository's Python scripts (scripts/<name>, PEP 723) with
// uv and return what it prints.
export function runScript(name, args = [], input = "") {
  return execFileSync("uv", ["run", "--quiet", join(repoRoot, "scripts", name), ...args], {
    cwd: repoRoot,
    input,
    encoding: "utf8",
    maxBuffer: 64 * 1024 * 1024,
    stdio: ["pipe", "pipe", "inherit"],
  });
}

// The newest release tag, or "" when the repository has none yet.
export function newestTag() {
  try {
    const tags = git(["tag", "--list", "v*", "--sort=version:refname"])
      .split("\n")
      .filter(Boolean);
    return tags.at(-1) ?? "";
  } catch {
    return "";
  }
}

export const isReleaseVersion = isRelease;

// The version being built: main, or a release tag.
export const siteVersion = process.env.DOCS_VERSION || "main";
if (siteVersion !== "main" && !isReleaseVersion(siteVersion)) {
  throw new Error(`prepare-docs: DOCS_VERSION must be main or a v* tag, not ${siteVersion}`);
}

export function warn(message) {
  console.warn(`prepare-docs: ${message}`);
}

export function hasRef(ref) {
  try {
    git(["rev-parse", "--verify", "--quiet", `${ref}^{commit}`]);
    return true;
  } catch {
    return false;
  }
}

// All files below dir, as paths relative to dir.
export function filesBelow(dir, base = dir) {
  if (!existsSync(dir)) return [];
  const files = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const full = join(dir, entry.name);
    if (entry.isDirectory()) {
      files.push(...filesBelow(full, base));
    } else if (entry.isFile()) {
      files.push(relative(base, full));
    }
  }
  return files;
}

export const HTML_ESCAPES = {
  "&": "&amp;",
  "<": "&lt;",
  ">": "&gt;",
  '"': "&quot;",
  "'": "&#39;",
};

export function escapeHtml(value) {
  return String(value).replace(
    /[&<>"']/g,
    (character) => HTML_ESCAPES[character],
  );
}

// Public origin of the documentation site. Every version is served under
// <siteBaseUrl>/<version>/.
export const siteBaseUrl = (
  process.env.DOCS_SITE_BASE_URL || "https://danlooo.github.io/fair-geo-fm"
).replace(/\/+$/, "");

export const repositoryUrl = "https://github.com/danlooo/fair-geo-fm";
