"""Scenic routing core: shortest route, scenic route, detour cap.

Used by the golden-route runner now and by the FastAPI app in M3.
See docs/ARCHITECTURE.md §3 (request flow) and §4 (cost model).

Two tricks keep it fast and useful:
- Zones are clipped to the detour ellipse before being sent to GraphHopper.
  Any route no longer than the budget stays inside the ellipse with foci A and B
  and major axis = budget, so nothing outside it can matter. Smaller polygons
  make GraphHopper's per-edge area checks much cheaper.
- Several "strengths" are tried in parallel; the most scenic route that fits
  the detour budget wins.
"""

from __future__ import annotations

import asyncio
import copy
import json
import math
import os
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import httpx
import yaml
import numpy as np
import shapely
from pyproj import Transformer
from shapely import affinity
from shapely.geometry import Point, mapping, shape

ROOT = Path(__file__).resolve().parent.parent
GH_URL = os.environ.get("GH_URL", "http://localhost:8989")

# Candidates, most scenic first: (penalty strength k, distance_influence).
# Strength k raises every penalty factor p to p**k, so k=3 means "try much harder"
# and k=0.5 is a gentle fallback for trips where even k=1 is over budget.
LADDER: tuple[tuple[float, float], ...] = ((3, 0), (2, 0), (1, 0), (1, 30), (0.5, 60))
SCENIC_ZONES = ("parks", "water", "viewpoint", "local")
ELLIPSE_MARGIN_M = 150  # small safety margin around the ellipse


@dataclass
class Route:
    distance_m: float
    duration_s: float
    coordinates: list[list[float]]  # [lon, lat]
    rank: int | None = None  # index in LADDER; lower = more scenic
    # GraphHopper path details: [[from_index, to_index, road_class], ...]
    road_class: list = field(default_factory=list)


@dataclass
class ScenicResult:
    shortest: Route
    scenic: Route | None  # None if no candidate fits the budget
    budget_m: float


class Zones:
    """City zones held in a metric CRS, clipped per request."""

    def __init__(self, geojson: dict, epsg: int):
        self.fwd = Transformer.from_crs(4326, epsg, always_xy=True)
        self.inv = Transformer.from_crs(epsg, 4326, always_xy=True)
        self.zones = {}
        for f in geojson["features"]:
            g = self._tr(shape(f["geometry"]), self.fwd)
            shapely.prepare(g)
            self.zones[f["id"]] = g

    @staticmethod
    def _tr(geom, tr):
        return shapely.transform(geom, lambda xy: np.column_stack(tr.transform(xy[:, 0], xy[:, 1])))

    def to_m(self, lonlat):
        return self.fwd.transform(*lonlat)

    def ellipse(self, a, b, major_axis_m: float):
        """Metric ellipse with foci A, B: every path from A to B no longer than
        major_axis_m stays inside it."""
        (ax, ay), (bx, by) = self.to_m(a), self.to_m(b)
        c = math.hypot(bx - ax, by - ay) / 2  # focal half-distance
        semi_major = max(major_axis_m / 2, c) + ELLIPSE_MARGIN_M
        semi_minor = math.sqrt(max(semi_major**2 - c**2, 1.0))
        e = Point(0, 0).buffer(1, quad_segs=16)
        e = affinity.scale(e, semi_major, semi_minor)
        e = affinity.rotate(e, math.atan2(by - ay, bx - ax), use_radians=True)
        return affinity.translate(e, (ax + bx) / 2, (ay + by) / 2)

    def reachable(self, points: list, budget_m: float):
        """Area a route through `points` within budget_m can reach.

        Each leg i can be at most budget - (straight-line length of the other
        legs) long, so it stays in that leg's ellipse. The union is the bound.
        """
        straight = [
            math.dist(self.to_m(p), self.to_m(q)) for p, q in zip(points, points[1:])
        ]
        total = sum(straight)
        return shapely.union_all(
            [
                self.ellipse(p, q, budget_m - (total - straight[i]))
                for i, (p, q) in enumerate(zip(points, points[1:]))
            ]
        )

    def clipped(self, points: list, budget_m: float) -> dict:
        """GeoJSON FeatureCollection of zones a route within budget can reach."""
        region = self.reachable(points, budget_m)
        features = []
        for zid, g in self.zones.items():
            part = g.intersection(region)
            if part.is_empty:
                continue
            geom = json.loads(json.dumps(mapping(self._tr(part, self.inv))), parse_float=lambda s: round(float(s), 6))
            features.append({"type": "Feature", "id": zid, "properties": {}, "geometry": geom})
        return {"type": "FeatureCollection", "features": features}


