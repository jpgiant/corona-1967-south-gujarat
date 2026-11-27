"""Local tone balancing (a Wallis filter) for scanned film.

Corona plates are not just lighter or darker than each other: brightness also
drifts *within* a plate (film development, lens fall-off, haze, sea vs land).
One lookup table per plate cannot fix a drift, so seams stay visible.

The Wallis filter works on neighbourhoods instead. For every pixel it looks at
the mean and spread of grey values within ~radius_m, and rescales the pixel so
that neighbourhood ends up with the same mean and spread everywhere:

    out = (v - local_mean) * (target_sd / local_sd) + target_mean

Local statistics are computed on a coarse preview (fast, low memory) and
interpolated back to full resolution in strips of rows.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from osgeo import gdal


def _gauss_kernel(sigma: float) -> np.ndarray:
    r = max(1, int(3 * sigma))
    x = np.arange(-r, r + 1)
    k = np.exp(-0.5 * (x / sigma) ** 2)
    return k / k.sum()


def _blur(a: np.ndarray, sigma: float) -> np.ndarray:
    k = _gauss_kernel(sigma)
    a = np.apply_along_axis(lambda r: np.convolve(r, k, mode="same"), 1, a)
    return np.apply_along_axis(lambda c: np.convolve(c, k, mode="same"), 0, a)


def local_stats(tif: Path, radius_m: float, preview_m: float = 60.0):
    """Mean and std of valid pixels within ~radius_m, on a coarse grid.

    Uses normalised convolution: blur(values*mask) / blur(mask), so the plate's
    no-data surroundings do not drag the edge statistics towards 0.
    """
    ds = gdal.Open(str(tif))
    b = ds.GetRasterBand(1)
    gt = ds.GetGeoTransform()
    f = max(1, int(preview_m / gt[1]))
    w, h = max(2, ds.RasterXSize // f), max(2, ds.RasterYSize // f)
    a = b.ReadAsArray(buf_xsize=w, buf_ysize=h, resample_alg=gdal.GRIORA_Average).astype(np.float64)
    m = (a > 0).astype(np.float64)
    sigma = radius_m / (gt[1] * ds.RasterXSize / w)
    wsum = _blur(m, sigma) + 1e-6
    mean = _blur(a * m, sigma) / wsum
    var = _blur(a * a * m, sigma) / wsum - mean**2
    sd = np.sqrt(np.clip(var, 1.0, None))
    valid = a[m > 0]
    return mean.astype(np.float32), sd.astype(np.float32), float(valid.mean()), float(valid.std())


def _interp_rows(grid: np.ndarray, rows: np.ndarray, H: int, W: int) -> np.ndarray:
    """Bilinear interpolation of a coarse grid onto full-res rows x W columns."""
    gh, gw = grid.shape
    gy = np.clip((rows + 0.5) * gh / H - 0.5, 0, gh - 1)
    gx = np.clip((np.arange(W) + 0.5) * gw / W - 0.5, 0, gw - 1)
    y0 = np.floor(gy).astype(int)
    y1 = np.minimum(y0 + 1, gh - 1)
    fy = (gy - y0)[:, None].astype(np.float32)
    x0 = np.floor(gx).astype(int)
    x1 = np.minimum(x0 + 1, gw - 1)
    fx = (gx - x0)[None, :].astype(np.float32)
    top = grid[y0][:, x0] * (1 - fx) + grid[y0][:, x1] * fx
    bot = grid[y1][:, x0] * (1 - fx) + grid[y1][:, x1] * fx
    return top * (1 - fy) + bot * fy



def wallis(src: Path, dst: Path, target_mean: float, target_sd: float, radius_m: float,
           strength: float, max_gain: float, rows_per_strip: int = 256) -> None:
    mean, sd, _, _ = local_stats(src, radius_m)
    ds = gdal.Open(str(src))
    W, H = ds.RasterXSize, ds.RasterYSize
    b = ds.GetRasterBand(1)
    out = gdal.GetDriverByName("GTiff").Create(
        str(dst), W, H, 1, gdal.GDT_Byte,
        ["TILED=YES", "BLOCKXSIZE=512", "BLOCKYSIZE=512", "COMPRESS=DEFLATE", "PREDICTOR=2",
         "BIGTIFF=IF_SAFER", "NUM_THREADS=ALL_CPUS"])
    out.SetGeoTransform(ds.GetGeoTransform())
    out.SetProjection(ds.GetProjection())
    ob = out.GetRasterBand(1)
    ob.SetNoDataValue(0)
    for r0 in range(0, H, rows_per_strip):
        n = min(rows_per_strip, H - r0)
        v = b.ReadAsArray(0, r0, W, n).astype(np.float32)
        rows = np.arange(r0, r0 + n)
        mu = _interp_rows(mean, rows, H, W)
        s = _interp_rows(sd, rows, H, W)
        gain = np.clip(target_sd / s, 1 / max_gain, max_gain)
        t = (v - mu) * gain + target_mean
        t = strength * t + (1 - strength) * v
        res = np.clip(np.round(t), 1, 255).astype(np.uint8)
        res[v == 0] = 0
        ob.WriteArray(res, 0, r0)
    out.FlushCache()
    out = None
