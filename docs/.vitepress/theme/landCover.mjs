// The land-cover classes of home-map.svg (scripts/build-home-map.py), shared
// by HomeMap.vue and MapBanner.vue, with their colors (landCover.css).
import svg from "./home-map.svg?raw";
import "./landCover.css";

export const labels = {
  water: "Water",
  beach: "Beach",
  grass: "Grassland",
  meadow: "Meadow",
  field: "Cropland",
  wood: "Forest",
  city: "City",
  rock: "Rock",
};

// The map, cropped to `height` px of its 1440 x 640 viewBox from `top` down.
export function mapSvg(top, height) {
  return svg
    .replace(/viewBox="[^"]*"/, `viewBox="0 ${top} 1440 ${height}"`)
    .replace(/preserveAspectRatio="[^"]*"/, 'preserveAspectRatio="xMidYMid slice"');
}

// Classes on the map's wrapper: `is-<class>` colors a class, `has-active`
// turns the water grey (landCover.css).
export function activeClasses(active) {
  return [
    ...active.map((landCover) => `is-${landCover}`),
    active.length > 0 ? "has-active" : "",
  ];
}
