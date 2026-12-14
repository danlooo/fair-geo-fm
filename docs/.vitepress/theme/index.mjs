import { h } from "vue";
import DefaultTheme, { VPButton } from "vitepress/theme";
import VersionSwitcher from "@viteplus/versions/components/version-switcher.component.vue";
import { installVersionFallback } from "@viteplus/versions/fallback";
import { enhanceAppWithTabs } from "vitepress-plugin-tabs/client";
import "@fontsource-variable/open-sans";
import "@fontsource-variable/open-sans/wght-italic.css";
import "@fortawesome/fontawesome-free/css/all.min.css";
import "./custom.css";
import StacCatalogLink from "./StacCatalogLink.vue";
import StacNavLink from "./StacNavLink.vue";
import VersionBanner from "./VersionBanner.vue";
import ZenodoLink from "./ZenodoLink.vue";
import ZenodoNavLink from "./ZenodoNavLink.vue";
import ProcessGraph from "./ProcessGraph.vue";
import ModelFilter from "./ModelFilter.vue";
import SortableTable from "./SortableTable.vue";
import BenchmarkScatter from "./BenchmarkScatter.vue";
import BenchmarkMap from "./BenchmarkMap.vue";
import BenchmarkSites from "./BenchmarkSites.vue";
import EmbeddingMap from "./EmbeddingMap.vue";
import CoverageMap from "./CoverageMap.vue";
import HomeMap from "./HomeMap.vue";
import MapBanner from "./MapBanner.vue";

// Also installs the components for the `::: tabs` blocks enabled in config.mjs,
// so a page can show e.g. the web-editor and Python variants of one example.
export default {
  extends: DefaultTheme,
  // doc-before renders above the page content, immediately above the h1;
  // home-hero-before puts the map behind the home page's hero and a strip of
  // it below the cards, above the footer (both are positioned in .VPHome, so
  // the slot's place does not matter); doc-top and doc-bottom put a strip
  // behind the top and the end (above the footer) of the other pages.
  Layout: () =>
    h(DefaultTheme.Layout, null, {
      "doc-before": () => h(VersionBanner),
      "home-hero-before": () => [h(HomeMap), h(MapBanner, { bottom: true })],
      "doc-top": () => h(MapBanner),
      "doc-bottom": () => h(MapBanner, { bottom: true }),
    }),
  enhanceApp({ app, router, siteData }) {
    // throe error if a page has error
    if (import.meta.env.SSR) {
      app.config.throwUnhandledErrorInProduction = true;
    }
    app.use(enhanceAppWithTabs);
    app.component("StacCatalogLink", StacCatalogLink);
    app.component("StacNavLink", StacNavLink);
    app.component("ZenodoLink", ZenodoLink);
    app.component("ZenodoNavLink", ZenodoNavLink);
    app.component("VersionSwitcher", VersionSwitcher);
    app.component("ProcessGraph", ProcessGraph);
    app.component("ModelFilter", ModelFilter);
    app.component("SortableTable", SortableTable);
    app.component("BenchmarkScatter", BenchmarkScatter);
    app.component("BenchmarkMap", BenchmarkMap);
    app.component("BenchmarkSites", BenchmarkSites);
    app.component("EmbeddingMap", EmbeddingMap);
    app.component("CoverageMap", CoverageMap);
    // Toolbar buttons in page templates (e.g. models/index.md.j2).
    app.component("VPButton", VPButton);
    installVersionFallback(router, siteData);
  },
};
