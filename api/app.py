"""TheBackpacker Route API (FastAPI). Contract: docs/ARCHITECTURE.md §6.

Run:  make api   (needs GraphHopper: make run)
Docs: http://localhost:8000/docs
"""

from __future__ import annotations

import os
import time
from collections import OrderedDict
from contextlib import asynccontextmanager
from dataclasses import asdict
from typing import Annotated
from urllib.parse import urlencode

import httpx
import yaml
from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from api.highlights import load_highlights
from api.scenic import GH_URL, ROOT, Route, load_style, load_zones, scenic_route

MAX_DETOUR = 0.5
MAX_STOPS = 3
CACHE_SIZE = 2048
CACHE_TTL_S = 24 * 3600
STYLES = sorted(p.stem for p in (ROOT / "config" / "styles").glob("*.json"))
GMAPS_WAYPOINTS = 3  # Google Maps mobile supports only a few waypoints
RATE_LIMIT_PER_MIN = int(os.environ.get("RATE_LIMIT_PER_MIN", "0"))  # 0 = off (local dev)


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status, self.code, self.message = status, code, message


def load_cities() -> dict[str, dict]:
    cities = {}
    for f in (ROOT / "cities").glob("*.yaml"):
        cfg = yaml.safe_load(f.read_text())
        if (ROOT / "data" / cfg["name"] / "zones.geojson").exists():
            cfg["bbox"] = list(map(float, cfg["bbox"].split(",")))
            cities[cfg["name"]] = cfg
    return cities


def parse_latlon(s: str, field: str) -> list[float]:
    """'lat,lon' (as users and Google Maps write it) -> [lon, lat] (as GraphHopper wants it)."""
    try:
        lat, lon = (float(x) for x in s.split(","))
    except ValueError:
        raise ApiError(400, "BAD_REQUEST", f"{field} must be 'lat,lon'")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ApiError(400, "BAD_REQUEST", f"{field} is out of range")
    return [lon, lat]


def city_for(points, cities) -> str:
    for name, c in cities.items():
        w, s, e, n = c["bbox"]
        if all(w <= lon <= e and s <= lat <= n for lon, lat in points):
            return name
    raise ApiError(422, "OUT_OF_AREA", "All points must be inside one supported city. See /v1/cities.")


