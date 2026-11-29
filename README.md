# South Gujarat 1967: declassified CORONA imagery, georeferenced and served on the web

Declassified **CORONA KH-4A (1967)** spy-satellite film of South Gujarat, Daman and Dadra & Nagar Haveli,
georeferenced from 852 ground control points, tone-balanced, mosaicked at ~2.7 m and served as a single
cloud-native tile archive. A browser-only swipe viewer compares it with present-day imagery.

**Live:** https://southgujarat1967.pages.dev

![Surat in 1967 (left, CORONA) and today (right, Esri World Imagery)](docs/viewer-surat.png)

_Surat: the compact 1967 city on the Tapi (left) against today's built-up spread (right)._

|                |                                                                                               |
| -------------- | --------------------------------------------------------------------------------------------- |
| Source film    | 24 scanned plates, USGS mission DS1041 (strips DA172–DA181), 5.2 GB as exported               |
| Georeferencing | 852 GCPs (22–61 per plate), 3rd-order polynomial, **median RMSE 6.3 m** (3.6–10.2 m)          |
| Study area     | 7 districts / UTs, 14,956 km² (18,326 km² incl. coast and border buffer)                      |
| Web product    | 1 PMTiles file, 72,225 WebP tiles, zoom 8–16, **1.07 GB**                                     |
| Serving        | Static files only: Cloudflare R2 (tiles) + Cloudflare Pages (app). No tile server, no backend |
| Running cost   | **$0** (all within free tiers)                                                                |

---

## Contents

