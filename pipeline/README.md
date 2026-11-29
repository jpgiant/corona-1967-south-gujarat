# South Gujarat Corona 1967: georeference -> COG -> mosaic -> PMTiles

Turns the ArcGIS Pro exports in `../export_tif` into web-ready layers:

| Output (in `../web_out`) | What it is |
|---|---|
| `plates/<name>.tif` | one rectified, lossless Cloud Optimized GeoTIFF per plate (provenance, per-plate toggling) |
| `footprints/*.geojson`, `footprints.geojson` | outline of each plate with plate name, USGS entity ID, scan part, RMSE |
| `mosaic.vrt` / `mosaic_cog.tif` | one seamless, histogram-matched mosaic (JPEG COG with transparency mask) |
| `aoi/*.geojson`, `mosaic_aoi.vrt`, `footprints_aoi.geojson` | study-area outline, district polygons, mosaic clipped to the study area (step 3b) |
| `corona1967.pmtiles` | the mosaic (clipped to the study area when `[aoi] enabled`) as a single tile archive for MapLibre, zoom 8–16 |
| `inventory.csv`, `size_estimate.json`, `size_report.json` | audit + sizes vs the R2 10 GB free tier |

Nothing in `export_tif`, the `.gdb` or the `.aprx` is modified.

## Setup (once, Windows)

```bat
conda env create -f environment.yml
conda activate corona
```

## Run

```bat
cd pipeline
run_all.bat
```
or step by step: `python scripts\01_inventory.py`, then `02_rectify.py`, `03_mosaic.py`, `03b_clip_aoi.py`, `04_tiles.py`, `05_places.py`.
Step 2 is resumable: finished plates are skipped. Settings are in `config/config.toml`;
which files are used (and their USGS IDs) is in `config/plates.csv` (set `include` to 0 to drop one).

Memory: GDAL's cache is capped at 2 GB and each warp uses a 1 GB buffer; 16 GB RAM is sufficient.
Disk: allow ~10 GB free for `web_out` (temp files are deleted per plate).

## Step 3b: clip to the study area

The plates follow the film strips, so they spill into Bharuch, Narmada and Maharashtra.
Step 3b cuts the *web* layers to Surat, Tapi, Valsad, Navsari, The Dangs, Daman and Dadra & Nagar Haveli.
Plate COGs and `mosaic_cog.tif` keep full coverage.

1. District boundaries: Survey of India district polygons (shapefile). Path and name field are set in
   `config.toml` `[aoi]`; other datasets work if their spellings are added to `[aoi.aliases]`.
2. `python scripts\03b_clip_aoi.py --check` builds only the outline (`web_out\aoi\aoi_wgs84.geojson`) for inspection in a GIS.
3. `python scripts\03b_clip_aoi.py`, then `python scripts\04_tiles.py`.

Rule: other districts' land is removed except a `land_buffer_m` strip along the border; sea within
`sea_buffer_m` of the AOI is kept, because the 1967 coast and estuaries differ from today's boundaries.

## Step 5: place names (search + labels)

`python scripts\05_places.py` downloads named places from OpenStreetMap (Overpass API) once,
keeps those inside `web_out/aoi/aoi_wgs84.geojson`, and writes `web_out/places.geojson`
(`name`, `place`, optional `name_local`). The raw download is cached in `web_out/osm_places_raw.json`;
use `--refresh` to download again. Data © OpenStreetMap contributors (ODbL).

## Why step 2 exists: the exports are not rectified yet

ArcGIS Pro's Georeference "Save" does not resample pixels. It writes the transformation
(the GCPs + a 3rd-order polynomial) into `<file>.tif.aux.xml`, and Pro applies it on the fly.
CopyRaster copied pixels and that side file as they were. GDAL, QGIS and every web tool ignore
the ESRI block, so to them the plates sit at their old positions (`one_a/c/d` even sit near 0,0).

`corona/esri_xform.py` reads that block, converts the GCPs back to pixel coordinates and passes
them to `gdalwarp -order 3`. Same points, same model, so the result matches the placement in Pro.
It also computes the RMSE of each fit.

The polynomial is only trustworthy inside the area the GCPs surround, so each plate is clipped
to the GCP outline plus `gcp_margin_m` (1 km). `inventory.csv` column `gcp_coverage` shows how much
of each plate is kept; more GCPs near the edges of low-coverage plates keep more of them.

## Concepts

- **GeoTIFF / world file / .aux.xml**: a GeoTIFF stores pixels plus where they sit on Earth.
  `.tfw` (world file) is a 6-number affine placement. `.aux.xml` is a side file for extra metadata;
  ESRI puts its georeferencing transform there, other software doesn't read it.
- **GCP (ground control point)**: a pixel location paired with its true map coordinate.
  A polynomial fitted through many GCPs bends the image into place. **RMSE** is the typical
  distance (metres) between where the fit places each GCP and its digitised position.
- **Polynomial order**: 1st order = shift/rotate/scale/shear (straight lines stay straight);
  3rd order can also bend, which Corona's panoramic camera needs, but it swings wildly outside the GCPs.
- **COG (Cloud Optimized GeoTIFF)**: a normal GeoTIFF with internal tiles and overviews laid out so
  a browser or server can fetch just the bytes for one area/zoom over HTTP range requests.
- **Overviews**: pre-computed lower-resolution copies (1/2, 1/4, ...) inside the file so zoomed-out
  views don't read every full-resolution pixel.
- **VRT**: a small XML file that describes a virtual raster made of other files (with offsets,
  lookup tables, nodata). No pixels are copied; GDAL assembles them on read. `mosaic.vrt` is the mosaic recipe.
- **Histogram matching**: each plate was scanned/developed differently, so the same field looks
  lighter on one plate than the next. Matching maps each plate's grey values so its brightness
  distribution matches a reference (here the average of all plates); `hist_strength` softens it.
- **Wallis filter (local tone balancing)**: brightness drifts *inside* a Corona plate (development,
  lens fall-off, haze, sea vs land), so one lookup table per plate leaves visible seams. The Wallis
  filter rescales every pixel so its neighbourhood (`tone_radius_m`) gets the same mean and contrast
  everywhere. It is the default (`tone_method = "wallis"`); toned copies go to `web_out/toned`.
- **Seamlines / stack order**: where plates overlap, one must win. Plates with the lowest RMSE are
  drawn on top, so seams follow the edges of the better-fitted plates.
- **Zoom levels and resolution**: web maps use a pyramid of 256 px tiles. At zoom z the whole world
  is 2^z tiles wide; zoom 16 = 2.39 m per pixel in Web Mercator units (about 2.2 m on the ground at
  21° N, since Mercator stretches by 1/cos(latitude)). The plates are about 2.5 m, so zoom 16 is the
  sensible maximum; each lower zoom halves the detail and quarters the tile count.
- **MBTiles vs PMTiles**: both hold a whole tile pyramid in one file. MBTiles is a SQLite database
  (needs a tile server). PMTiles is a single file with an index that a browser reads directly from
  static storage like Cloudflare R2 using range requests; no server needed. GDAL writes MBTiles,
  which are then converted.
- **WebP vs JPEG tiles**: both lossy and small; WebP also keeps transparency, so areas outside the
  footprints stay see-through instead of black.
- **EPSG:3857 (Web Mercator)**: the projection all web maps tile in. Fine for display; for areas and
  distances, reproject to UTM 43N (EPSG:32643).
