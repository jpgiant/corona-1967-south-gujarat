"""Shared helpers: config, GDAL settings, plate table."""
from __future__ import annotations

import csv
import json
import tomllib
from pathlib import Path

from osgeo import gdal, ogr, osr

gdal.UseExceptions()
ogr.UseExceptions()
osr.UseExceptions()

ROOT = Path(__file__).resolve().parents[1]          # the pipeline/ folder

WEBMERC_ORIGIN = -20037508.342789244
TILE = 256


def zoom_res(z: int) -> float:
    """Web Mercator metres per pixel at zoom z (256-px tiles)."""
    return 2 * -WEBMERC_ORIGIN / (TILE * 2**z)


def load_config(path: str | Path | None = None) -> dict:
    path = Path(path) if path else ROOT / "config" / "config.toml"
    cfg = tomllib.loads(path.read_text(encoding="utf-8"))
    p = cfg["paths"]
    for k in ("export_dir", "out_dir", "plates_csv"):
        p[k] = (ROOT / p[k]).resolve()
    g = cfg.get("gdal", {})
    gdal.SetCacheMax(int(g.get("cachemax_mb", 2048)) * 1024 * 1024)
    gdal.SetConfigOption("GDAL_NUM_THREADS", str(g.get("threads", "ALL_CPUS")))
    gdal.SetConfigOption("GDAL_TIFF_INTERNAL_MASK", "YES")
    # Never write .aux.xml side files: the ArcGIS georeference lives in the source ones.
    gdal.SetConfigOption("GDAL_PAM_ENABLED", "NO")
    return cfg


def srs_3857() -> osr.SpatialReference:
    s = osr.SpatialReference()
    s.ImportFromEPSG(3857)
    s.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return s


def plates(cfg: dict, include_only: bool = True) -> list[dict]:
    with open(cfg["paths"]["plates_csv"], newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    if include_only:
        rows = [r for r in rows if r.get("include", "1").strip() in ("1", "yes", "true")]
    return rows


def out(cfg: dict, *parts: str) -> Path:
    p = cfg["paths"]["out_dir"].joinpath(*parts)
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def read_json(p: Path, default=None):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


def write_json(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, indent=1), encoding="utf-8")


def progress(label: str):
    def cb(frac, msg, data):
        pct = int(frac * 100)
        if pct % 10 == 0 and getattr(cb, "last", -1) != pct:
            cb.last = pct
            print(f"  {label}: {pct}%", flush=True)
        return 1
    return cb