1. [Architecture](#1-architecture)
2. [Data sources and licences](#2-data-sources-and-licences)
3. [Coordinate reference systems](#3-coordinate-reference-systems)
4. [Pipeline, step by step](#4-pipeline-step-by-step)
5. [Evaluation: georeferencing accuracy](#5-evaluation-georeferencing-accuracy)
6. [Evaluation: tiles, size and cost](#6-evaluation-tiles-size-and-cost)
7. [Web viewer](#7-web-viewer)
8. [Security model](#8-security-model)
9. [Engineering decisions](#9-engineering-decisions)
10. [Pitfalls found along the way](#10-pitfalls-found-along-the-way)
11. [Limitations and future work](#11-limitations-and-future-work)
12. [How it runs](#12-how-it-runs)
13. [Repository layout](#13-repository-layout)
14. [Glossary](#14-glossary)

---

## 1. Architecture

### Build time

```mermaid
flowchart LR
    subgraph SRC["Sources"]
        USGS["USGS EarthExplorer<br/>CORONA scans"]
        SOI["Survey of India<br/>district boundaries"]
        OSM["OpenStreetMap<br/>(Overpass API)"]
    end

    subgraph PRO["ArcGIS Pro (manual)"]
        GCP["Georeference<br/>852 GCPs, poly-3"]
        EXP["Export GeoTIFF<br/>+ .aux.xml"]
    end

    subgraph PIPE["pipeline/ (Python + GDAL)"]
        S1["01 inventory<br/>audit + size estimate"]
        S2["02 rectify<br/>re-apply GCPs, trim, COG"]
        S3["03 mosaic<br/>Wallis tone + stack by RMSE"]
        S3b["03b clip<br/>AOI cutline (UTM 43N)"]
        S4["04 tiles<br/>MBTiles → PMTiles"]
        S5["05 places<br/>gazetteer"]
    end

    USGS --> GCP --> EXP --> S1 --> S2 --> S3 --> S3b --> S4
    SOI --> S3b
    OSM --> S5
    S3b --> S5

    S4 -->|"corona1967.pmtiles<br/>1.07 GB"| R2[("Cloudflare R2<br/>eo-portfolio")]
    S5 -->|"places.geojson"| R2
    S3b -->|"districts.geojson"| R2
```

### Run time (in the visitor's browser)

```mermaid
sequenceDiagram
    autonumber
    participant B as Browser (MapLibre GL JS)
    participant P as Cloudflare Pages
    participant R as Cloudflare R2
    participant E as Esri World Imagery

    B->>P: GET index.html, app.js, config.js
    B->>R: GET corona1967.pmtiles  Range: bytes=0-16383
    R-->>B: 206 Partial Content (header + root directory)
    loop every visible 1967 tile
        B->>R: GET corona1967.pmtiles  Range: bytes=a-b
        R-->>B: 206 one WebP tile (~15 KB)
    end
    B->>R: GET places.geojson, districts.geojson
    loop every visible "today" tile
        B->>E: GET /tile/{z}/{y}/{x}?token=…  (Referer checked)
        E-->>B: 200 JPEG tile
    end
```

The key idea: a **PMTiles** archive has an internal index, so the browser can fetch any single tile with an
HTTP **range request** against a plain file in object storage. There is no tile server to run, scale or pay for.

---

## 2. Data sources and licences

| Layer               | Source                                                                        | Licence / terms                                                                    | How it is used                                                                       |
| ------------------- | ----------------------------------------------------------------------------- | ---------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------ |
| 1967 imagery        | USGS EarthExplorer, Declassified Satellite Imagery 1 (CORONA), mission DS1041 | Public domain (US Government)                                                      | Georeferenced, tiled, hosted on R2. Credit: U.S. Geological Survey                   |
| Present-day imagery | Esri World Imagery (Maxar, Earthstar Geographics, GIS User Community)         | Esri Location Platform terms, free tier                                            | **Streamed only**, never downloaded or re-hosted. Credit "Powered by Esri" + sources |
| District boundaries | Survey of India, Administrative Boundary Database (ABDB)                      | SoI Geospatial Data Guidelines allow digital display; redistribution terms unclear | AOI cutline (build time) and **display-only** outline layer; no download offered     |
| Place names         | OpenStreetMap (`place=*` nodes)                                               | ODbL                                                                               | Search + labels. Credit: © OpenStreetMap contributors                                |

---

## 3. Coordinate reference systems

Every dataset is used in the CRS that suits the operation, and converted only at the edges.

| Data / operation                             | CRS                                               | Why                                                                                    |
| -------------------------------------------- | ------------------------------------------------- | -------------------------------------------------------------------------------------- |
| ArcGIS GCPs, rectified plates, mosaic, tiles | **EPSG:3857** Web Mercator                        | The tile grid of every web map; avoids a second resampling at tile time                |
| Buffers, areas, hole filling (step 3b)       | **EPSG:32643** UTM 43N                            | Metric and locally conformal; 3857 overstates distances by 1/cos(φ) ≈ 7.5 % at 21.3° N |
| SoI boundaries as delivered                  | Lambert Conformal Conic on WGS 84 (with M values) | Transformed on read; M dropped (`FlattenTo2D`)                                         |
| GeoJSON for the web                          | **EPSG:4326** (RFC 7946, 6 decimals ≈ 0.1 m)      | Required by the GeoJSON spec and by MapLibre                                           |
| What the visitor sees                        | EPSG:3857                                         | MapLibre renders 3857; lon/lat in the URL hash                                         |

Ground pixel size vs nominal Web Mercator pixel size: zoom 16 = 2.39 m (3857 units) = **2.22 m on the ground** at 21.3° N.

---

## 4. Pipeline, step by step

Run with `pipeline\run_all.bat` or each script on its own. All settings live in
[`pipeline/config/config.toml`](pipeline/config/config.toml); the plate list and USGS IDs in
[`pipeline/config/plates.csv`](pipeline/config/plates.csv). Inputs are never modified.

### Step 0: Georeferencing in ArcGIS Pro (manual)

Each plate was georeferenced against present-day imagery with 22–61 GCPs on stable features
(road junctions, temples, field corners, rail crossings) and a **3rd-order polynomial**. Coastline and creek
points were deliberately avoided: the shoreline has moved since 1967.

CORONA's panoramic camera produces a cylindrical, scan-dependent distortion that an affine (1st-order) fit cannot
model; a 3rd-order polynomial can bend the image, at the cost of being unstable outside the GCP hull (see step 2).

### Step 1: `01_inventory.py` (audit)

Reads every export and its ESRI side file and records size, block layout, nodata, GCP count, polynomial order,
RMSE, GCP coverage and the expected z16 tile count. Output: `inventory.csv`, `size_estimate.json`.

Finding that shaped the whole pipeline: **the exported pixels were not rectified.** ArcGIS Pro's Georeference
_Save_ stores the transform in `<file>.tif.aux.xml` and applies it on the fly. GDAL, QGIS and all web tools
ignore that block, so outside ArcGIS the plates sat at their raw positions (three of them near 0,0).

### Step 2: `02_rectify.py` (re-apply the GCPs in GDAL)

```
.aux.xml  ──parse──►  affine steps + GCPs  ──invert──►  GCPs in pixel space
          ──gdalwarp -order 3 -r cubic──►  rectified plate (EPSG:3857)
          ──trim to GCP hull + 1 km, minus 60 m collar──►  lossless COG + footprint
```

- `corona/esri_xform.py` parses ESRI's `CompositeXform`, undoes the preceding affine steps, and hands the same
  GCPs to `gdalwarp` with the same polynomial order, so the result matches what ArcGIS displays.
- The RMSE is recomputed independently (least squares on **normalised** coordinates; raw 3857 values cubed are
  ~10²⁰ and wreck the conditioning).
- The polynomial is only trusted inside the convex hull of the GCPs plus `gcp_margin_m` (1 km).
- Output per plate: DEFLATE COG with overviews (archive quality) and a footprint polygon with plate, USGS
  entity ID, scan part and RMSE.

### Step 3: `03_mosaic.py` (tone balancing and mosaic)

Film plates differ in exposure and development, and brightness also drifts _inside_ a plate (lens fall-off,
haze, land vs sea). A single histogram match per plate leaves seams, so the default is a **Wallis filter**
(`corona/tone.py`), which normalises every neighbourhood to a common mean and contrast:

$$
v' = (v - \mu_{local}) \cdot \min\!\left(\frac{\sigma_{target}}{\sigma_{local}},\; g_{max}\right) + \mu_{target}
$$

| Parameter                  | Value    | Effect                                                 |
| -------------------------- | -------- | ------------------------------------------------------ |
| `tone_radius_m`            | 3000 m   | Neighbourhood size (Gaussian); smaller = flatter       |
| `tone_target_mean` / `_sd` | 128 / 52 | Common brightness and contrast                         |
| `tone_max_gain`            | 2.0      | Stops calm sea being stretched into noise              |
| `tone_strength`            | 0.85     | Blend with the original to keep some natural variation |

Local statistics are computed on a coarse preview and interpolated back in row strips, so memory stays bounded.
Plates are stacked **lowest RMSE on top**, so where they overlap the better-fitted plate wins and seamlines follow
its edges. Output: `mosaic.vrt` (virtual, instant) and `mosaic_cog.tif`.

### Step 3b: `03b_clip_aoi.py` (clip to the study area)

The film strips spill into Bharuch, Narmada and Maharashtra. The web layers are cut to 7 units with an
explicit, reproducible rule (all in UTM 43N):

$$
\text{keep} = \text{buffer}(\text{AOI},\,10\,\text{km}) \;-\; \Big(\text{buffer}\big(\textstyle\bigcup \text{other districts},\,50\,\text{m}\big) - \text{buffer}(\text{AOI},\,2\,\text{km})\Big)
$$

In words: keep the 7 districts, a 2 km strip of neighbouring land, and sea/estuary up to 10 km out (the 1967
coastline differs from today's boundaries). Then simplify (25 m), drop detached slivers (< 1 km²) and fill
small holes (< 25 km²) where neighbouring land pokes in.

| Result                                 | Value      |
| -------------------------------------- | ---------- |
| Districts read that touch the mosaic   | 20         |
| AOI (7 units)                          | 14,956 km² |
| Final cutline                          | 18,326 km² |
| Detached pieces removed / holes filled | 1 / 1      |
| Plates intersecting the AOI            | 24 of 24   |

The cutline is applied lazily through a VRT (`gdal.Warp(format="VRT", cutline=…, targetAlignedPixels=True)`),
so no clipped copy of the 2 GB mosaic is written. `--check` builds only the outline for visual QA.

### Step 4: `04_tiles.py` (tile pyramid)

`gdal.Translate(format="MBTILES", TILE_FORMAT=WEBP, QUALITY=85)` writes zoom 16, `BuildOverviews("AVERAGE")`
builds zooms 15→8, and the `pmtiles` library converts MBTiles → **PMTiles**. WebP keeps the alpha band, so areas
outside the cutline are transparent instead of black.

### Step 5: `05_places.py` (gazetteer)

One Overpass query for `node["place"~"city|town|village|suburb|neighbourhood|quarter|hamlet|locality"]["name"]`
inside the AOI's bounding box, then a point-in-polygon test against the exact cutline. The raw response is cached,
so the output is reproducible and the public Overpass server is queried once.

| Place type               | Count   |
| ------------------------ | ------- |
| city                     | 7       |
| town                     | 25      |
| village                  | 227     |
| suburb                   | 15      |
| hamlet                   | 20      |
| locality / neighbourhood | 18      |
| **total**                | **312** |

---

## 5. Evaluation: georeferencing accuracy

RMSE is the root-mean-square distance between where the polynomial puts each GCP and where it was clicked,
converted to **ground metres**. GCP coverage is the share of the plate's data inside the GCP hull (the part that is kept).

```mermaid
xychart-beta
    title "RMSE per plate (ground metres)"
    x-axis ["172a","172b","172c","172d","1a","1b","1c","1d","2a","2b","2c","3b","3c","3d","4a","4b","4c","5a","5b","6b","6c","7b","180b","181b"]
    y-axis "RMSE (m)" 0 --> 12
    bar [8.6,6.2,7.4,8.4,5.2,6.4,9.5,5.3,6.0,6.1,6.8,5.9,5.7,3.6,4.5,5.6,7.3,5.7,7.4,6.0,10.2,8.9,6.9,9.9]
```

<details>
<summary>Per-plate table (24 plates)</summary>

| Plate   | USGS entity      | GCPs | RMSE (m) | Max residual (m) | GCP coverage | Pixel (m, 3857) |
| ------- | ---------------- | ---: | -------: | ---------------: | -----------: | --------------: |
| DA172_a | DS1041-1083DA172 |   24 |      8.6 |             16.6 |         86 % |            3.22 |
| DA172_b | DS1041-1083DA172 |   32 |      6.2 |             11.8 |         78 % |            2.66 |
| DA172_c | DS1041-1083DA172 |   34 |      7.4 |             13.5 |         87 % |            2.68 |
| DA172_d | DS1041-1083DA172 |   38 |      8.4 |             14.2 |         83 % |            3.04 |
| one_a   | DS1041-1083DA173 |   26 |      5.2 |             12.1 |         48 % |            2.87 |
| one_b   | DS1041-1083DA173 |   42 |      6.4 |             11.6 |         81 % |            3.57 |
| one_c   | DS1041-1083DA173 |   31 |      9.5 |             16.4 |         85 % |            2.68 |
| one_d   | DS1041-1083DA173 |   29 |      5.3 |             12.7 |         94 % |            2.88 |
| two_a   | DS1041-1083DA174 |   37 |      6.0 |             14.3 |         63 % |            2.97 |
| two_b   | DS1041-1083DA174 |   46 |      6.1 |             13.5 |         82 % |            2.71 |
| two_c   | DS1041-1083DA174 |   33 |      6.8 |             12.0 |         82 % |            2.65 |
| three_b | DS1041-1083DA175 |   32 |      5.9 |             11.1 |         83 % |            2.65 |
| three_c | DS1041-1083DA175 |   41 |      5.7 |             13.6 |         80 % |            2.68 |
| three_d | DS1041-1083DA175 |   22 |      3.6 |              7.4 |         28 % |            2.83 |
| four_a  | DS1041-1083DA176 |   26 |      4.5 |             11.3 |         21 % |            2.82 |
| four_b  | DS1041-1083DA176 |   44 |      5.6 |             11.2 |         72 % |            2.68 |
| four_c  | DS1041-1083DA176 |   31 |      7.3 |             18.1 |         82 % |            2.63 |
| five_a  | DS1041-1083DA177 |   61 |      5.7 |             11.0 |         68 % |            2.67 |
| five_b  | DS1041-1083DA177 |   31 |      7.4 |             13.7 |         81 % |            2.67 |
| six_b   | DS1041-1083DA178 |   44 |      6.0 |             14.4 |         72 % |            2.66 |
| six_c   | DS1041-1083DA178 |   28 |     10.2 |             16.9 |         80 % |            2.68 |
| seven_b | DS1041-1083DA179 |   53 |      8.9 |             18.1 |         80 % |            2.66 |
| DA180_b | DS1041-1083DA180 |   34 |      6.9 |             13.6 |         83 % |            2.69 |
| DA181_b | DS1041-1083DA181 |   33 |      9.9 |             18.6 |         85 % |            2.72 |

</details>

| Summary                        | Value                             |
| ------------------------------ | --------------------------------- |
| GCPs total / per plate         | 852 / 22–61 (median 33)           |
| RMSE min / median / mean / max | 3.6 / 6.3 / 6.8 / 10.2 m          |
| RMSE in pixels (at ~2.7 m)     | ≈ 1.3–3.8 px, median ≈ 2.3 px     |
| Max single residual            | 18.6 m                            |
| Rectified pixel size           | 2.63–3.57 m (3857), median 2.68 m |

**Cross-check against ArcGIS Pro.** For one plate, Pro reports a forward RMS of 4.945 in map units (3857).
Scaled to the ground (× cos 21.3°) that is **4.6 m**, identical to the pipeline's independent recomputation.
This confirms the `.aux.xml` parser and the pixel-space GCP inversion.

**Reading the numbers.** A median error of about 2 pixels is good for CORONA: the film is 60 years old,
the camera is panoramic, and many 1967 features (field edges, tracks) no longer exist to match. Low RMSE on a plate
with low coverage (`four_a`, `three_d`) means a good fit over a _small_ area, not a better plate: those plates are
trimmed hard because the polynomial is not trusted outside the GCPs.

---

## 6. Evaluation: tiles, size and cost

### Tile pyramid

|      Zoom |      Tiles |          MB | Ground pixel at 21.3° N |
| --------: | ---------: | ----------: | ----------------------: |
|         8 |          4 |         0.0 |                   569 m |
|         9 |          9 |         0.1 |                   285 m |
|        10 |         24 |         0.2 |                   142 m |
|        11 |         76 |         0.9 |                    71 m |
|        12 |        264 |         3.6 |                    36 m |
|        13 |        947 |        14.3 |                    18 m |
|        14 |      3,541 |        57.5 |                   8.9 m |
|        15 |     13,678 |       197.4 |                   4.4 m |
|        16 |     53,682 |       794.7 |               **2.2 m** |
| **total** | **72,225** | **1,068.7** |        avg 14.8 KB/tile |

```mermaid
xychart-beta
    title "Archive size by zoom level (MB)"
    x-axis [z8, z9, z10, z11, z12, z13, z14, z15, z16]
    y-axis "MB" 0 --> 850
    bar [0.0, 0.1, 0.2, 0.9, 3.6, 14.3, 57.5, 197.4, 794.7]
```

Each zoom has ~4× the tiles of the one above, so **z16 alone is 74 % of the archive**. Stopping at z16 is
deliberate: the source pixel is ~2.7 m, z16 is 2.2 m, and z17 (1.1 m) would quadruple the size with no new detail.
MapLibre over-zooms z16 tiles for closer views.

### Effect of clipping to the study area

|              | Full strips | Clipped to AOI | Change |
| ------------ | ----------: | -------------: | -----: |
| Tiles        |     115,204 |         72,225 |  −37 % |
| PMTiles size |     1.54 GB |        1.07 GB |  −31 % |

### Estimate vs actual

|               |                  Step-1 estimate | Actual (full strips) |
| ------------- | -------------------------------: | -------------------: |
| Tiles         |                          111,659 |       115,204 (+3 %) |
| Avg tile size | 12 KB (from a 3-plate test, q75) |        14.8 KB (q85) |

The tile count was predicted within 3 % from footprints alone; the size gap comes from raising WebP quality from 75 to 85.

### Storage and running cost

| Item                             | Size / usage                          | Free tier                                | Cost |
| -------------------------------- | ------------------------------------- | ---------------------------------------- | ---- |
| R2 storage (PMTiles + 3 GeoJSON) | ~1.1 GB                               | 10 GB / month                            | $0   |
| R2 reads (Class B)               | ~15 range requests per screen         | 10 M / month                             | $0   |
| R2 egress                        | any                                   | free (no egress fees)                    | $0   |
| Cloudflare Pages                 | 6 static files                        | unlimited static requests                | $0   |
| Esri basemap tiles               | ~10–20 per screen                     | Location Platform free monthly allowance | $0   |
| Kept local only                  | plate COGs 4.8 GB, mosaic COG 1.95 GB |                                          |      |

---

## 7. Web viewer

Plain HTML/CSS/JS, no build step: [`viewer/`](viewer/). MapLibre GL JS 4.7 + the `pmtiles` 3.2 protocol.

![Full viewer: story panel, swipe handle, story pins, district lines and credits](docs/viewer-swipe.png)

| Feature         | Implementation                                                                                                                               |
| --------------- | -------------------------------------------------------------------------------------------------------------------------------------------- |
| Swipe           | Two MapLibre maps stacked; the top (1967) map is cut with CSS `clip-path: inset(0 X% 0 0)` driven by a draggable, keyboard-accessible handle |
| Fade            | Same stack, `opacity` on the top map from a range slider                                                                                     |
| Sync            | `move` on either map → `jumpTo` on the other, guarded against feedback loops                                                                 |
| 1967 layer      | `pmtiles://` source; bounds and initial view read from the archive header                                                                    |
| Stories         | `stories.js`: title, text, center, zoom; pins as MapLibre markers on both maps                                                               |
| Search          | Client-side prefix + substring match over 312 places (`places.geojson`), no geocoding service                                                |
| Labels          | Symbol layer on the same gazetteer, filtered by place rank and zoom (`city/town` always, `village` ≥ z11, others ≥ z13)                      |
| Boundaries      | `districts.geojson` as a dashed line layer                                                                                                   |
| Shareable views | `hash: true` puts `#zoom/lat/lon` in the URL                                                                                                 |
| Credits         | One fixed attribution line built from what is enabled in `config.js`                                                                         |
| Phone layout    | CSS media query; stories become a bottom sheet with Previous / Next                                                                          |

Two choices worth calling out:

- **Why not a single map with two layers?** MapLibre cannot clip one layer to a screen region. Two synced maps
  with a CSS clip is the standard swipe technique, and each map keeps its own GPU context.
- **Why a local gazetteer instead of Esri geocoding?** Results are guaranteed to be inside the 1967 coverage,
  search costs no quota, there is no network call per keystroke, and the API key stays basemaps-only.

---

## 8. Security model

| Secret / control    | Where it lives                                                              | Protection                                                                                                                                                                                              |
| ------------------- | --------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| R2 API token        | `rclone.conf` in `%APPDATA%` (outside the repo)                             | Scoped to **Object Read & Write on one bucket**; never in git or chat                                                                                                                                   |
| Esri API key        | `viewer/config.js` (git-ignored; template `config.example.js` is committed) | Public by nature (shipped to browsers). Protected by **referrer allow-list** (`https://southgujarat1967.pages.dev`, `https://*.southgujarat1967.pages.dev`, localhost) and **Basemaps-only privileges** |
| R2 public read      | `r2.dev` URL + CORS                                                         | CORS allows only the site, localhost and pmtiles.io; methods GET/HEAD; headers `range`, `if-match`; exposes `etag`                                                                                      |
| Repository contents | Whitelist `.gitignore` (`/*` then `!/pipeline/ !/viewer/ …`)                | Rasters, the `.gdb`, `.aprx`, `*.tif`, `*.pmtiles` can never be committed by accident                                                                                                                   |

Note: Esri API keys embed their settings when generated; changing referrers requires **regenerating the key**
and redeploying `config.js`.

---

## 9. Engineering decisions

| Decision                                         | Alternatives considered                            | Why this one                                                                                                                                                       |
| ------------------------------------------------ | -------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Re-apply ArcGIS GCPs in GDAL                     | Export "rectified" from Pro; re-pick GCPs in QGIS  | Same points + same model = identical result, scriptable and auditable, RMSE recomputed independently                                                               |
| 3rd-order polynomial, trimmed to GCP hull + 1 km | Affine; thin-plate spline; full orthorectification | Affine can't model panoramic distortion; TPS passes exactly through every GCP and hides errors; orthorectification needs a CORONA camera model + DEM (future work) |
| Wallis local tone balancing                      | Per-plate histogram matching                       | Brightness drifts _within_ plates; global matching left visible seams                                                                                              |
| Stack plates by RMSE                             | File order; manual seamlines                       | Objective, reproducible, best data on top                                                                                                                          |
| Clip in UTM, apply as a VRT cutline              | Clip in 3857; write a clipped GeoTIFF              | Correct metric buffers; no 2 GB intermediate file                                                                                                                  |
| WebP tiles, q85, z8–16                           | JPEG; PNG; z17                                     | WebP keeps transparency at ~15 KB/tile; z17 adds size, not detail                                                                                                  |
| PMTiles on object storage                        | MBTiles + tile server; COG + TiTiler               | No server to run; free egress; one file to upload and version                                                                                                      |
| Cloudflare R2                                    | AWS S3; GitHub Pages / LFS                         | 10 GB free, **no egress fees**, S3-compatible (rclone)                                                                                                             |
| Esri World Imagery, streamed                     | Sentinel-2 composite; Google                       | Sharp enough to compare with ~2.7 m film; free tier allows web apps with attribution; never re-hosted                                                              |
| Direct upload to Pages                           | Git-connected Pages build                          | The key file is deliberately not in git                                                                                                                            |
| Boundaries as a vector overlay                   | Burn into the raster tiles                         | Toggleable, crisp at every zoom, separately licensed, no re-tiling to change                                                                                       |

---

## 10. Pitfalls found along the way

| Symptom                                          | Cause                                                                                                | Fix                                                |
| ------------------------------------------------ | ---------------------------------------------------------------------------------------------------- | -------------------------------------------------- |
| Plates at 0,0 or in the wrong place in GDAL/QGIS | ArcGIS stores georeferencing only in `.aux.xml`                                                      | Parse it and warp in GDAL (step 2)                 |
| RMSE of hundreds of metres                       | Least squares on raw 3857 coordinates cubed (~10²⁰)                                                  | Normalise coordinates before fitting               |
| "0 districts touch the mosaic"                   | OGR spatial filter in degrees against a file in LCC metres                                           | Transform the filter geometry into the layer's CRS |
| `NoneType` after `Segmentize`                    | OGR geometry methods like `Segmentize`, `FlattenTo2D`, `TransformTo` work in place and return `None` | Don't assign the result                            |
| A ring of missing imagery inside the AOI         | A neighbouring district's land poking in left a hole                                                 | `min_hole_km2` hole filling                        |
| Overlay never appeared in MapLibre               | `map.loaded()` is false while tiles stream, and `load` had already fired                             | One `load` promise per map                         |
| Story pins rendered as rotated arrows            | MapLibre positions markers with `transform` on the element, overwriting the CSS rotation             | Put the shape on an inner element                  |
| 404s on a label service                          | Wrong Esri service path                                                                              | Labels from the OSM gazetteer instead              |
| Blank "today" layer after editing the key        | Esri keys snapshot their settings                                                                    | Regenerate the key, redeploy                       |

---

## 11. Limitations and future work

- **Not orthorectified.** A polynomial approximates the panoramic geometry; relief displacement in the Dangs hills
  is not modelled. Next step: a CORONA panoramic camera model with a DEM (e.g. Copernicus GLO-30).
- **Accuracy is uneven.** 3.6–10.2 m RMSE by plate; worst along strip ends. Independent check points (not used in
  the fit) would give an unbiased error estimate.
- **Coverage gaps.** Parts of plates outside their GCP hull are dropped (e.g. `four_a` keeps 21 %); the
  north-west of `one_a` is open water in the Gulf of Khambhat with no control points.
- **Coastline.** Shorelines and creeks have moved since 1967, so they do not line up and were never used as GCPs.
- **Lossy web tiles.** WebP q85 for the web; lossless plate COGs are kept offline.
- **Gazetteer completeness.** OpenStreetMap names only 312 places here; many villages are missing.
- **Hosting.** The `r2.dev` URL is rate-limited and uncached; a custom domain in front of R2 adds Cloudflare's CDN cache.
- **Analysis layer.** Quantified change (built-up area 1967 vs today, orchard expansion) from classified imagery.

---

## 12. How it runs

The pipeline is a sequence of small, re-runnable Python scripts driven by one configuration file
(`pipeline/config/config.toml`) and one plate table (`pipeline/config/plates.csv`). Each step reads the
previous step's outputs from a local working folder; nothing upstream is modified.

| Order | Step | Input | Output |
|---|---|---|---|
| 1 | Inventory | Georeferenced GeoTIFF exports + ArcGIS `.aux.xml` transforms | Plate audit, tile/size estimate |
| 2 | Rectify | Exports + recovered GCPs | One lossless COG and footprint per plate |
| 3 | Mosaic | Plate COGs | Tone-balanced virtual mosaic + JPEG COG |
| 3b | Clip | Mosaic + district boundaries | Study-area cutline, clipped mosaic |
| 4 | Tiles | Clipped mosaic | MBTiles, converted to a single PMTiles archive |
| 5 | Places | Study-area outline + OpenStreetMap | Gazetteer for search and labels |

The outputs are then uploaded to object storage and the static viewer is deployed separately, with the
Esri key and storage CORS rules restricted to the site's own origin.

The source film scans, the ground control points and the derived tiles are **not** part of this repository.

---

## 13. Repository layout

```
eo_1967/
├── README.md               this file
├── docs/                   screenshots used in this README
├── pipeline/
│   ├── config/
│   │   ├── config.toml      all parameters
│   │   └── plates.csv       plate list, USGS entity IDs, include flags
│   ├── corona/
│   │   ├── common.py        config, paths, GDAL setup
│   │   ├── esri_xform.py    ArcGIS .aux.xml → GCPs in pixel space, RMSE
│   │   └── tone.py          Wallis filter
│   ├── scripts/             01_inventory … 05_places
│   ├── environment.yml
│   └── run_all.bat
└── viewer/
    ├── index.html
    ├── style.css
    ├── app.js               maps, swipe/fade, overlays, search
    ├── stories.js           the six change stories
    └── config.example.js    copy to config.js (git-ignored) and add the Esri key
```

Raster data (several GB) is not stored in git; tiles are served from Cloudflare R2.

---

## 14. Glossary

| Term                         | Meaning                                                                                       |
| ---------------------------- | --------------------------------------------------------------------------------------------- |
| **CORONA**                   | US reconnaissance satellite programme (1960–72); film returned in capsules, declassified 1995 |
| **GCP**                      | Ground control point: a pixel paired with its true map coordinate                             |
| **RMSE**                     | Root-mean-square error of the fit at the GCPs, in ground metres                               |
| **COG**                      | Cloud Optimized GeoTIFF: tiled GeoTIFF with overviews, readable piece-by-piece over HTTP      |
| **VRT**                      | GDAL virtual raster: an XML recipe that references other files; no pixels copied              |
| **Wallis filter**            | Local contrast/brightness normalisation to a target mean and standard deviation               |
| **PMTiles**                  | Single-file tile archive with an internal index, read by range requests                       |
| **Range request**            | HTTP request for a byte range of a file (`Range: bytes=a-b`, answered with 206)               |
| **CORS**                     | Browser rule: a page may read data from another origin only if that origin allows it          |
| **Referrer restriction**     | API key only accepted from listed web origins                                                 |
| **Web Mercator (EPSG:3857)** | Projection used by web map tiles; distances stretched by 1/cos(latitude)                      |
| **Gazetteer**                | A list of place names with coordinates                                                        |

---

## Credits and licence

- 1967 imagery: courtesy of the U.S. Geological Survey (CORONA, Declassified Satellite Imagery 1).
- Present-day imagery: Powered by Esri. Source: Esri, Maxar, Earthstar Geographics, and the GIS User Community.
- District boundaries: Survey of India (display only).
- Place names: © OpenStreetMap contributors (ODbL).

**Licence.** Code and documentation © 2026 Jugal Pumbhadia. All rights reserved. Shown for portfolio
review; reuse, redistribution or modification requires written permission.

Third-party data keep their own terms: CORONA imagery (public domain, USGS), place names
(© OpenStreetMap contributors, ODbL), district boundaries (Survey of India), present-day imagery (Esri).
Open-source libraries (MapLibre GL JS, PMTiles, GDAL) are used under their respective licences.
