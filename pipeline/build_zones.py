"""Build scenic zones (GeoJSON) for one city from its OSM extract.

Zones are used as GraphHopper custom-model `areas` (see docs/ARCHITECTURE.md §4-5):
  parks      leisure=park/garden, landuse=forest, natural=wood (+ small buffer)
  water      rivers, canals, lakes (buffered so the riverside quais count)
  viewpoint  tourism=viewpoint (buffered)
  local      100 m grid cells with the most independent cafés, bakeries, markets, ...
  busy       10 m either side of trunk/primary/secondary roads (a PENALTY zone).
             Needed because Paris maps most pavements as separate footways, so
             road_class alone can't tell a pavement on a boulevard from a quiet path.

Usage: uv run python -m pipeline.build_zones --city paris
Also writes named highlights (landmarks, viewpoints, bridges, parks, markets)
used to tell the user what a route passes.

Output: data/<city>/zones.geojson, data/<city>/highlights.geojson
        (ODbL, derived from OpenStreetMap)
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

import osmium
import yaml
from pyproj import Transformer
from shapely import wkb
from shapely.geometry import box, mapping
import numpy as np
import shapely
from shapely.ops import unary_union

ROOT = Path(__file__).resolve().parent.parent

# Metres. Buffers make a street *next to* a park or river count as scenic.
PARK_BUFFER = 15
WATER_BUFFER = 40
VIEWPOINT_BUFFER = 60
LOCAL_CELL = 100
LOCAL_TOP_SHARE = 0.15  # keep the densest 15% of non-empty cells
MIN_PARK_AREA = 2_000  # m², ignore tiny lawns
SIMPLIFY = 5  # m
BUSY_BUFFER = 10
BUSY_HIGHWAYS = {"trunk", "trunk_link", "primary", "primary_link", "secondary", "secondary_link"}

# Independent "local life" POIs (only counted when they have no brand tag).
LOCAL_AMENITY = {"cafe", "bar", "pub", "restaurant", "ice_cream", "marketplace"}
LOCAL_SHOP = {
    "bakery", "pastry", "cheese", "wine", "butcher", "deli", "greengrocer",
    "books", "florist", "chocolate", "confectionery", "antiques", "art",
    "second_hand", "coffee", "tea", "seafood", "spices", "music", "gift",
}


def is_park(tags) -> bool:
    return (
        tags.get("leisure") in {"park", "garden"}
        or tags.get("landuse") == "forest"
        or tags.get("natural") == "wood"
    ) and tags.get("access") not in {"private", "no"}


def is_water(tags) -> bool:
    return (
        tags.get("natural") == "water"
        or tags.get("waterway") in {"riverbank", "canal", "dock"}
        or tags.get("water") in {"river", "canal", "lake", "pond", "basin"}
    )


MIN_HIGHLIGHT_PARK = 10_000  # m²


def highlight_kind(tags) -> str | None:
    """Kind of named highlight, or None. Needs a name."""
    if "name" not in tags:
        return None
    t = tags.get
    if t("tourism") in {"attraction", "viewpoint", "museum"}:
        return t("tourism")
    if t("man_made") == "bridge":
        return "bridge"
    if t("historic") in {"monument", "castle", "building", "church", "city_gate"} or (
        t("historic") and "wikidata" in tags
    ):
        return "historic"
    if t("amenity") == "place_of_worship" and "wikidata" in tags:
        return "place_of_worship"
    if t("amenity") == "marketplace":
        return "market"
    if t("leisure") in {"park", "garden"}:
        return "park"
    if t("waterway") == "canal":
        return "canal"
    return None


def is_local(tags) -> bool:
    if "brand" in tags or "brand:wikidata" in tags:
        return False
    return tags.get("amenity") in LOCAL_AMENITY or tags.get("shop") in LOCAL_SHOP


class Collector(osmium.SimpleHandler):
    def __init__(self) -> None:
        super().__init__()
        self.wkb = osmium.geom.WKBFactory()
        self.parks, self.water, self.viewpoints, self.local_pts = [], [], [], []
        self.busy = []
        self.highlights = []  # (geometry, props)

    def _highlight(self, tags, geom):
        kind = highlight_kind(tags)
        if kind:
            self.highlights.append(
                (geom, {"name": tags["name"], "kind": kind, "wikidata": tags.get("wikidata")})
            )

    def _point(self, n):
        return wkb.loads(self.wkb.create_point(n), hex=True)

    def node(self, n):
        t = n.tags
        if "name" in t and highlight_kind(t):
            self._highlight(t, self._point(n))
        if t.get("tourism") == "viewpoint":
            self.viewpoints.append(self._point(n))
        elif is_local(t):
            self.local_pts.append(self._point(n))

    def way(self, w):
        if w.tags.get("highway") in BUSY_HIGHWAYS and w.tags.get("tunnel") not in {"yes", "building_passage"}:
            try:
                self.busy.append(wkb.loads(self.wkb.create_linestring(w), hex=True))
            except osmium.InvalidLocationError:
                pass
        # Linear canals/rivers (the river area itself comes through area()).
        if w.tags.get("waterway") in {"canal", "river"}:
            try:
                line = wkb.loads(self.wkb.create_linestring(w), hex=True)
            except osmium.InvalidLocationError:
                return
            self.water.append(line)
            if w.tags.get("waterway") == "canal":
                self._highlight(w.tags, line)

    def area(self, a):
        t = a.tags
        park, water, local = is_park(t), is_water(t), is_local(t)
        hl = "name" in t and highlight_kind(t) is not None
        if not (park or water or local or hl):
            return
        try:
            geom = wkb.loads(self.wkb.create_multipolygon(a), hex=True)
        except (RuntimeError, osmium.InvalidLocationError):
            return
        if hl:
            self._highlight(t, geom)
        if park:
            self.parks.append(geom)
        elif water:
            self.water.append(geom)
        elif local:
            self.local_pts.append(geom.representative_point())


def build(city: str) -> Path:
    cfg = yaml.safe_load((ROOT / "cities" / f"{city}.yaml").read_text())
    pbf = ROOT / "data" / f"{city}.osm.pbf"
    c = Collector()
    c.apply_file(str(pbf), locations=True)

    # Work in a metric CRS (UTM zone from the city centre).
    min_lon, min_lat, max_lon, max_lat = map(float, cfg["bbox"].split(","))
    lon0, lat0 = (min_lon + max_lon) / 2, (min_lat + max_lat) / 2
    epsg = (32600 if lat0 >= 0 else 32700) + int((lon0 + 180) // 6) + 1
    fwd = Transformer.from_crs(4326, epsg, always_xy=True)
    inv = Transformer.from_crs(epsg, 4326, always_xy=True)

    def to_m(*args):
        return fwd.transform(*args)

    def transform(func, geom):
        tr = fwd if func is to_m else inv
        return shapely.transform(geom, lambda xy: np.column_stack(tr.transform(xy[:, 0], xy[:, 1])))

    def to_deg(*args):
        return inv.transform(*args)
    clip = transform(to_m, box(min_lon, min_lat, max_lon, max_lat))

    def prep(geoms, buffer, min_area=0.0):
        out = []
        for g in geoms:
            gm = transform(to_m, g)
            if min_area and gm.area < min_area:
                continue
            out.append(gm.buffer(buffer))
        if not out:
            return None
        return unary_union(out).intersection(clip).simplify(SIMPLIFY)

    zones = {
        "parks": prep(c.parks, PARK_BUFFER, MIN_PARK_AREA),
        "water": prep(c.water, WATER_BUFFER),
        "viewpoint": prep(c.viewpoints, VIEWPOINT_BUFFER),
        "busy": prep(c.busy, BUSY_BUFFER),
    }

    # Local life: count independent POIs per grid cell, keep the densest cells.
    cells = Counter()
    for p in c.local_pts:
        x, y = to_m(p.x, p.y)
        cells[(int(x // LOCAL_CELL), int(y // LOCAL_CELL))] += 1
    if cells:
        counts = sorted(cells.values(), reverse=True)
        threshold = counts[max(0, int(len(counts) * LOCAL_TOP_SHARE) - 1)]
        dense = [
            box(i * LOCAL_CELL, j * LOCAL_CELL, (i + 1) * LOCAL_CELL, (j + 1) * LOCAL_CELL)
            for (i, j), n in cells.items()
            if n >= threshold
        ]
        zones["local"] = unary_union(dense).intersection(clip).simplify(SIMPLIFY)
        print(f"local: {len(c.local_pts)} independent POIs, threshold {threshold}/cell")

    features = []
    for zid, geom in zones.items():
        if geom is None or geom.is_empty:
            continue
        g = mapping(transform(to_deg, geom))
        g = json.loads(json.dumps(g), parse_float=lambda s: round(float(s), 6))
        features.append({"type": "Feature", "id": zid, "properties": {}, "geometry": g})
        n_pts = len(shapely.get_coordinates(geom))
        print(f"{zid:10s} {geom.area / 1e6:6.2f} km²  {n_pts} vertices")

    # Highlights: keep geometry (simplified) so "passes the park" works for big parks.
    hl_features, seen = [], set()
    clip_deg = box(min_lon, min_lat, max_lon, max_lat)
    for geom, props in c.highlights:
        if not geom.intersects(clip_deg):
            continue
        gm = transform(to_m, geom)
        if props["kind"] == "park" and gm.area < MIN_HIGHLIGHT_PARK:
            continue
        key = (props["name"], props["kind"], round(gm.centroid.x, -2), round(gm.centroid.y, -2))
        if key in seen:
            continue
        seen.add(key)
        g = mapping(transform(to_deg, gm.simplify(SIMPLIFY)))
        g = json.loads(json.dumps(g), parse_float=lambda s: round(float(s), 6))
        hl_features.append({"type": "Feature", "properties": props, "geometry": g})
    hl_out = ROOT / "data" / city / "highlights.geojson"
    hl_out.parent.mkdir(parents=True, exist_ok=True)
    hl_out.write_text(json.dumps({"type": "FeatureCollection", "features": hl_features}))
    kinds = Counter(f["properties"]["kind"] for f in hl_features)
    print(f"highlights: {len(hl_features)} {dict(kinds)}")

    out = ROOT / "data" / city / "zones.geojson"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"type": "FeatureCollection", "features": features}))
    print(f"wrote {out} ({out.stat().st_size / 1e6:.2f} MB)")
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--city", default="paris")
    build(ap.parse_args().city)
