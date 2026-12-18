// The OpenStreetMap base layer of the site's Leaflet maps.
export const OSM_ATTRIBUTION =
  '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors';

// An OpenStreetMap tile layer; `options` add to or replace the defaults, e.g.
// `noWrap`, or the zoom range of an inset without attribution.
export function osmLayer(L, options = {}) {
  return L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: OSM_ATTRIBUTION,
    ...options,
  });
}
