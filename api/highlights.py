"""Find named highlights a route passes (within PASS_DISTANCE_M), in walking order."""

from __future__ import annotations

import json
from dataclasses import dataclass

import shapely
from shapely.geometry import LineString, shape
from shapely.ops import nearest_points
from shapely.strtree import STRtree

from api.scenic import ROOT, Zones

PASS_DISTANCE_M = 40
MAX_HIGHLIGHTS = 20
# Shown first when trimming to MAX_HIGHLIGHTS; then famous (has wikidata) first.
KIND_RANK = {
    "attraction": 0, "viewpoint": 0, "bridge": 1, "museum": 1, "historic": 2,
    "place_of_worship": 2, "canal": 2, "park": 3, "market": 3,
}


@dataclass
class Highlight:
    name: str
    kind: str
    wikidata: str | None
    lon: float
    lat: float
    along_m: float  # distance from start where you pass it


class Highlights:
    def __init__(self, geojson: dict, zones: Zones):
        self.zones = zones
        self.props, geoms = [], []
        for f in geojson["features"]:
            g = zones._tr(shape(f["geometry"]), zones.fwd)
            geoms.append(g)
            self.props.append(f["properties"])
        self.geoms = geoms
        self.tree = STRtree(geoms)

    def along(self, coords: list[list[float]]) -> list[Highlight]:
        line = LineString([self.zones.to_m(c) for c in coords])
        idx = self.tree.query(line, predicate="dwithin", distance=PASS_DISTANCE_M)
        found: dict[str, Highlight] = {}
        for i in idx:
            p, g = self.props[i], self.geoms[i]
            # Where along the route you are closest to it.
            near_on_line, _ = nearest_points(line, g)
            along = line.project(near_on_line)
            pt = g.representative_point()
            lon, lat = self.zones.inv.transform(pt.x, pt.y)
            h = Highlight(p["name"], p["kind"], p.get("wikidata"), round(lon, 6), round(lat, 6), round(along))
            prev = found.get(h.name)
            if prev is None or KIND_RANK.get(h.kind, 9) < KIND_RANK.get(prev.kind, 9):
                found[h.name] = h
        return spread(list(found.values()), line.length)

    def count(self, coords) -> int:
        line = LineString([self.zones.to_m(c) for c in coords])
        idx = self.tree.query(line, predicate="dwithin", distance=PASS_DISTANCE_M)
        return len({self.props[i]["name"] for i in idx})


def _rank(h: Highlight):
    return (KIND_RANK.get(h.kind, 9), h.wikidata is None)


def spread(hs: list[Highlight], length_m: float, limit: int = MAX_HIGHLIGHTS) -> list[Highlight]:
    """Pick up to `limit` highlights spread along the route.

    First the best one in each of `limit` equal stretches of the route, then
    fill any free slots with the best remaining ones. Result is in walking order.
    """
    if len(hs) <= limit:
        return sorted(hs, key=lambda h: h.along_m)
    stretch = max(length_m / limit, 1.0)
    best: dict[int, Highlight] = {}
    for h in sorted(hs, key=_rank):
        best.setdefault(min(int(h.along_m // stretch), limit - 1), h)
    chosen = list(best.values())
    rest = [h for h in sorted(hs, key=_rank) if h not in chosen]
    chosen += rest[: limit - len(chosen)]
    return sorted(chosen, key=lambda h: h.along_m)


def load_highlights(city: str, zones: Zones) -> Highlights:
    return Highlights(json.loads((ROOT / "data" / city / "highlights.geojson").read_text()), zones)
