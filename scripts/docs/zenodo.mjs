// Zenodo records of the releases and the URLs of their STAC documents.

import { readFileSync } from "node:fs";
import { join } from "node:path";
import {
  isReleaseVersion,
  repoRoot,
  siteBaseUrl,
  siteVersion,
  warn,
} from "./env.mjs";
import { state } from "./state.mjs";

// URL a browser-based STAC client can fetch for a document of the generated
// STAC tree, addressed relative to its root. A released tag's documents live
// in its Zenodo record: the plain file route there sends no
// Access-Control-Allow-Origin header, so browser clients (STAC Browser) must
// use the API's /content route instead. The staging tree is served by GitHub
// Pages, which sends the header already.
export function stacDocumentUrl(version, relativePath) {
  const release = state.zenodoReleases.get(version);
  if (release?.apiFilesBase) {
    return `${release.apiFilesBase}/stac/${relativePath}/content`;
  }
  return `${siteBaseUrl}/main/stac/${relativePath}`;
}

// Released tags are archived on Zenodo as versions of one concept record, the
// top-level `doi` of CITATION.cff (read the same way as by
// scripts/project_citation.py).
export function citationConceptDoi() {
  const file = join(repoRoot, "CITATION.cff");
  const match = readFileSync(file, "utf8").match(/^doi:\s*["']?([^"'\s#]+)/m);
  if (!match) throw new Error(`${file}: no top-level doi (the Zenodo concept DOI)`);
  return match[1];
}
export const zenodoConceptDoi =
  process.env.DOCS_ZENODO_CONCEPT_DOI ||
  (process.env.DOCS_ZENODO_CONCEPT_ID
    ? `10.5281/zenodo.${process.env.DOCS_ZENODO_CONCEPT_ID}`
    : citationConceptDoi());
export const zenodoConceptId =
  process.env.DOCS_ZENODO_CONCEPT_ID || zenodoConceptDoi.split("zenodo.").pop();
export const zenodoApiUrl = (
  process.env.DOCS_ZENODO_API_URL || "https://zenodo.org/api"
).replace(/\/+$/, "");
export const zenodoSiteUrl = zenodoApiUrl.replace(/\/api$/, "");

// Tag -> public file base of its Zenodo version, e.g.
// v0.1.0 -> https://zenodo.org/records/24275708/files, plus the API file base
// used for CORS-enabled STAC links and that version's DOI for the model page
// header. ``all_versions=true`` is required: without it the search endpoint
// only returns the latest version of the concept record.
export async function searchZenodoReleases() {
  const releases = new Map();
  const query = `parent.id:${zenodoConceptId}`;
  const response = await fetch(
    `${zenodoApiUrl}/records?q=${encodeURIComponent(query)}` + "&size=25&all_versions=true",
    {
      headers: {
        Accept: "application/json",
        // Zenodo rejects requests without a descriptive User-Agent.
        "User-Agent": "fair-geo-fm-docs/1.0 (+https://danlooo.github.io/fair-geo-fm/)",
      },
      signal: AbortSignal.timeout(10000),
    },
  );
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const body = await response.json();
  for (const hit of body?.hits?.hits ?? []) {
    const version = hit?.metadata?.version;
    if (typeof version === "string" && version) {
      releases.set(version, {
        filesBase: `${zenodoSiteUrl}/records/${hit.id}/files`,
        // Same files, but the API route sends CORS headers, so browser-based
        // readers can fetch STAC documents from it; see stacDocumentUrl.
        apiFilesBase: `${zenodoApiUrl}/records/${hit.id}/files`,
        recordUrl: `${zenodoSiteUrl}/records/${hit.id}`,
        doi: typeof hit.doi === "string" ? hit.doi : "",
      });
    }
  }
  return releases;
}

// The releases' Zenodo records. main only links the newest release's DOI, so
// a failed lookup degrades to the concept DOI there. A release is frozen once
// built, so its build waits up to DOCS_ZENODO_WAIT seconds for its own record
// (a just-published record takes a while to become searchable) and then fails.
export async function fetchZenodoReleases() {
  const strict =
    isReleaseVersion(siteVersion) && process.env.DOCS_ALLOW_MISSING_RECORD !== "1";
  const deadline = Date.now() + Number(process.env.DOCS_ZENODO_WAIT || 0) * 1000;
  for (;;) {
    let problem;
    try {
      const releases = await searchZenodoReleases();
      if (!isReleaseVersion(siteVersion) || releases.has(siteVersion)) {
        console.log(`prepare-docs: resolved ${releases.size} Zenodo release(s)`);
        return releases;
      }
      problem = `no Zenodo record for ${siteVersion}`;
      if (!strict) {
        warn(`${problem}; its pages link to the staging files and the concept DOI`);
        return releases;
      }
    } catch (error) {
      problem = `could not resolve Zenodo releases (${error.message})`;
      if (!strict) {
        warn(`${problem}; the pages link to the staging files and the concept DOI`);
        return new Map();
      }
    }
    if (Date.now() >= deadline) {
      throw new Error(
        `prepare-docs: ${problem}. A release links its record for good, so it is ` +
          "built after the record is published (DOCS_ALLOW_MISSING_RECORD=1 previews it without).",
      );
    }
    warn(`${problem}; retrying in 30 s`);
    await new Promise((done) => setTimeout(done, 30000));
  }
}

// The variables a model README template can use, mirroring the ones in
// scripts/process_graphs.py. A release links its immutable Zenodo files; main
// links the staging files under /main. The documentation page itself is
// always versioned. ``release_version`` / ``release_url`` / ``doi`` describe
// the release the page advertises: a release links itself, main the newest
// release, the one the site root redirects to. Only a release has a DOI, so
// ``doi`` stays empty on main and the template omits that link.
// External STAC browser. Its /external/ route takes the target URL without the
// scheme, e.g. /external/danlooo.github.io/fair-geo-fm/main/stac/...; wrapping
// the Item lets readers browse it instead of downloading raw JSON.
export const stacBrowserBase = "https://browser.moregeo.it/external/";

export function stacBrowserUrl(url) {
  return `${stacBrowserBase}${url.replace(/^https?:\/\//, "")}`;
}
