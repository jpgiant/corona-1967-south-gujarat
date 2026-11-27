"""Step 3b: clip the web layers to the study area (5 South Gujarat districts + Daman + DNH).

Builds the area of interest (AOI) from a district boundary file, then writes
  web_out/aoi/aoi_3857.geojson       the cutline used for tiling (Web Mercator)
  web_out/aoi/aoi_wgs84.geojson      same outline for the web viewer
  web_out/aoi/districts_wgs84.geojson the 7 district polygons (viewer boundary layer)
  web_out/mosaic_aoi.vrt             mosaic.vrt seen through the cutline (virtual, no pixels copied)
  web_out/footprints_aoi.geojson     plate footprints cut to the AOI (for the viewer)

AOI rule (all distances in UTM 43N metres, set in config [aoi]):
  keep = (AOI districts grown by sea_buffer_m)
         minus (land of every OTHER district, except the land_buffer_m strip next to the AOI)
  -> other districts' land is removed, a thin strip along the border is kept,
     and sea / estuary / 1967 coastline next to the AOI stays.

    python scripts\\03b_clip_aoi.py --check   only build + report the AOI (fast, run this first)
    python scripts\\03b_clip_aoi.py           AOI + mosaic_aoi.vrt + footprints_aoi.geojson
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from corona.common import ROOT, gdal, ogr, load_config, out, zoom_res  # noqa: E402
from osgeo import osr  # noqa: E402


def srs(epsg):
    s = osr.SpatialReference()
    s.ImportFromEPSG(epsg)
    s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)   # always x=lon, y=lat
    return s


WGS84, UTM43, WEBM = srs(4326), srs(32643), srs(3857)


def norm(name):
    """'The Dangs' -> 'dangs', 'Dadra & Nagar Haveli' -> 'dadraandnagarhaveli'."""
    n = name.lower().replace("&", " and ")
    n = re.sub(r"^the\s+", "", n.strip())
    return re.sub(r"[^a-z]", "", n)


def mosaic_extent(cfg, target):
    """Mosaic bounding box as a polygon in the target CRS (e.g. the boundary file's own CRS)."""
    ds = gdal.Open(str(out(cfg, "mosaic.vrt")))
    gt = ds.GetGeoTransform()
    x0, y1 = gt[0], gt[3]
    x1, y0 = x0 + ds.RasterXSize * gt[1], y1 + ds.RasterYSize * gt[5]
    ring = ogr.Geometry(ogr.wkbLinearRing)
    for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)):
        ring.AddPoint_2D(x, y)
    box = ogr.Geometry(ogr.wkbPolygon)
    box.AddGeometry(ring)
    box.Segmentize(5000)                  # (in place) extra vertices so the box bends correctly when reprojected
    box.AssignSpatialReference(WEBM)
    box.TransformTo(target)
    return box


def union(geoms):
    mp = ogr.Geometry(ogr.wkbMultiPolygon)
    for g in geoms:
        g = g.Clone()
        if g.GetGeometryType() in (ogr.wkbPolygon, ogr.wkbPolygon25D):
            mp.AddGeometry(g)
        else:
            for i in range(g.GetGeometryCount()):
                mp.AddGeometry(g.GetGeometryRef(i))
    return mp.UnionCascaded()


