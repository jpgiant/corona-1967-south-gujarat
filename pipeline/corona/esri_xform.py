"""Read the georeferencing that ArcGIS Pro stores in a raster's .aux.xml.

When you georeference in ArcGIS Pro and press "Save" (not "Save as New"), the
pixels are NOT resampled. Pro writes a <GeodataXform> into <raster>.aux.xml and
applies it on the fly. GDAL ignores that block, so to GDAL the raster sits at
its old (pre-georeferencing) position.

The block is a chain of transforms: zero or more first-order (affine) steps
from earlier rough moves/scales, then one polynomial fitted to control points
(SourceGCPs -> TargetGCPs). We compose the affine steps with the raster's
geotransform, convert each SourceGCP back to pixel/line, and hand the GCPs to
gdalwarp with the same polynomial order. Same points + same least-squares
model = the same placement you see in ArcGIS.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

_DOUBLES = re.compile(r"<Double>([^<]*)</Double>")


@dataclass
class EsriGeoref:
    order: int                       # polynomial order of the GCP fit (1-3)
    gcps: np.ndarray                 # (n, 4): pixel, line, X, Y  (X/Y in EPSG:3857)
    n_affine_steps: int
    rmse_3857: float = math.nan      # RMS of fit residuals, Web Mercator units
    rmse_ground_m: float = math.nan  # same, scaled to true ground metres
    max_resid_ground_m: float = math.nan
    resid_ground_m: list[float] = field(default_factory=list)


def _block(text: str, tag: str) -> list[float] | None:
    m = re.search(rf"<{tag}[ >](.*?)</{tag}>", text, re.S)
    return [float(v) for v in _DOUBLES.findall(m.group(1))] if m else None


def _parse_steps(aux_text: str) -> list[dict]:
    text = re.sub(r"<SpatialReference.*?</SpatialReference>", "", aux_text, flags=re.S)
    m = re.search(r'<GeodataXform xsi:type="typens:(\w+)".*?</GeodataXform>', text, re.S)
    if not m:
        return []
    body = m.group(0)
    if m.group(1) == "CompositeXform":
        parts = [(t, b) for _, t, b in
                 re.findall(r'<XF_(\d+) xsi:type="typens:(\w+)">(.*?)</XF_\1>', body, re.S)]
    else:
        parts = [(m.group(1), body)]
    steps = []
    for typ, b in parts:
        if typ != "PolynomialXform":
            raise ValueError(f"Unsupported ESRI transform type {typ!r} (only polynomial is handled)")
        order = int(re.search(r"<PolynomialOrder>(\d)", b).group(1))
        steps.append(dict(order=order, cx=_block(b, "CoeffX"), cy=_block(b, "CoeffY"),
                          src=_block(b, "SourceGCPs"), tgt=_block(b, "TargetGCPs")))
    return steps


def poly_terms(x: np.ndarray, y: np.ndarray, order: int) -> np.ndarray:
    return np.stack([x**i * y**(k - i) for k in range(order + 1) for i in range(k, -1, -1)], 1)


def fit_poly(src: np.ndarray, tgt: np.ndarray, order: int):
    """Least-squares polynomial src -> tgt. Coordinates are centred and scaled first:
    raw Web Mercator values (~8e6) cubed overflow double precision's useful range."""
    mu_s, sd_s = src.mean(0), src.std(0) + 1e-12
    mu_t = tgt.mean(0)
    n = (src - mu_s) / sd_s
    T = poly_terms(n[:, 0], n[:, 1], order)
    cx, *_ = np.linalg.lstsq(T, tgt[:, 0] - mu_t[0], rcond=None)
    cy, *_ = np.linalg.lstsq(T, tgt[:, 1] - mu_t[1], rcond=None)

    def make(c, m):
        def f(p):
            q = (np.asarray(p, float) - mu_s) / sd_s
            return poly_terms(q[:, 0], q[:, 1], order) @ c + m
        return f
    return make(cx, mu_t[0]), make(cy, mu_t[1])