@lru_cache
def load_zones(city: str) -> Zones:
    cfg = yaml.safe_load((ROOT / "cities" / f"{city}.yaml").read_text())
    cfg_bbox = list(map(float, cfg["bbox"].split(",")))
    lon0, lat0 = (cfg_bbox[0] + cfg_bbox[2]) / 2, (cfg_bbox[1] + cfg_bbox[3]) / 2
    epsg = (32600 if lat0 >= 0 else 32700) + int((lon0 + 180) // 6) + 1
    return Zones(json.loads((ROOT / "data" / city / "zones.geojson").read_text()), epsg)


@lru_cache
def load_style(style: str) -> dict:
    model = json.loads((ROOT / "config" / "styles" / f"{style}.json").read_text())
    model.pop("_comment", None)
    return model


def apply_strength(style: dict, k: float) -> dict:
    """Raise every priority factor to the power k (factors stay <= 1)."""
    m = copy.deepcopy(style)
    for rule in m.get("priority", []):
        rule["multiply_by"] = f"{float(rule['multiply_by']) ** k:.4f}"
    return m


def drop_missing_areas(model: dict, area_ids: set[str]) -> dict:
    """Remove priority rules that reference zones absent from this request.

    GraphHopper rejects a model that names an unknown area. A missing zone just
    means "nowhere here is in that zone", so its penalty applies equally to every
    edge and dropping the rule changes nothing about which route wins.
    """
    rules, dropped_prev = [], False
    for rule in model.get("priority", []):
        cond = rule.get("if", rule.get("else_if", ""))
        names = set(re.findall(r"in_(\w+)", cond))
        if names - area_ids:
            dropped_prev = "if" in rule
            continue
        if "else_if" in rule and dropped_prev:
            rule = {"if": rule["else_if"], "multiply_by": rule["multiply_by"]}
        dropped_prev = False
        rules.append(rule)
    model["priority"] = rules
    return model


def _parse(resp: httpx.Response, rank: int | None = None) -> Route:
    resp.raise_for_status()
    p = resp.json()["paths"][0]
    details = p.get("details", {}).get("road_class", [])
    return Route(p["distance"], p["time"] / 1000, p["points"]["coordinates"], rank, details)


async def _route(client: httpx.AsyncClient, points, custom_model=None, rank=None) -> Route:
    body = {"points": points, "profile": "foot", "points_encoded": False, "instructions": False,
            "details": ["road_class"]}
    if custom_model is not None:
        body["custom_model"] = custom_model
    return _parse(await client.post("/route", json=body), rank)


def pick_within_budget(candidates: list[Route], budget_m: float) -> Route | None:
    """Most scenic = lowest ladder rank whose length fits the budget."""
    ok = [r for r in candidates if r.distance_m <= budget_m]
    return min(ok, key=lambda r: r.rank) if ok else None


async def scenic_route(
    client: httpx.AsyncClient,
    points: list[list[float]],
    *,
    detour: float,
    zones: Zones,
    style: dict,
) -> ScenicResult:
    """Route through `points` ([lon, lat]: start, optional stops, end)."""
    shortest = await _route(client, points)
    budget = shortest.distance_m * (1 + detour)
    areas = zones.clipped(points, budget)

    def model(k, di):
        m = apply_strength(style, k)
        m["distance_influence"] = di
        m["areas"] = areas
        return drop_missing_areas(m, {f["id"] for f in areas["features"]})

    candidates = await asyncio.gather(
        *(_route(client, points, model(k, di), i) for i, (k, di) in enumerate(LADDER))
    )
    return ScenicResult(shortest, pick_within_budget(list(candidates), budget), budget)