def load_districts(cfg, a):
    """Return (aoi_geoms {name: geom}, other_geoms [geom]) in UTM 43N, only near the mosaic."""
    path = (ROOT / a["boundaries"]).resolve()
    if not path.exists():
        sys.exit(f"Boundary file not found: {path}\nDownload it first (see README, step 3b).")
    wanted = {}
    for d in a["districts"]:
        for alias in [d] + a.get("aliases", {}).get(d, []):
            wanted[norm(alias)] = d

    src = ogr.Open(str(path))
    lyr = src.GetLayer(0)
    src_srs = lyr.GetSpatialRef()
    if src_srs is None:
        src_srs = WGS84                   # GeoJSON without a crs member is WGS84 by definition
    else:
        src_srs = src_srs.Clone()
        src_srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    # the filter box must be in the FILE's CRS (OGR does not reproject it), e.g. SOI's Lambert metres
    lyr.SetSpatialFilter(mosaic_extent(cfg, src_srs))   # only districts that touch the mosaic
    to_utm = osr.CoordinateTransformation(src_srs, UTM43)

    aoi, others, seen = {}, [], []
    for f in lyr:
        name = f.GetField(a["name_field"]) or ""
        g = f.GetGeometryRef().Clone()
        g.FlattenTo2D()                   # drop Z/M values (SOI file has M): not needed, keeps output small
        g.Transform(to_utm)
        if not g.IsValid():
            g = g.Buffer(0)               # repair self-intersections
        seen.append(name)
        key = wanted.get(norm(name))
        if key:
            aoi[key] = union([aoi[key], g]) if key in aoi else g
        else:
            others.append(g)

    missing = [d for d in a["districts"] if d not in aoi]
    print(f"{len(seen)} districts touch the mosaic:", ", ".join(sorted(set(seen))))
    if missing:
        sys.exit(f"Not found in {path.name}: {missing}. Add the spelling shown above to "
                 f"[aoi].aliases in config.toml and re-run.")
    return aoi, others


def fill_small_holes(geom, min_area):
    """Fill holes (interior rings) smaller than min_area m2: a neighbour's land poking into the AOI
    would otherwise leave a small see-through hole in the mosaic."""
    polys = [geom] if geom.GetGeometryType() in (ogr.wkbPolygon, ogr.wkbPolygon25D) else \
            [geom.GetGeometryRef(i) for i in range(geom.GetGeometryCount())]
    out_polys, filled = [], 0
    for poly in polys:
        new = ogr.Geometry(ogr.wkbPolygon)
        for r in range(poly.GetGeometryCount()):
            ring = poly.GetGeometryRef(r).Clone()
            as_poly = ogr.Geometry(ogr.wkbPolygon)
            as_poly.AddGeometry(ring)
            if r > 0 and as_poly.GetArea() < min_area:
                filled += 1
                continue                  # drop the hole = fill it
            new.AddGeometry(ring)
        out_polys.append(new)
    if filled:
        print(f"Filled {filled} small hole(s) inside the AOI")
    return union(out_polys)


def build_aoi(aoi, others, a):
    land, sea, simp = a["land_buffer_m"], a["sea_buffer_m"], a.get("simplify_m", 25)
    core = union(aoi.values())
    other_land = union(others).Buffer(50)                  # +50 m closes slivers between polygons
    other_land = other_land.Difference(core.Buffer(land))  # give back the border strip
    keep = core.Buffer(sea).Difference(other_land)
    keep = keep.SimplifyPreserveTopology(simp)
    # keep only pieces attached to the AOI districts: drops specks and stray islands that fall in
    # gaps of the boundary data (e.g. a void inside a neighbouring district)
    if keep.GetGeometryType() in (ogr.wkbMultiPolygon, ogr.wkbMultiPolygon25D):
        parts = [keep.GetGeometryRef(i).Clone() for i in range(keep.GetGeometryCount())]
        attached = [p for p in parts if p.Intersects(core) and p.GetArea() >= 1e6]
        dropped = len(parts) - len(attached)
        if dropped:
            print(f"Dropped {dropped} detached piece(s) not touching the AOI districts")
        keep = union(attached)
    keep = fill_small_holes(keep, a.get("min_hole_km2", 25) * 1e6)
    print(f"AOI districts {core.GetArea() / 1e6:,.0f} km2 -> clip area {keep.GetArea() / 1e6:,.0f} km2 "
          f"(land strip {land} m, sea strip {sea} m)")
    return core, keep


def write_geojson(path, items, target, rfc=False):
    """items = [(geom_in_utm, {field: value})]."""
    path.unlink(missing_ok=True)
    drv = ogr.GetDriverByName("GeoJSON")
    ds = drv.CreateDataSource(str(path))
    opts = ["RFC7946=YES", "COORDINATE_PRECISION=6"] if rfc else ["COORDINATE_PRECISION=2"]
    lyr = ds.CreateLayer(path.stem, target, ogr.wkbMultiPolygon, options=opts)
    keys = list(items[0][1]) if items else []
    for k in keys:
        lyr.CreateField(ogr.FieldDefn(k, ogr.OFTString))
    ct = osr.CoordinateTransformation(UTM43, target)
    for g, props in items:
        g = g.Clone()
        g.Transform(ct)
        f = ogr.Feature(lyr.GetLayerDefn())
        for k, v in props.items():
            f.SetField(k, str(v))
        f.SetGeometry(ogr.ForceToMultiPolygon(g))
        lyr.CreateFeature(f)
    ds = None


