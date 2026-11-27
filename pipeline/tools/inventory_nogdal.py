"""Header-only inventory WITHOUT GDAL (numpy only). Used once to audit the export;
the pipeline's 01_inventory.py does the same with GDAL. Usage:
    python tools/inventory_nogdal.py <export_dir> <out.csv>
"""
import csv, glob, json, math, os, struct, sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from corona.esri_xform import read_esri_georef, gcp_hull, inside_hull, warp_points  # noqa

ORIGIN = -20037508.342789244

def tiff_tags(fn, want):
    f = open(fn, 'rb'); e = '<' if f.read(2) == b'II' else '>'
    ver = struct.unpack(e + 'H', f.read(2))[0]; big = ver == 43
    if big: f.read(4); off = struct.unpack(e + 'Q', f.read(8))[0]
    else: off = struct.unpack(e + 'I', f.read(4))[0]
    f.seek(off); n = struct.unpack(e + ('Q' if big else 'H'), f.read(8 if big else 2))[0]
    es = 20 if big else 12; ent = f.read(n * es); out = {}
    T = {1: ('B', 1), 2: ('s', 1), 3: ('H', 2), 4: ('I', 4), 12: ('d', 8), 16: ('Q', 8)}
    for i in range(n):
        b = ent[i * es:(i + 1) * es]; tag, typ = struct.unpack(e + 'HH', b[:4])
        if tag not in want: continue
        cnt = struct.unpack(e + ('Q' if big else 'I'), b[4:12] if big else b[4:8])[0]
        fmt, sz = T.get(typ, ('B', 1)); tot = sz * cnt; inl = b[12:20] if big else b[8:12]
        if tot <= len(inl): data = inl[:tot]
        else:
            p = struct.unpack(e + ('Q' if big else 'I'), inl)[0]; f.seek(p); data = f.read(tot)
        out[tag] = data.rstrip(b'\0').decode() if typ == 2 else struct.unpack(e + fmt * cnt, data)
    return out

def main(exp, out_csv):
    rows, cells_all = [], set(); tile_m = 2 * -ORIGIN / 2**16
    for fn in sorted(glob.glob(os.path.join(exp, '*.tif'))):
        t = tiff_tags(fn, {256, 257, 258, 259, 322, 323, 325, 33550, 33922, 34735, 42113})
        w, h, tw, th = t[256][0], t[257][0], t[322][0], t[323][0]
        sx = t[33550][0]; x0, y0 = t[33922][3], t[33922][4]
        gt = (x0, sx, 0, y0, 0, -sx)
        nx, ny = math.ceil(w / tw), math.ceil(h / th)
        bc = np.array(t[325]).reshape(ny, nx); empty = bc.min()
        jj, ii = np.nonzero(bc > max(empty * 3, 1024))
        offs = np.array([[.5, .5], [0, 0], [1, 0], [0, 1], [1, 1]])
        px = ((ii[:, None] + offs[None, :, 0]) * tw).ravel(); ln = ((jj[:, None] + offs[None, :, 1]) * th).ravel()
        gk = t.get(34735, ()); epsg = None
        for k in range(4, len(gk), 4):
            if gk[k] in (3072, 2048) and gk[k + 1] == 0: epsg = gk[k + 3]
        g = read_esri_georef(fn, gt)
        hull = gcp_hull(g); ins = inside_hull(hull, px, ln)
        X, Y = warp_points(g, px[ins], ln[ins])
        cx, cy = hull.mean(0); xs, ys = warp_points(g, [cx, cx + 100, cx], [cy, cy, cy + 100])
        res = math.sqrt(abs((xs[1] - xs[0]) * (ys[2] - ys[0]) - (xs[2] - xs[0]) * (ys[1] - ys[0]))) / 100
        lat = math.degrees(2 * math.atan(math.exp(Y.mean() / 6378137)) - math.pi / 2)
        cells = set(zip(((X - ORIGIN) // tile_m).astype(int), ((-ORIGIN - Y) // tile_m).astype(int)))
        # where the uncovered data would land if extrapolated (to see what is lost)
        Xo, Yo = warp_points(g, px[~ins], ln[~ins]) if (~ins).any() else (np.array([]), np.array([]))
        lonlat = lambda x, y: (round(math.degrees(x / 6378137), 4), round(math.degrees(2 * math.atan(math.exp(y / 6378137)) - math.pi / 2), 4))
        lo0, la0 = lonlat(X.min(), Y.min()); lo1, la1 = lonlat(X.max(), Y.max())
        flags = ['no CRS in GeoTIFF' if not epsg else '', 'stored position = raw scan coords' if sx < 0.01 else '',
                 'ArcGIS georeference stored in .aux.xml only (pixels not rectified)',
                 f'GCPs surround only {ins.mean():.0%} of data' if ins.mean() < 0.9 else '']
        rows.append(dict(file=os.path.basename(fn), width=w, height=h, bits=t[258][0], compression={5: 'LZW'}.get(t[259][0], t[259][0]),
            block=f'{tw}x{th}', nodata=t.get(42113, ''), crs_epsg_in_tiff=epsg or 'none', stored_pixel=round(sx, 4),
            size_mb=round(os.path.getsize(fn) / 1e6, 1), gcps=len(g.gcps), poly_order=g.order, affine_steps=g.n_affine_steps,
            rmse_ground_m=round(g.rmse_ground_m, 1), max_resid_ground_m=round(g.max_resid_ground_m, 1),
            gcp_coverage=round(float(ins.mean()), 2), rectified_pixel_m_3857=round(res, 2), ground_pixel_m=round(res * math.cos(math.radians(lat)), 2),
            xmin=round(X.min()), ymin=round(Y.min()), xmax=round(X.max()), ymax=round(Y.max()),
            lon_min=lo0, lat_min=la0, lon_max=lo1, lat_max=la1, z16_tiles=len(cells), flags='; '.join(f for f in flags if f)))
        cells_all |= cells
        print(rows[-1]['file'], rows[-1]['gcps'], rows[-1]['rmse_ground_m'], rows[-1]['gcp_coverage'], rows[-1]['ground_pixel_m'], flush=True)
    with open(out_csv, 'w', newline='') as f:
        wr = csv.DictWriter(f, fieldnames=list(rows[0])); wr.writeheader(); wr.writerows(rows)
    per, c = {}, cells_all
    for z in range(16, 7, -1):
        per[z] = len(c); c = {(x // 2, y // 2) for x, y in c}
    print(json.dumps(dict(tiles_per_zoom=per, total=sum(per.values()))))

if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])
