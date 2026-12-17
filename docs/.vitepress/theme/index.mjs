import { h } from "vue";
import DefaultTheme, { VPButton } from "vitepress/theme";
import { enhanceAppWithTabs } from "vitepress-plugin-tabs/client";
import "@fontsource-variable/open-sans";
import "@fontsource-variable/open-sans/wght-italic.css";
import "@fortawesome/fontawesome-free/css/all.min.css";
import "./custom.css";
import StacCatalogLink from "./StacCatalogLink.vue";
import StacNavLink from "./StacNavLink.vue";
import VersionBanner from "./VersionBanner.vue";
import PageKicker from "./PageKicker.vue";
import ZenodoLink from "./ZenodoLink.vue";
import ZenodoNavLink from "./ZenodoNavLink.vue";
import ProcessGraph from "./ProcessGraph.vue";
import ModelFilter from "./ModelFilter.vue";
import SortableTable from "./SortableTable.vue";
import BenchmarkScatter from "./BenchmarkScatter.vue";
import BenchmarkBars from "./BenchmarkBars.vue";
import BenchmarkMap from "./BenchmarkMap.vue";
import BenchmarkSites from "./BenchmarkSites.vue";
import EmbeddingMap from "./EmbeddingMap.vue";
import CoverageMap from "./CoverageMap.vue";
import HomeMap from "./HomeMap.vue";
import MapBanner from "./MapBanner.vue";
import VersionSwitcher from "./VersionSwitcher.vue";
import TutorialFigure from "./TutorialFigure.vue";
import Card from "./Card.vue";
import CardGrid from "./CardGrid.vue";

// Also installs the components for the `::: tabs` blocks enabled in config.mjs,
// so a page can show e.g. the web-editor and Python variants of one example.
export default {
  extends: DefaultTheme,
  // doc-before renders above the page content, immediately above the h1
  // (the version banner, then the page's type);
  // home-hero-before puts the map behind the home page's hero (positioned in
  // .VPHome, so the slot's place does not matter); doc-top puts a strip behind
  // the top of the other pages. The footer (Footer.vue) has its own strip.
  Layout: () =>
    h(DefaultTheme.Layout, null, {
      "doc-before": () => [h(VersionBanner), h(PageKicker)],
      "home-hero-before": () => h(HomeMap),
      "doc-top": () => h(MapBanner),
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
    app.component("BenchmarkBars", BenchmarkBars);
    app.component("BenchmarkMap", BenchmarkMap);
    app.component("BenchmarkSites", BenchmarkSites);
    app.component("EmbeddingMap", EmbeddingMap);
    app.component("CoverageMap", CoverageMap);
    app.component("TutorialFigure", TutorialFigure);
    app.component("Card", Card);
    app.component("CardGrid", CardGrid);
    // Toolbar buttons in page templates (e.g. models/index.md.j2).
    app.component("VPButton", VPButton);
    // Every version is a separate build (config.mjs), and this build's router
    // only knows its own pages. Load a page of another version, or of the
    // site root, from the server instead.
    router.onBeforeRouteChange = (to) => {
      if (typeof window === "undefined") return;
      const url = new URL(to, window.location.href);
      if (url.origin !== window.location.origin) return;
      if (url.pathname.startsWith(siteData.value.base)) return;
      window.location.assign(url.href);
      return false;
    };
  },
};
