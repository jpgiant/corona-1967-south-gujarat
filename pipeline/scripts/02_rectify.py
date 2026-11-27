"""Step 2: per plate, apply the ArcGIS georeference with GDAL and write
  web_out/plates/<stem>.tif        Cloud Optimized GeoTIFF, lossless, trimmed to the footprint
  web_out/footprints/<stem>.geojson footprint polygon (data area minus collar)
  web_out/plates.json               resolution, RMSE and histogram per plate (used by step 3)

Re-running skips plates whose COG already exists. Delete a COG to redo it.
"""
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from corona.common import (gdal, ogr, load_config, out, plates, progress,  # noqa: E402
                           read_json, srs_3857, write_json)
from corona.esri_xform import hull_in_target, read_esri_georef  # noqa: E402


def gcp_vrt(tif: Path, dst: Path):
    """A VRT that points at the original TIFF and carries the ArcGIS GCPs."""
    ds = gdal.Open(str(tif))
    g = read_esri_georef(tif, ds.GetGeoTransform())
    if g is None:   # already rectified (e.g. exported with "Save as New"): just tag the CRS
        return gdal.Translate(str(dst), ds, format="VRT", outputSRS="EPSG:3857", noData=0), None
    gcps = [gdal.GCP(float(X), float(Y), 0, float(px), float(ln)) for px, ln, X, Y in g.gcps]
    v = gdal.Translate(str(dst), ds, format="VRT", noData=0, GCPs=gcps, outputSRS="EPSG:3857")
    return v, g


