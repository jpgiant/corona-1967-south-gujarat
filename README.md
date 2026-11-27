# South Gujarat 1967: declassified CORONA imagery, georeferenced and served on the web

Declassified **CORONA KH-4 (1967)** satellite photographs of South Gujarat, Daman and Dadra & Nagar Haveli,
georeferenced, tone-balanced, mosaicked and published as a cloud-native tile archive for a web map
that swipes between 1967 and today.

**Live viewer:** _coming soon_

## What this repository shows

| Stage | Tools | Output |
|---|---|---|
| Georeferencing (24 film plates, 16-53 GCPs each, 3rd-order polynomial) | ArcGIS Pro, then re-applied in GDAL | Rectified plates, RMSE 3.6-12.9 m per plate |
| Rectify + trim to the reliable area | GDAL (`gdalwarp -order 3`), NumPy | Lossless Cloud Optimized GeoTIFFs + footprints |
| Tone balancing + mosaic | Wallis filter, VRT, stacking by RMSE | Seamless ~2.2 m mosaic |
| Clip to study area | OGR geometry (UTM 43N), cutline | Web layers for 7 districts |
| Web tiles | GDAL MBTiles, `pmtiles` | Single-file PMTiles archive (zoom 8-16, WebP) |
| Hosting | Cloudflare R2 + Pages, MapLibre GL JS | Serverless map, HTTP range requests |

Details, settings and concepts: [`pipeline/README.md`](pipeline/README.md).

## Layout

```
pipeline/   Python + GDAL pipeline: ArcGIS exports -> COGs -> mosaic -> PMTiles
viewer/     MapLibre swipe viewer (Cloudflare Pages)   [in progress]
```

Raster data is not stored in this repository (several GB). Tiles are served from Cloudflare R2.

## Data and credits

- CORONA imagery: U.S. Geological Survey, EarthExplorer (Declassified Satellite Imagery 1). Public domain.
- District boundaries: geoBoundaries (gbOpen), see its licence.
- Present-day imagery in the viewer: Esri World Imagery, streamed under Esri's terms, with attribution.

## Licence

Code: MIT (see `LICENSE`).
