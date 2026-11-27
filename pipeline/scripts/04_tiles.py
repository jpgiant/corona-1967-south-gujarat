"""Step 4: mosaic COG -> MBTiles (zoom max..min) -> PMTiles, plus a size report.

Uses the Python package `pmtiles` (called as a library, so it works on Windows too).

    python scripts\04_tiles.py                 full run
    python scripts\04_tiles.py --convert-only  reuse an existing .mbtiles, only make the .pmtiles
"""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from corona.common import gdal, load_config, out, progress, write_json  # noqa: E402


def main():
    convert_only = "--convert-only" in sys.argv
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    cfg = load_config(args[0] if args else None)
    zmax = cfg["mosaic"]["max_zoom"]
    cog, mbt, pmt = out(cfg, "mosaic_cog.tif"), out(cfg, "corona1967.mbtiles"), out(cfg, "corona1967.pmtiles")
    pmt.unlink(missing_ok=True)
    if convert_only and not mbt.exists():
        sys.exit(f"{mbt} not found: run without --convert-only")
    if not convert_only:
        make_mbtiles(cfg, cog, mbt)

    from pmtiles.convert import mbtiles_to_pmtiles
    print(f"MBTiles -> PMTiles: {pmt}")
    mbtiles_to_pmtiles(str(mbt), str(pmt), zmax)
    report(cfg, cog, mbt, pmt)


def make_mbtiles(cfg, cog, mbt):
    tc, zmax = cfg["tiles"], cfg["mosaic"]["max_zoom"]
    mbt.unlink(missing_ok=True)
    # highest zoom straight from mosaic.vrt (lossless toned plates), not the JPEG COG:
    # compressing twice (JPEG then WebP) smears the film grain
    if cfg.get("aoi", {}).get("enabled"):
        # clipped to the study area by 03b_clip_aoi.py: band 1 grey, band 2 alpha (cutline + no data)
        src = out(cfg, "mosaic_aoi.vrt")
        if not src.exists():
            sys.exit(f"{src} not found: run scripts\\03b_clip_aoi.py first (or set [aoi] enabled = false)")
        bands = ["-b", "1", "-b", "2"]
    else:
        src = out(cfg, "mosaic.vrt")
        bands = ["-b", "1", "-b", "mask"]
    print(f"Tiling from {src.name}")
    gdal.Translate(str(mbt), str(src), format="MBTILES",
                   options=bands + ["-colorinterp", "gray,alpha"],
                   creationOptions=[f"TILE_FORMAT={tc['format']}", f"QUALITY={tc['quality']}",
                                    "ZOOM_LEVEL_STRATEGY=AUTO", "RESAMPLING=AVERAGE",
                                    "NAME=Corona KH-4 1967, South Gujarat", "TYPE=overlay",
                                    "DESCRIPTION=Declassified CORONA imagery (USGS EarthExplorer), georeferenced"],
                   callback=progress(f"z{zmax} tiles"))
    # lower zooms = overviews (each halves the resolution)
    ds = gdal.Open(str(mbt), gdal.GA_Update)
    factors = [2**i for i in range(1, zmax - tc["min_zoom"] + 1)]
    ds.BuildOverviews("AVERAGE", factors, callback=progress("overviews"))
    ds = None


def report(cfg, cog, mbt, pmt):
    with sqlite3.connect(mbt) as db:
        rows = db.execute("SELECT zoom_level, COUNT(*), SUM(LENGTH(tile_data)) FROM tiles GROUP BY zoom_level").fetchall()
    per_zoom = {z: dict(tiles=n, mb=round(b / 1e6, 1)) for z, n, b in rows}
    n = sum(r[1] for r in rows)
    b = sum(r[2] for r in rows)
    plates_gb = sum(p.stat().st_size for p in out(cfg, "plates", "x").parent.glob("*.tif")) / 1e9
    rep = dict(per_zoom=per_zoom, tiles=n, avg_tile_kb=round(b / n / 1e3, 1),
               pmtiles_gb=round(pmt.stat().st_size / 1e9, 2), per_plate_cogs_gb=round(plates_gb, 2),
               mosaic_cog_gb=round(cog.stat().st_size / 1e9, 2), r2_free_gb=10)
    write_json(out(cfg, "size_report.json"), rep)
    print(rep)


if __name__ == "__main__":
    main()
