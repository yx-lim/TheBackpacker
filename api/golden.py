"""Run the golden routes: shortest vs scenic, extra length, share of route in scenic zones.

Needs GraphHopper running (`make run`). Usage:
  uv run python -m api.golden --city paris --detour 0.2 --style balanced
"""

from __future__ import annotations

import argparse
import asyncio
import time

import httpx
import shapely
import yaml
from shapely.geometry import LineString

from api.scenic import GH_URL, LADDER, ROOT, SCENIC_ZONES, load_style, load_zones, scenic_route


async def main(city: str, detour: float, style_name: str) -> None:
    zones = load_zones(city)
    style = load_style(style_name)
    golden = yaml.safe_load((ROOT / "tests" / "golden" / f"{city}.yaml").read_text())["routes"]
    union = shapely.union_all([g for k, g in zones.zones.items() if k in SCENIC_ZONES])
    shapely.prepare(union)

    def share(coords) -> float:
        line = LineString([zones.to_m(c) for c in coords])
        return line.intersection(union).length / line.length if line.length else 0.0

    print(f"style={style_name}  detour<=+{detour:.0%}  ladder (strength, distance_influence)={LADDER}\n")
    print(f"{'route':40s} {'shortest':>9s} {'scenic':>9s} {'extra':>6s} {'in zones':>14s} {'pick':>10s} {'ms':>5s}")
    async with httpx.AsyncClient(base_url=GH_URL, timeout=30) as client:
        for r in golden:
            t0 = time.perf_counter()
            points = [r["from"], *r.get("via", []), r["to"]]
            res = await scenic_route(client, points, detour=detour, zones=zones, style=style)
            ms = (time.perf_counter() - t0) * 1000
            s, sc = res.shortest, res.scenic
            if sc is None:
                print(f"{r['name']:40s} {s.distance_m:8.0f}m  no scenic route within budget  {ms:5.0f}")
                continue
            extra = sc.distance_m / s.distance_m - 1
            print(
                f"{r['name']:40s} {s.distance_m:8.0f}m {sc.distance_m:8.0f}m {extra:+6.0%} "
                f"{share(s.coordinates):5.0%} → {share(sc.coordinates):5.0%} {str(LADDER[sc.rank]):>10s} {ms:5.0f}"
            )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--city", default="paris")
    ap.add_argument("--detour", type=float, default=0.2)
    ap.add_argument("--style", default="balanced")
    a = ap.parse_args()
    asyncio.run(main(a.city, a.detour, a.style))
