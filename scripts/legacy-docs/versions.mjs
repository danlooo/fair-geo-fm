// docs/.vitepress/theme/versions.mjs for the one-off freeze of the versions
// published by the former single build (see freeze.mjs). Same interface, but
// every version is a folder of that one build: the version is the first
// segment of the page's path, and the site root is the build's base.
import { computed, onMounted, ref } from "vue";
import { useData } from "vitepress";

export const isRelease = (name) => /^v\d+(?:\.\d+)*$/.test(name ?? "");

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

function route(relativePath) {
  if (relativePath === "index.md") return "";
  if (relativePath.endsWith("/index.md")) return relativePath.slice(0, -"index.md".length);
  return relativePath.replace(/\.md$/, ".html");
}

export function useVersions() {
  const { page, site, theme } = useData();
  const siteRoot = computed(() => site.value.base);
  const version = computed(() => page.value.relativePath.split("/")[0]);
  const rest = computed(() => page.value.relativePath.slice(version.value.length + 1));
  onMounted(() => load(siteRoot.value));

  // Until versions.json is read, the newest release of the frozen build.
  const latest = computed(
    () => index.value?.latest ?? theme.value.versioning?.latestVersion ?? "",
  );
  const versions = computed(() => index.value?.versions ?? [version.value]);
  const pageUrl = (name) => `${siteRoot.value}${name}/${route(rest.value)}`;
  const homeUrl = (name) => `${siteRoot.value}${name}/`;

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