def gmaps_link(points, route: Route) -> str:
    """Google Maps walking directions that roughly follow our route."""
    coords = route.coordinates
    stops = points[1:-1]
    n = max(GMAPS_WAYPOINTS - len(stops), 0)
    samples = [coords[len(coords) * (i + 1) // (n + 1)] for i in range(n)] if n else []
    wps = sorted(stops + samples, key=lambda p: _index_on(coords, p))
    fmt = lambda p: f"{p[1]:.6f},{p[0]:.6f}"  # noqa: E731
    q = {"api": 1, "origin": fmt(points[0]), "destination": fmt(points[-1]), "travelmode": "walking"}
    if wps:
        q["waypoints"] = "|".join(fmt(p) for p in wps)
    return "https://www.google.com/maps/dir/?" + urlencode(q)


def _index_on(coords, p) -> int:
    return min(range(len(coords)), key=lambda i: (coords[i][0] - p[0]) ** 2 + (coords[i][1] - p[1]) ** 2)


def route_json(route: Route, hl, base: Route | None = None, points=None) -> dict:
    out = {
        "distance_m": round(route.distance_m),
        "duration_s": round(route.duration_s),
        "geometry": {"type": "LineString", "coordinates": route.coordinates},
        "highlights_count": hl.count(route.coordinates),
    }
    if base is not None:
        out["extra_pct"] = round((route.distance_m / base.distance_m - 1) * 100, 1)
        out["highlights"] = [asdict(h) for h in hl.along(route.coordinates)]
    if points is not None:
        out["google_maps_url"] = gmaps_link(points, route)
    return out


class RateLimiter:
    """Per-IP sliding window for /v1/route. In memory: fine for one API process.

    Behind Caddy, uvicorn's --proxy-headers puts the real client IP in
    request.client.host (Caddy overwrites any X-Forwarded-For sent by clients).
    """

    def __init__(self, per_min: int):
        self.per_min = per_min
        self.hits: dict[str, list[float]] = {}

    def allow(self, ip: str) -> bool:
        if self.per_min <= 0:
            return True
        now = time.time()
        recent = [t for t in self.hits.get(ip, []) if now - t < 60]
        if len(recent) >= self.per_min:
            self.hits[ip] = recent
            return False
        recent.append(now)
        self.hits[ip] = recent
        if len(self.hits) > 10_000:  # forget idle clients
            self.hits = {k: v for k, v in self.hits.items() if v and now - v[-1] < 60}
        return True


class TTLCache(OrderedDict):
    def get_fresh(self, key):
        item = self.get(key)
        if item and time.time() - item[0] < CACHE_TTL_S:
            self.move_to_end(key)
            return item[1]
        return None

    def put(self, key, value):
        self[key] = (time.time(), value)
        self.move_to_end(key)
        while len(self) > CACHE_SIZE:
            self.popitem(last=False)


def create_app(gh_client: httpx.AsyncClient | None = None) -> FastAPI:
    state: dict = {}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        state["gh"] = gh_client or httpx.AsyncClient(base_url=GH_URL, timeout=20)
        state["cities"] = load_cities()
        state["zones"] = {c: load_zones(c) for c in state["cities"]}
        state["highlights"] = {c: load_highlights(c, state["zones"][c]) for c in state["cities"]}
        state["cache"] = TTLCache()
        state["limiter"] = RateLimiter(RATE_LIMIT_PER_MIN)
        yield
        if gh_client is None:
            await state["gh"].aclose()

    app = FastAPI(title="TheBackpacker API", version="0.1.0", lifespan=lifespan)
    origins = os.environ.get("CORS_ORIGINS", "*").split(",")
    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["GET"])

    @app.exception_handler(ApiError)
    async def api_error(_: Request, e: ApiError):
        return JSONResponse({"error": {"code": e.code, "message": e.message}}, status_code=e.status)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, e: RequestValidationError):
        msg = "; ".join(f"{'.'.join(map(str, err['loc'][1:]))}: {err['msg']}" for err in e.errors())
        return JSONResponse({"error": {"code": "BAD_REQUEST", "message": msg}}, status_code=400)

    @app.get("/healthz")
    async def healthz():
        try:
            r = await state["gh"].get("/health")
            ok = r.status_code == 200
        except httpx.HTTPError:
            ok = False
        return JSONResponse({"ok": ok, "graphhopper": ok}, status_code=200 if ok else 503)

    @app.get("/v1/cities")
    async def cities():
        return {"cities": [{"name": c["name"], "bbox": c["bbox"]} for c in state["cities"].values()]}

    @app.get("/v1/route")
    async def route(
        request: Request,
        from_: Annotated[str, Query(alias="from", description="lat,lon")],
        to: Annotated[str, Query(description="lat,lon")],
        via: Annotated[list[str] | None, Query(description="optional stops, lat,lon (repeatable)")] = None,
        detour: Annotated[float, Query(ge=0, le=MAX_DETOUR)] = 0.2,
        style: str = "balanced",
    ):
        if not state["limiter"].allow(request.client.host if request.client else "?"):
            raise ApiError(429, "RATE_LIMITED", "Too many route requests. Try again in a minute.")
        if style not in STYLES:
            raise ApiError(400, "BAD_REQUEST", f"style must be one of {STYLES}")
        if via and len(via) > MAX_STOPS:
            raise ApiError(400, "BAD_REQUEST", f"at most {MAX_STOPS} stops")
        points = [parse_latlon(from_, "from"), *(parse_latlon(v, "via") for v in via or []), parse_latlon(to, "to")]
        city = city_for(points, state["cities"])

        # Cache on coordinates rounded to 3 decimals (~100 m) (also avoids keeping exact locations).
        key = (tuple((round(lon, 3), round(lat, 3)) for lon, lat in points), round(detour, 2), style)
        if (hit := state["cache"].get_fresh(key)) is not None:
            return hit

        try:
            res = await scenic_route(
                state["gh"], points, detour=detour, zones=state["zones"][city], style=load_style(style)
            )
        except httpx.HTTPStatusError as e:
            msg = e.response.json().get("message", "") if e.response.content else ""
            if "Cannot find point" in msg or "Connection between locations not found" in msg:
                raise ApiError(422, "NO_ROUTE", "No walking route between these points.")
            raise ApiError(502, "UPSTREAM_ERROR", "Routing engine error.")
        except httpx.HTTPError:
            raise ApiError(503, "UPSTREAM_ERROR", "Routing engine unavailable.")

        hl = state["highlights"][city]
        body = {
            "city": city,
            "shortest": route_json(res.shortest, hl, points=points),
            "scenic": route_json(res.scenic, hl, base=res.shortest, points=points) if res.scenic else None,
            "scenic_available": res.scenic is not None,
            "detour": detour,
            "style": style,
            "data_version": time.strftime(
                "%Y-%m-%d", time.gmtime((ROOT / "data" / city / "zones.geojson").stat().st_mtime)
            ),
            "attribution": "© OpenStreetMap contributors",
        }
        state["cache"].put(key, body)
        return body

    return app


app = create_app()