def clip_mosaic(cfg, cutline):
    """mosaic.vrt -> mosaic_aoi.vrt: same pixel grid, pixels outside the cutline made transparent."""
    res = zoom_res(cfg["mosaic"]["max_zoom"])
    dst = out(cfg, "mosaic_aoi.vrt")
    dst.unlink(missing_ok=True)
    gdal.Warp(str(dst), str(out(cfg, "mosaic.vrt")), format="VRT",
              cutlineDSName=str(cutline), cropToCutline=True,
              xRes=res, yRes=res, targetAlignedPixels=True,   # stays on the zoom-16 tile grid
              srcNodata=0, dstAlpha=True, resampleAlg="near",  # nearest + same grid = pixels copied as-is
              warpOptions=["CUTLINE_ALL_TOUCHED=TRUE"], multithread=True)
    ds = gdal.Open(str(dst))
    print(f"mosaic_aoi.vrt: {ds.RasterXSize} x {ds.RasterYSize} px, {ds.RasterCount} bands (grey + alpha)")


def clip_footprints(cfg, keep_wgs84):
    src = out(cfg, "footprints.geojson")
    dst = out(cfg, "footprints_aoi.geojson")
    dst.unlink(missing_ok=True)
    s = ogr.Open(str(src))
    sl = s.GetLayer(0)
    d = ogr.GetDriverByName("GeoJSON").CreateDataSource(str(dst))
    dl = d.CreateLayer("footprints", WGS84, ogr.wkbMultiPolygon,
                       options=["RFC7946=YES", "COORDINATE_PRECISION=6"])
    defn = sl.GetLayerDefn()
    for i in range(defn.GetFieldCount()):
        dl.CreateField(defn.GetFieldDefn(i))
    kept = 0
    for f in sl:
        g = f.GetGeometryRef().Intersection(keep_wgs84)
        if g is None or g.IsEmpty() or g.GetArea() == 0:
            continue                       # plate entirely outside the AOI
        nf = ogr.Feature(dl.GetLayerDefn())
        nf.SetFrom(f)
        nf.SetGeometry(ogr.ForceToMultiPolygon(g))
        dl.CreateFeature(nf)
        kept += 1
    d = None
    print(f"footprints_aoi.geojson: {kept} of {sl.GetFeatureCount()} plates intersect the AOI")


def main():
    check = "--check" in sys.argv
    args = [x for x in sys.argv[1:] if not x.startswith("--")]
    cfg = load_config(args[0] if args else None)
    a = cfg["aoi"]
    aoi, others = load_districts(cfg, a)
    core, keep = build_aoi(aoi, others, a)

    cut = out(cfg, "aoi", "aoi_3857.geojson")
    write_geojson(cut, [(keep, {"name": "study area"})], WEBM)
    write_geojson(out(cfg, "aoi", "aoi_wgs84.geojson"), [(keep, {"name": "study area"})], WGS84, rfc=True)
    write_geojson(out(cfg, "aoi", "districts_wgs84.geojson"),
                  [(g.SimplifyPreserveTopology(a.get("simplify_m", 25)), {"district": n}) for n, g in aoi.items()],
                  WGS84, rfc=True)
    print(f"AOI written to {cut.parent}  (open aoi_wgs84.geojson in QGIS/ArcGIS to check it)")
    if check:
        return

    clip_mosaic(cfg, cut)
    keep_wgs84 = keep.Clone()
    keep_wgs84.Transform(osr.CoordinateTransformation(UTM43, WGS84))
    clip_footprints(cfg, keep_wgs84)
    print("Done. Next: python scripts\\04_tiles.py (it uses mosaic_aoi.vrt when [aoi] enabled = true)")


if __name__ == "__main__":
    main()
