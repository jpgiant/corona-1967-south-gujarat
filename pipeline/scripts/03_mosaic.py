"""Step 3: one seamless mosaic from the per-plate COGs.
  - even out tones: "wallis" (default) balances brightness/contrast locally inside each
    plate and across plates; "histogram" is one lookup table per plate
  - stack plates so the best-fitting ones are drawn on top (seams follow footprints)
  - write web_out/mosaic.vrt (instant, virtual) and web_out/mosaic_cog.tif (JPEG COG)
  - write web_out/footprints.geojson (all plates, WGS84, for the web viewer)
"""
import math
import sys
from pathlib import Path
from xml.sax.saxutils import escape

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from corona.common import (gdal, load_config, out, plates, progress, read_json, write_json,  # noqa: E402
                           srs_3857, zoom_res, WEBMERC_ORIGIN)
from corona.tone import wallis  # noqa: E402


def cdf(h):
    h = np.asarray(h, float)
    c = np.cumsum(h)
    return c / c[-1]


def match_lut(src_hist, ref_cdf, strength):
    """Classic histogram matching: value v -> the reference value with the same percentile."""
    levels = np.arange(256, dtype=float)
    lut = np.interp(cdf(src_hist), ref_cdf, levels)
    lut = strength * lut + (1 - strength) * levels
    lut = np.clip(np.round(lut), 1, 255).astype(int)   # never map data to 0 (= no data)
    lut[0] = 0
    return lut


