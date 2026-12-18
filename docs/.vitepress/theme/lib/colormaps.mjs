// Colour maps of the site's maps and charts: Crameri's Scientific colour maps
// (https://doi.org/10.5281/zenodo.1243862), perceptually uniform and readable
// with color-vision deficiencies. Stops are evenly spaced, sampled from
// cmcrameri 1.8; colors in between are interpolated.

// acton, the site's palette, dark to light: muted and without greens, so
// samples do not blend into vegetation. Its darkest 30 % are left out, so low
// values do not vanish on dark imagery. Charts take single colors from it in
// CSS (e.g. BenchmarkBars.vue).
export const ACTON = [
  "#665e8a", "#72628d", "#7e638e", "#8a648e", "#97658f", "#a56690", "#b46791",
  "#c26b94", "#cd749b", "#d381a6", "#d78eb1", "#db9bbc", "#dfa8c7", "#e2b5d1",
  "#e5c1db", "#e8cde4", "#ebd8ec", "#eee2f3", "#f0eafa",
];

// vik, diverging, for values with both signs (e.g. a carbon flux): blue
// below, brown above, near white in the middle. Its darkest 10 % at both
// ends are left out, for the same reason.
export const VIK = [
  "#243c5b", "#304f6e", "#3d6381", "#487493", "#5484a3", "#6996b1", "#85aac0",
  "#a2becf", "#bfd2de", "#dee8ee", "#f7f5f4", "#eee1db", "#e1cabf", "#d4b4a3",
  "#c89e89", "#bb876d", "#ad7459", "#9b654d", "#885542", "#724235", "#5d3028",
];

const toRgb = (hex) => [1, 3, 5].map((start) => parseInt(hex.slice(start, start + 2), 16));

// A colour map from its stops: `colors` as given, and `at(t)`, the [r, g, b]
// at position t (0 to 1, clamped), interpolated between the stops.
export function colormap(colors) {
  const rgb = colors.map(toRgb);
  return {
    colors,
    at(t) {
      const scaled = Math.min(Math.max(t, 0), 1) * (rgb.length - 1);
      const index = Math.min(Math.floor(scaled), rgb.length - 2);
      const fraction = scaled - index;
      const [a, b] = [rgb[index], rgb[index + 1]];
      return a.map((value, channel) => Math.round(value + (b[channel] - value) * fraction));
    },
  };
}