def footprint(tif: Path, dark: int, collar_m: float):
    """Trace the data area on a ~1/16 preview, keep the largest outer ring, shrink by collar_m."""
    ds = gdal.Open(str(tif))
    f = 16
    w, h = max(1, ds.RasterXSize // f), max(1, ds.RasterYSize // f)
    a = ds.GetRasterBand(1).ReadAsArray(buf_xsize=w, buf_ysize=h,
                                        resample_alg=gdal.GRIORA_NearestNeighbour)
    gt = list(ds.GetGeoTransform())
    gt[1] *= ds.RasterXSize / w
    gt[5] *= ds.RasterYSize / h
    mem = gdal.GetDriverByName("MEM").Create("", w, h, 1, gdal.GDT_Byte)
    mem.SetGeoTransform(gt)
    mem.GetRasterBand(1).WriteArray((a > dark).astype(np.uint8))
    # "MEM" handles vectors from GDAL 3.11; older versions only have "Memory"
    drv = ogr.GetDriverByName("MEM") or ogr.GetDriverByName("Memory")
    vds = drv.CreateDataSource("")   # keep a reference, or the layer dies
    lyr = vds.CreateLayer("m", srs_3857())
    lyr.CreateField(ogr.FieldDefn("v", ogr.OFTInteger))
    gdal.Polygonize(mem.GetRasterBand(1), mem.GetRasterBand(1), lyr, 0)
    best = max((ft.GetGeometryRef().Clone() for ft in lyr if ft.GetField("v") == 1),
               key=lambda g: g.GetArea())
    shell = ogr.Geometry(ogr.wkbPolygon)
    shell.AddGeometry(best.GetGeometryRef(0))          # outer ring only: drops holes (water, shadow)
    geom = shell.Buffer(-collar_m).SimplifyPreserveTopology(gt[1])
    if geom.GetGeometryType() == ogr.wkbMultiPolygon:  # buffer can split thin necks; keep the largest
        geom = max((geom.GetGeometryRef(i).Clone() for i in range(geom.GetGeometryCount())),
                   key=lambda g: g.GetArea())
    return geom


def write_geojson(path: Path, geom, props: dict):
    drv = ogr.GetDriverByName("GeoJSON")
    if path.exists():
        drv.DeleteDataSource(str(path))
    ds = drv.CreateDataSource(str(path))
    lyr = ds.CreateLayer("footprint", srs_3857(), ogr.wkbPolygon)
    for k, v in props.items():
        lyr.CreateField(ogr.FieldDefn(k, ogr.OFTReal if isinstance(v, float) else ogr.OFTString))
    ft = ogr.Feature(lyr.GetLayerDefn())
    for k, v in props.items():
        ft.SetField(k, v)
    ft.SetGeometry(geom)
    lyr.CreateFeature(ft)
    ds = None


def histogram(tif: Path):
    """256-bin histogram of valid pixels, read from a COG overview (fast)."""
    ds = gdal.Open(str(tif))
    b = ds.GetRasterBand(1)
    o = b.GetOverview(min(2, b.GetOverviewCount() - 1)) if b.GetOverviewCount() else b
    a = o.ReadAsArray()
    return np.bincount(a[a > 0].ravel(), minlength=256).tolist()


def main():
    cfg = load_config(sys.argv[1] if len(sys.argv) > 1 else None)
    rc, exp = cfg["rectify"], cfg["paths"]["export_dir"]
    meta = read_json(out(cfg, "plates.json"), {})
    wopts = dict(warpMemoryLimit=cfg["gdal"]["warp_memory_mb"], multithread=True,
                 srcNodata=0, dstNodata=0)
    for p in plates(cfg):
        stem = p["file_stem"]
        tif = exp / f"{stem}.tif"
        cog = out(cfg, "plates", f"{stem}.tif")
        fp_path = out(cfg, "footprints", f"{stem}.geojson")
        if not tif.exists():
            print(f"SKIP {stem}: not found")
            continue
        # per-plate margin from plates.csv (blank = config default); a changed margin redoes the plate
        margin = float(p.get("gcp_margin_m") or rc["gcp_margin_m"])
        if cog.exists() and stem in meta and meta[stem].get("gcp_margin_m", rc["gcp_margin_m"]) == margin:
            print(f"done {stem}")
            continue
        t0 = time.time()
        print(f"== {stem}")
        tmp_vrt = out(cfg, "tmp", f"{stem}_gcp.vrt")
        tmp_tif = out(cfg, "tmp", f"{stem}_warped.tif")
        src, g = gcp_vrt(tif, tmp_vrt)

        # 1) keep only the area the GCPs surround (plus a margin): outside it a
        #    3rd-order polynomial extrapolates wildly
        clip = {}
        if g:
            ring = ogr.Geometry(ogr.wkbLinearRing)
            for x, y in hull_in_target(g):
                ring.AddPoint_2D(float(x), float(y))
            hull = ogr.Geometry(ogr.wkbPolygon)
            hull.AddGeometry(ring)
            hull = hull.Buffer(margin)
            hull_path = out(cfg, "tmp", f"{stem}_hull.geojson")
            write_geojson(hull_path, hull, {})
            env = hull.GetEnvelope()
            clip = dict(cutlineDSName=str(hull_path), outputBounds=(env[0], env[2], env[1], env[3]))

        # 2) let GDAL suggest the output pixel size, then snap to it on an aligned grid
        probe = gdal.Warp("", src, format="VRT", polynomialOrder=g.order if g else None,
                          dstSRS="EPSG:3857", **clip, **wopts)
        res = round(probe.GetGeoTransform()[1], 3)
        probe = None
        gdal.Warp(str(tmp_tif), src, dstSRS="EPSG:3857", polynomialOrder=g.order if g else None,
                  xRes=res, yRes=res, targetAlignedPixels=True, resampleAlg=rc["resampling"],
                  creationOptions=["TILED=YES", "COMPRESS=LZW", "BIGTIFF=IF_SAFER"],
                  callback=progress("warp"), **clip, **wopts)

        # 3) footprint = data area shrunk by the collar
        geom = footprint(tmp_tif, rc["dark_threshold"], rc["collar_m"])
        props = dict(file_stem=stem, plate=p["plate"], strip=p["strip"], usgs_entity=p["usgs_entity"],
                     scan_part=p["scan_part"], pixel_m=float(res),
                     rmse_ground_m=round(g.rmse_ground_m, 1) if g else float("nan"))
        write_geojson(fp_path, geom, props)

        # 4) cut to the footprint and write the COG (same grid, so nearest = no resampling)
        gdal.Warp(str(cog), str(tmp_tif), format="COG", cutlineDSName=str(fp_path), cropToCutline=True,
                  xRes=res, yRes=res, targetAlignedPixels=True, resampleAlg="near",
                  creationOptions=[f"COMPRESS={rc['plate_compress']}", "PREDICTOR=YES", "BLOCKSIZE=512",
                                   "OVERVIEWS=IGNORE_EXISTING", "OVERVIEW_RESAMPLING=AVERAGE",
                                   "BIGTIFF=IF_SAFER", "NUM_THREADS=ALL_CPUS"],
                  callback=progress("cog"), **wopts)
        src = None
        for f in (tmp_vrt, tmp_tif, out(cfg, "tmp", f"{stem}_hull.geojson")):
            f.unlink(missing_ok=True)

        props.update(hist=histogram(cog), cog_mb=round(cog.stat().st_size / 1e6, 1),
                     gcp_count=len(g.gcps) if g else 0)
        props["gcp_margin_m"] = margin
        meta[stem] = props
        write_json(out(cfg, "plates.json"), meta)
        print(f"   {res} m px, RMSE {props['rmse_ground_m']} m, {props['cog_mb']} MB, {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