def read_esri_georef(tif: str | Path, geotransform: tuple[float, ...]) -> EsriGeoref | None:
    """Return GCPs in pixel/line space, or None if the raster has no ESRI transform.

    geotransform: GDAL 6-tuple of the raster as stored (from .tfw / GeoTIFF tags).
    """
    aux = Path(str(tif) + ".aux.xml")
    if not aux.exists():
        return None
    steps = _parse_steps(aux.read_text(encoding="utf-8", errors="replace"))
    if not steps:
        return None

    gt = geotransform
    M = np.array([[gt[1], gt[2], gt[0]], [gt[4], gt[5], gt[3]], [0, 0, 1.0]])  # pixel -> native
    poly = None
    for s in steps:
        if s["src"] is not None:          # the GCP-fitted step
            if poly is not None:
                raise ValueError("More than one GCP step in transform chain")
            poly = s
            continue
        if poly is not None:
            raise ValueError("Affine step after the GCP step is not supported")
        if s["order"] != 1:
            raise ValueError("Non-affine step without GCPs is not supported")
        A = np.array([[s["cx"][1], s["cx"][2], s["cx"][0]],
                      [s["cy"][1], s["cy"][2], s["cy"][0]], [0, 0, 1.0]])
        M = A @ M                          # chain is applied in XF_0, XF_1, ... order
    if poly is None:                       # only affine steps: express as 4 corner GCPs
        raise ValueError("Transform without GCPs: export with 'Save as New' in ArcGIS instead")

    src = np.array(poly["src"]).reshape(-1, 2)
    tgt = np.array(poly["tgt"]).reshape(-1, 2)
    inv = np.linalg.inv(M)
    pl = (inv @ np.c_[src, np.ones(len(src))].T)[:2].T
    gcps = np.c_[pl, tgt]

    order = poly["order"]
    fx, fy = fit_poly(src, tgt, order)
    r = np.hypot(fx(src) - tgt[:, 0], fy(src) - tgt[:, 1])
    lat = math.degrees(2 * math.atan(math.exp(tgt[:, 1].mean() / 6378137)) - math.pi / 2)
    k = math.cos(math.radians(lat))       # Web Mercator scale factor at this latitude
    rmse = float(np.sqrt((r**2).mean()))
    return EsriGeoref(order=order, gcps=gcps, n_affine_steps=len(steps) - 1,
                      rmse_3857=rmse, rmse_ground_m=rmse * k,
                      max_resid_ground_m=float(r.max()) * k,
                      resid_ground_m=[round(float(v) * k, 2) for v in r])


def warp_points(georef: EsriGeoref, pixel: np.ndarray, line: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Map pixel/line to EPSG:3857 with the fitted polynomial (for previews/estimates)."""
    g = georef.gcps
    fx, fy = fit_poly(g[:, :2], g[:, 2:], georef.order)
    pts = np.c_[np.asarray(pixel, float).ravel(), np.asarray(line, float).ravel()]
    return fx(pts), fy(pts)


def gcp_hull(georef: EsriGeoref) -> np.ndarray:
    """Convex hull of the GCPs in pixel/line space (counter-clockwise, monotone chain).

    A 3rd-order polynomial is only trustworthy inside the area its control points
    surround; outside it, it bends away fast. We keep only that area.
    """
    pts = sorted(map(tuple, georef.gcps[:, :2]))

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower, upper = [], []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return np.array(lower[:-1] + upper[:-1])


def inside_hull(hull: np.ndarray, px, ln) -> np.ndarray:
    px, ln = np.asarray(px, float), np.asarray(ln, float)
    ok = np.ones(px.shape, bool)
    for (x0, y0), (x1, y1) in zip(hull, np.roll(hull, -1, axis=0)):
        ok &= (x1 - x0) * (ln - y0) - (y1 - y0) * (px - x0) >= 0
    return ok


def hull_in_target(georef: EsriGeoref, step_px: float = 200) -> np.ndarray:
    """GCP hull mapped to EPSG:3857, densified so curved edges stay accurate. Closed ring."""
    h = gcp_hull(georef)
    ring = []
    for a, b in zip(h, np.roll(h, -1, axis=0)):
        n = max(1, int(np.hypot(*(b - a)) // step_px))
        t = np.linspace(0, 1, n, endpoint=False)[:, None]
        ring.append(a + t * (b - a))
    ring = np.vstack(ring + [h[:1]])
    X, Y = warp_points(georef, ring[:, 0], ring[:, 1])
    return np.c_[X, Y]
