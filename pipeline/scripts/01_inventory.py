"""Step 1: read headers of the exported GeoTIFFs, recover the ArcGIS georeference,
and estimate the tile count / size. Reads no pixels (only TIFF tile byte counts).

Writes web_out/inventory.csv and web_out/size_estimate.json.
"""
import csv
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from corona.common import gdal, load_config, out, plates, write_json, zoom_res, WEBMERC_ORIGIN  # noqa: E402
from corona.esri_xform import inside_hull, gcp_hull, read_esri_georef, warp_points  # noqa: E402


def merc_to_lonlat(x, y):
    return (np.degrees(np.asarray(x) / 6378137),
            np.degrees(2 * np.arctan(np.exp(np.asarray(y) / 6378137)) - np.pi / 2))


def valid_block_centres(ds):
    """Pixel/line centres of TIFF tiles that hold data. All-nodata tiles compress to
    a few hundred bytes, so the byte count tells us which tiles are empty."""
    b = ds.GetRasterBand(1)
    bx, by = b.GetBlockSize()
    nx, ny = math.ceil(ds.RasterXSize / bx), math.ceil(ds.RasterYSize / by)
    sizes = np.zeros((ny, nx), dtype=np.int64)
    for j in range(ny):
        for i in range(nx):
            sizes[j, i] = int(b.GetMetadataItem(f"BLOCK_SIZE_{i}_{j}", "TIFF") or 0)
    empty = sizes.min()
    jj, ii = np.nonzero(sizes > max(empty * 3, 1024))
    # sample each data tile at its centre and corners so no z16 cell is skipped
    offs = np.array([[0.5, 0.5], [0, 0], [1, 0], [0, 1], [1, 1]])
    px = ((ii[:, None] + offs[None, :, 0]) * bx).ravel()
    ln = ((jj[:, None] + offs[None, :, 1]) * by).ravel()
    return px, ln, float((sizes > max(empty * 3, 1024)).mean())


