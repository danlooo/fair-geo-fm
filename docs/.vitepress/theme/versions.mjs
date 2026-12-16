// The versions of the site, for VersionSwitcher.vue and VersionBanner.vue.
//
// Every version is its own VitePress build under <siteRoot><version>/, and a
// released version is never rebuilt. The list of versions therefore cannot be
// part of a build: scripts/assemble-site.mjs writes it to
// <siteRoot>versions.json on every deployment, and each page reads it at
// runtime, so a frozen release still lists the versions published after it.
import { computed, onMounted, ref } from "vue";
import { useData } from "vitepress";

export const isRelease = (name) => /^v\d+(?:\.\d+)*$/.test(name ?? "");

// { latest, versions } from versions.json, fetched once per page load. Stays
// null in `vitepress dev` and wherever the file is missing.
const index = ref(null);
let request;

function load(siteRoot) {
  request ??= fetch(`${siteRoot}versions.json`)
    .then((response) => (response.ok ? response.json() : null))
    .catch(() => null)
    .then((data) => {
      index.value = data;
    });
}

// The path of a page below its version folder, as the site serves it: folder
// pages keep their trailing slash, other pages are .html files (no clean URLs).
function route(relativePath) {
  if (relativePath === "index.md") return "";
  if (relativePath.endsWith("/index.md")) return relativePath.slice(0, -"index.md".length);
  return relativePath.replace(/\.md$/, ".html");
}

export function useVersions() {
  const { page, theme } = useData();
  const siteRoot = computed(() => theme.value.siteRoot);
  const version = computed(() => theme.value.version);
  onMounted(() => load(siteRoot.value));

  // Until versions.json is read, a release takes itself for the latest one.
  const latest = computed(
    () => index.value?.latest ?? (isRelease(version.value) ? version.value : ""),
  );
  const versions = computed(() => index.value?.versions ?? [version.value]);
  const pageUrl = (name) => `${siteRoot.value}${name}/${route(page.value.relativePath)}`;
  const homeUrl = (name) => `${siteRoot.value}${name}/`;

  // Open the current page in another version, or that version's home page
  // when the page does not exist there. A plain click only: modified clicks
  // keep their browser meaning.
  async function open(name, event) {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) {
      return;
    }
    event.preventDefault();
    const target = pageUrl(name);
    let found = false;
    try {
      found = (await fetch(target, { method: "HEAD" })).ok;
    } catch {
      // Offline or blocked: fall back to the home page.
    }
    window.location.assign(found ? `${target}${window.location.hash}` : homeUrl(name));
  }

  return { siteRoot, version, latest, versions, pageUrl, open };
}
