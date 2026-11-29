"""Step 5: place names for the viewer's search box and map labels.

Downloads named places (city, town, village, suburb, hamlet, ...) from OpenStreetMap
through the Overpass API, keeps the ones inside the study area, and writes
  web_out/osm_places_raw.json   the raw download (re-used next time, so OSM is asked only once)
  web_out/places.geojson        name + place type per point, WGS84, for the viewer

Needs web_out/aoi/aoi_wgs84.geojson from step 3b.
Data: (c) OpenStreetMap contributors, ODbL. The viewer shows that credit.

    python scripts\\05_places.py             use the cached download if there is one
    python scripts\\05_places.py --refresh   download again from OpenStreetMap
"""
import json
import sys
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from corona.common import ogr, load_config, out  # noqa: E402

OVERPASS = "https://overpass-api.de/api/interpreter"
PLACE_TYPES = ["city", "town", "village", "suburb", "neighbourhood", "quarter", "hamlet", "locality"]


def load_aoi(cfg):
    path = out(cfg, "aoi", "aoi_wgs84.geojson")
    if not path.exists():
        sys.exit(f"Missing {path}. Run scripts\\03b_clip_aoi.py first.")
    ds = ogr.Open(str(path))
    lyr = ds.GetLayer(0)
    geom = None
    for f in lyr:
        g = f.GetGeometryRef().Clone()
        geom = g if geom is None else geom.Union(g)
    return geom


def download(aoi, raw_path, refresh):
    if raw_path.exists() and not refresh:
        print(f"Using cached download {raw_path.name} (add --refresh to download again)")
        return json.loads(raw_path.read_text(encoding="utf-8"))
    w, e, s, n = aoi.GetEnvelope()                      # OGR order: minX, maxX, minY, maxY
    types = "|".join(PLACE_TYPES)
    query = f"""[out:json][timeout:180];
node["place"~"^({types})$"]["name"]({s:.4f},{w:.4f},{n:.4f},{e:.4f});
out body;"""
    print(f"Asking OpenStreetMap for places in {s:.2f},{w:.2f} .. {n:.2f},{e:.2f} (can take a minute)")
    req = urllib.request.Request(OVERPASS, data=urllib.parse.urlencode({"data": query}).encode(),
                                 headers={"User-Agent": "corona1967-pipeline/1.0"})
    with urllib.request.urlopen(req, timeout=240) as r:
        data = json.loads(r.read().decode("utf-8"))
    raw_path.write_text(json.dumps(data), encoding="utf-8")
    return data


def main():
    cfg = load_config()
    aoi = load_aoi(cfg)
    data = download(aoi, out(cfg, "osm_places_raw.json"), "--refresh" in sys.argv)

    feats, seen, counts = [], set(), {}
    for el in data.get("elements", []):
        tags = el.get("tags", {})
        name = (tags.get("name:en") or tags.get("name") or "").strip()
        if not name:
            continue
        pt = ogr.Geometry(ogr.wkbPoint)
        pt.AddPoint_2D(el["lon"], el["lat"])
        if not pt.Within(aoi):
            continue
        key = (name.lower(), round(el["lon"], 3), round(el["lat"], 3))
        if key in seen:                                   # same place mapped twice
            continue
        seen.add(key)
        place = tags.get("place")
        props = {"name": name, "place": place}
        local = tags.get("name:gu") or (tags.get("name") if tags.get("name") != name else None)
        if local:
            props["name_local"] = local                     # e.g. the Gujarati spelling, also searchable later
        feats.append({"type": "Feature", "properties": props,
                      "geometry": {"type": "Point", "coordinates": [round(el["lon"], 5), round(el["lat"], 5)]}})
        counts[place] = counts.get(place, 0) + 1

    # bigger places first, so they win when labels compete for space
    rank = {t: i for i, t in enumerate(PLACE_TYPES)}
    feats.sort(key=lambda f: (rank.get(f["properties"]["place"], 99), f["properties"]["name"]))

    dst = out(cfg, "places.geojson")
    dst.write_text(json.dumps({"type": "FeatureCollection", "features": feats}, ensure_ascii=False),
                   encoding="utf-8")
    print(f"places.geojson: {len(feats)} places inside the study area")
    for t in PLACE_TYPES:
        if counts.get(t):
            print(f"  {t:<14}{counts[t]}")


if __name__ == "__main__":
    main()