def main():
    cfg = load_config(sys.argv[1] if len(sys.argv) > 1 else None)
    mc = cfg["mosaic"]
    meta = read_json(out(cfg, "plates.json"), {})
    rows = [p for p in plates(cfg) if p["file_stem"] in meta]
    if not rows:
        sys.exit("No rectified plates: run 02_rectify.py first")

    # --- histogram matching -------------------------------------------------------
    hists = {p["file_stem"]: np.asarray(meta[p["file_stem"]]["hist"], float) for p in rows}
    ref = mc["hist_reference"]
    if ref == "pooled":   # average of the plates' normalised histograms
        ref_cdf = cdf(sum(h / h.sum() for h in hists.values()))
    else:
        ref_cdf = cdf(hists[ref])
    luts = {s: match_lut(h, ref_cdf, mc["hist_strength"]) for s, h in hists.items()}
    src_dir = "plates"

    # --- or: local tone balancing (Wallis) ------------------------------------------
    if mc.get("tone_method", "wallis") == "wallis":
        levels = np.arange(256)
        stats = [((h * levels).sum() / h.sum(), np.sqrt((h * (levels - (h * levels).sum() / h.sum()) ** 2).sum() / h.sum()))
                 for h in hists.values()]
        # fixed targets give a livelier, consistent look; blank/missing = median of the plates
        t_mean = float(mc.get("tone_target_mean") or np.median([m for m, _ in stats]))
        t_sd = float(mc.get("tone_target_sd") or np.median([s for _, s in stats]))
        params = dict(mean=t_mean, sd=t_sd, radius=mc["tone_radius_m"],
                      strength=mc["tone_strength"], max_gain=mc["tone_max_gain"])
        stamp = out(cfg, "toned", "_params.json")
        redo_all = read_json(stamp) != params          # settings changed -> re-tone every plate
        print(f"Wallis target: mean {t_mean:.0f}, std {t_sd:.0f}, radius {mc['tone_radius_m']} m")
        for p in rows:
            stem = p["file_stem"]
            src, dst = out(cfg, "plates", f"{stem}.tif"), out(cfg, "toned", f"{stem}.tif")
            if not redo_all and dst.exists() and dst.stat().st_mtime > src.stat().st_mtime:
                continue
            print(f"  toning {p['plate']}", flush=True)
            wallis(src, dst, t_mean, t_sd, mc["tone_radius_m"], mc["tone_strength"], mc["tone_max_gain"])
        write_json(stamp, params)
        luts = {s: np.arange(256) for s in hists}
        src_dir = "toned"

    # --- stacking order: VRT draws later sources on top --------------------------
    if mc["stack_order"] == "rmse":
        rows.sort(key=lambda p: -(meta[p["file_stem"]]["rmse_ground_m"] or 0))   # worst first, best last
    print("Stack (bottom -> top):", ", ".join(p["plate"] for p in rows))

    # --- mosaic grid: exactly zoom-level pixels, aligned to the tile grid ----------
    res = zoom_res(mc["max_zoom"])
    infos = []
    for p in rows:
        ds = gdal.Open(str(out(cfg, src_dir, f"{p['file_stem']}.tif")))
        gt = ds.GetGeoTransform()
        infos.append((p, ds.RasterXSize, ds.RasterYSize, gt))
    xmin = min(gt[0] for _, _, _, gt in infos)
    ymax = max(gt[3] for _, _, _, gt in infos)
    xmax = max(gt[0] + w * gt[1] for _, w, _, gt in infos)
    ymin = min(gt[3] + h * gt[5] for _, _, h, gt in infos)
    xmin = WEBMERC_ORIGIN + math.floor((xmin - WEBMERC_ORIGIN) / res) * res
    ymax = -WEBMERC_ORIGIN - math.floor((-WEBMERC_ORIGIN - ymax) / res) * res
    W, H = math.ceil((xmax - xmin) / res), math.ceil((ymax - ymin) / res)

    srcs = []
    for p, w, h, gt in infos:
        dx, dy = (gt[0] - xmin) / res, (ymax - gt[3]) / res
        dw, dh = w * gt[1] / res, h * -gt[5] / res
        lut = ",".join(f"{i}:{v}" for i, v in enumerate(luts[p["file_stem"]]))
        srcs.append(f"""    <ComplexSource resampling="average">
      <SourceFilename relativeToVRT="1">{src_dir}/{escape(p['file_stem'])}.tif</SourceFilename>
      <SourceBand>1</SourceBand>
      <SrcRect xOff="0" yOff="0" xSize="{w}" ySize="{h}"/>
      <DstRect xOff="{dx:.6f}" yOff="{dy:.6f}" xSize="{dw:.6f}" ySize="{dh:.6f}"/>
      <NODATA>0</NODATA>
      <LUT>{lut}</LUT>
    </ComplexSource>""")
    vrt = out(cfg, "mosaic.vrt")
    vrt.write_text(f"""<VRTDataset rasterXSize="{W}" rasterYSize="{H}">
  <SRS>{escape(srs_3857().ExportToWkt())}</SRS>
  <GeoTransform>{xmin!r}, {res!r}, 0, {ymax!r}, 0, {-res!r}</GeoTransform>
  <VRTRasterBand dataType="Byte" band="1">
    <NoDataValue>0</NoDataValue>
    <ColorInterp>Gray</ColorInterp>
{chr(10).join(srcs)}
  </VRTRasterBand>
</VRTDataset>
""", encoding="utf-8")
    print(f"mosaic.vrt: {W} x {H} px at {res:.4f} m")

    # --- mosaic COG: grey + alpha in, JPEG + internal mask out --------------------
    cog = out(cfg, "mosaic_cog.tif")
    gdal.Translate(str(cog), str(vrt), format="COG",
                   options=["-b", "1", "-b", "mask", "-colorinterp", "gray,alpha"],
                   creationOptions=["COMPRESS=JPEG", f"QUALITY={mc['jpeg_quality']}", "BLOCKSIZE=512",
                                    "OVERVIEW_RESAMPLING=AVERAGE", "BIGTIFF=YES", "NUM_THREADS=ALL_CPUS"],
                   callback=progress("mosaic COG"))
    print(f"mosaic_cog.tif: {cog.stat().st_size / 1e9:.2f} GB")

    # --- all footprints, WGS84, for the viewer ------------------------------------
    gdal.VectorTranslate(str(out(cfg, "footprints.geojson")),
                         [str(out(cfg, "footprints", f"{p['file_stem']}.geojson")) for p in rows][0],
                         format="GeoJSON", dstSRS="EPSG:4326", layerName="footprints",
                         layerCreationOptions=["RFC7946=YES", "COORDINATE_PRECISION=6"])
    fp = gdal.OpenEx(str(out(cfg, "footprints.geojson")), gdal.OF_VECTOR | gdal.OF_UPDATE)
    for p in rows[1:]:
        gdal.VectorTranslate(fp, str(out(cfg, "footprints", f"{p['file_stem']}.geojson")),
                             accessMode="append", dstSRS="EPSG:4326", layerName="footprints")
    fp = None
    print("footprints.geojson written")


if __name__ == "__main__":
    main()
