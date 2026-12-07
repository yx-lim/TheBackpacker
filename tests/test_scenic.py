import json

import shapely
from shapely.geometry import Point, shape

from api.scenic import (
    Route,
    Zones,
    apply_strength,
    drop_missing_areas,
    pick_within_budget,
)


def r(dist, rank):
    return Route(dist, dist / 1.4, [], rank)


def test_pick_most_scenic_within_budget():
    cands = [r(1300, 0), r(1150, 1), r(1050, 2)]
    assert pick_within_budget(cands, 1200).rank == 1


def test_pick_none_when_all_over_budget():
    assert pick_within_budget([r(1300, 0), r(1250, 1)], 1200) is None


def test_strength_keeps_factors_at_most_one():
    style = {"priority": [{"if": "!in_parks", "multiply_by": "0.8"}]}
    out = apply_strength(style, 3)
    assert float(out["priority"][0]["multiply_by"]) == 0.512
    assert style["priority"][0]["multiply_by"] == "0.8"  # original untouched


def test_drop_rules_for_missing_areas_and_promote_else_if():
    model = {
        "priority": [
            {"if": "!in_viewpoint", "multiply_by": "0.9"},
            {"if": "!in_parks", "multiply_by": "0.8"},
            {"if": "in_viewpoint && road_class == PRIMARY", "multiply_by": "0.5"},
            {"else_if": "road_class == SECONDARY", "multiply_by": "0.7"},
        ]
    }
    out = drop_missing_areas(model, {"parks"})
    assert out["priority"] == [
        {"if": "!in_parks", "multiply_by": "0.8"},
        {"if": "road_class == SECONDARY", "multiply_by": "0.7"},
    ]


def test_clip_keeps_zones_in_ellipse_only():
    # One park between A and B, one far away (Paris coordinates).
    near = shapely.geometry.box(2.340, 48.855, 2.342, 48.857)
    far = shapely.geometry.box(2.40, 48.89, 2.402, 48.892)
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "id": "parks", "properties": {}, "geometry": json.loads(shapely.to_geojson(near))},
        {"type": "Feature", "id": "water", "properties": {}, "geometry": json.loads(shapely.to_geojson(far))},
    ]}
    z = Zones(fc, 32631)
    out = z.clipped([[2.335, 48.856], [2.347, 48.856]], budget_m=1200)
    ids = [f["id"] for f in out["features"]]
    assert ids == ["parks"]
    assert shape(out["features"][0]["geometry"]).area > 0


def test_reachable_region_covers_every_leg():
    z = Zones({"type": "FeatureCollection", "features": []}, 32631)
    pts = [[2.335, 48.856], [2.347, 48.856], [2.347, 48.866]]
    region = z.reachable(pts, budget_m=2600)
    for p in pts:
        assert region.contains(Point(z.to_m(p)))


def test_highlights_spread_along_route():
    from api.highlights import Highlight, spread

    famous_at_end = [Highlight(f"A{i}", "attraction", "Q1", 0, 0, 9000 + i) for i in range(30)]
    parks_early = [Highlight(f"P{i}", "park", None, 0, 0, 500 * i) for i in range(10)]
    out = spread(famous_at_end + parks_early, length_m=10_000, limit=20)
    assert len(out) == 20
    assert any(h.along_m < 4500 for h in out)  # early stretch is represented
    assert [h.along_m for h in out] == sorted(h.along_m for h in out)