def main():
    cfg = load_config(sys.argv[1] if len(sys.argv) > 1 else None)
    exp = cfg["paths"]["export_dir"]
    rows, z16_cells = [], set()
    zmax, zmin = cfg["mosaic"]["max_zoom"], cfg["tiles"]["min_zoom"]
    tile_m = zoom_res(zmax) * 256
    listed = {p["file_stem"] for p in plates(cfg, include_only=False)}
    on_disk = {p.stem for p in exp.glob("*.tif")}

    for p in plates(cfg):
        tif = exp / f"{p['file_stem']}.tif"
        r = dict(file_stem=p["file_stem"], plate=p["plate"], usgs_entity=p["usgs_entity"],
                 scan_part=p["scan_part"], flags="")
        if not tif.exists():
            r["flags"] = "MISSING FILE"
            rows.append(r)
            continue
        ds = gdal.Open(str(tif))
        b = ds.GetRasterBand(1)
        gt = ds.GetGeoTransform()
        md = ds.GetMetadata("IMAGE_STRUCTURE")
        flags = []
        r.update(width=ds.RasterXSize, height=ds.RasterYSize, bands=ds.RasterCount,
                 dtype=gdal.GetDataTypeName(b.DataType), nodata=b.GetNoDataValue(),
                 compression=md.get("COMPRESSION", "NONE"), block=f"{b.GetBlockSize()[0]}x{b.GetBlockSize()[1]}",
                 crs_in_file=(ds.GetSpatialRef().GetAuthorityCode(None) if ds.GetSpatialRef() else "none"),
                 stored_pixel_m=round(gt[1], 4), size_mb=round(tif.stat().st_size / 1e6, 1))
        if r["crs_in_file"] == "none":
            flags.append("no CRS in GeoTIFF (pipeline assigns EPSG:3857)")
        if r["nodata"] is None:
            flags.append("nodata not set")
        if abs(gt[1]) < 0.01:
            flags.append("stored position is raw scan coordinates")

        g = read_esri_georef(tif, gt)
        if g is None:
            flags.append("no ArcGIS transform found: stored position is used as is")
            px, ln, frac = valid_block_centres(ds)
            X = gt[0] + px * gt[1]
            Y = gt[3] + ln * gt[5]
        else:
            flags.append(f"ArcGIS georeference not applied to pixels ({g.n_affine_steps} affine + order-{g.order} polynomial)")
            px, ln, frac = valid_block_centres(ds)
            hull = gcp_hull(g)
            ins = inside_hull(hull, px, ln)
            cover = float(ins.mean())
            px, ln = px[ins], ln[ins]            # only the part the GCPs support is kept
            X, Y = warp_points(g, px, ln)
            r.update(gcp_count=len(g.gcps), poly_order=g.order, rmse_ground_m=round(g.rmse_ground_m, 1),
                     max_resid_ground_m=round(g.max_resid_ground_m, 1), gcp_coverage=round(cover, 2))
            if cover < 0.9:
                flags.append(f"GCPs surround only {cover:.0%} of the data: the rest is dropped")
            # ground resolution after rectification, from the polynomial's local scale
            cx, cy = hull.mean(0)
            x0, y0 = warp_points(g, [cx, cx + 100, cx], [cy, cy, cy + 100])
            r["rectified_pixel_m"] = round(math.sqrt(abs((x0[1] - x0[0]) * (y0[2] - y0[0])
                                                         - (x0[2] - x0[0]) * (y0[1] - y0[0]))) / 100, 3)
            if g.rmse_ground_m > 100:
                flags.append("RMSE > 100 m: check GCPs")
        lon, lat = merc_to_lonlat([X.min(), X.max()], [Y.min(), Y.max()])
        X, Y = np.asarray(X), np.asarray(Y)
        r.update(data_fraction=round(frac, 3),
                 xmin=round(X.min()), ymin=round(Y.min()), xmax=round(X.max()), ymax=round(Y.max()),
                 lon_min=round(lon[0], 4), lat_min=round(lat[0], 4), lon_max=round(lon[1], 4), lat_max=round(lat[1], 4))
        cells = set(zip(((X - WEBMERC_ORIGIN) // tile_m).astype(int),
                        ((-WEBMERC_ORIGIN - Y) // tile_m).astype(int)))
        r[f"z{zmax}_tiles"] = len(cells)
        z16_cells |= cells
        r["flags"] = "; ".join(flags)
        rows.append(r)
        print(f"{p['file_stem']}: {r['flags']}")

    for stem in sorted(on_disk - listed):
        rows.append(dict(file_stem=stem, flags="on disk but not in plates.csv"))

    keys = list(dict.fromkeys(k for r in rows for k in r))
    with open(out(cfg, "inventory.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)

    # tiles per zoom: parents of the z_max cells
    per_zoom, cells = {}, z16_cells
    for z in range(zmax, zmin - 1, -1):
        per_zoom[z] = len(cells)
        cells = {(x // 2, y // 2) for x, y in cells}
    kb = cfg["tiles"].get("avg_tile_kb", 22)
    total = sum(per_zoom.values())
    est = dict(tiles_per_zoom=per_zoom, total_tiles=total, assumed_avg_tile_kb=kb,
               pmtiles_gb=round(total * kb / 1e6, 2),
               per_plate_cogs_gb_lossless=round(sum(r.get("size_mb", 0) for r in rows) / 1e3 * 1.1, 2),
               r2_free_gb=10)
    write_json(out(cfg, "size_estimate.json"), est)
    print(f"\n{len(rows)} rows -> {out(cfg, 'inventory.csv')}")
    print(f"Tiles z{zmin}-z{zmax}: {total:,}  ~{est['pmtiles_gb']} GB at {kb} KB/tile")


if __name__ == "__main__":
    main()
