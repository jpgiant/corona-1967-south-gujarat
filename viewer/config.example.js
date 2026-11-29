// Copy this file to config.js and paste your Esri API key below.
// config.js is listed in .gitignore, so the key never goes into git.
// (The key is still visible to visitors in the browser. That is normal for map keys:
//  it is protected by its referrer list and its Basemaps-only privilege.)
window.VIEWER_CONFIG = {
  ESRI_API_KEY: "PASTE_YOUR_KEY_HERE",

  // Where the 1967 tiles and extra layers live (Cloudflare R2 public URL)
  DATA_BASE: "https://pub-8482edc687634c34b8d7dcae8683aef2.r2.dev/corona1967",
  PMTILES: "corona1967.pmtiles",
  DISTRICTS: null,   // e.g. "districts.geojson" once the boundary licence is checked
  PLACES: "places.geojson",  // search + place-name labels

  // Esri World Imagery tile service (the "Today" side)
  ESRI_IMAGERY: "https://ibasemaps-api.arcgis.com/arcgis/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
};
