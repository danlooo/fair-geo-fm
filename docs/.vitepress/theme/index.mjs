import { h } from "vue";
import DefaultTheme, { VPButton } from "vitepress/theme";
import { enhanceAppWithTabs } from "vitepress-plugin-tabs/client";
import "@fontsource-variable/open-sans";
import "@fontsource-variable/open-sans/wght-italic.css";
import "@fortawesome/fontawesome-free/css/all.min.css";
import "./styles/palette.css";
import "./styles/vitepress.css";
import "./styles/content.css";
import HomeMap from "./components/layout/HomeMap.vue";
import MapBanner from "./components/layout/MapBanner.vue";
import PageKicker from "./components/layout/PageKicker.vue";
import VersionBanner from "./components/layout/VersionBanner.vue";

// Components a page or the nav bar (config.mjs) uses as a plain tag, registered
// globally under their file name. components/layout/ holds the ones placed in
// the layout's slots below, and the footer that config.mjs swaps in.
const globalComponents = import.meta.glob("./components/{content,nav,maps,charts}/*.vue", {
  eager: true,
});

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
    for (const [path, module] of Object.entries(globalComponents)) {
      app.component(path.split("/").pop().replace(/\.vue$/, ""), module.default);
    }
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
