// Template for config.js (gitignored).
// The Esri key is client-side by design: scoped to Basemaps only and
// restricted to the site's HTTP referrers.
window.VIEWER_CONFIG = {
  ESRI_API_KEY: "PASTE_YOUR_KEY_HERE",

  // Public base URL of the R2 bucket folder
  DATA_BASE: "https://pub-8482edc687634c34b8d7dcae8683aef2.r2.dev/corona1967",
  PMTILES: "corona1967.pmtiles",
  DISTRICTS: null,           // e.g. "districts.geojson"
  PLACES: "places.geojson",  // search and place labels

  // Esri World Imagery tile endpoint ("Today" layer)
  ESRI_IMAGERY: "https://ibasemaps-api.arcgis.com/arcgis/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
};
