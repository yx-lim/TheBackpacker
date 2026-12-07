"""API tests with a fake GraphHopper (no server needed). Uses the real Paris zones/highlights."""

import math

import httpx
import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from api.scenic import ROOT

pytestmark = pytest.mark.skipif(
    not (ROOT / "data" / "paris" / "highlights.geojson").exists(), reason="run `make zones` first"
)

LOUVRE, NOTRE_DAME, ORSAY = "48.8606,2.3376", "48.8530,2.3499", "48.8600,2.3266"


def fake_graphhopper(calls: list):
    """Shortest = straight line. Scenic candidates are longer the 'stronger' they are."""

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/health":
            return httpx.Response(200, text="OK")
        body = __import__("json").loads(req.content)
        calls.append(body)
        pts = body["points"]
        d = sum(
            math.dist((a[0] * 73_000, a[1] * 111_000), (b[0] * 73_000, b[1] * 111_000))
            for a, b in zip(pts, pts[1:])
        )
        cm = body.get("custom_model")
        if cm:  # strength 3 -> +30%, 2 -> +15%, 1 -> +5%
            k = round(math.log(float(cm["priority"][0]["multiply_by"])) / math.log(0.75))
            d *= {3: 1.30, 2: 1.15, 1: 1.05}.get(k, 1.0)
        return httpx.Response(200, json={"paths": [{"distance": d, "time": d / 1.4 * 1000,
                                                     "points": {"coordinates": pts}}]})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://gh")


@pytest.fixture
def client_and_calls():
    calls = []
    with TestClient(create_app(fake_graphhopper(calls))) as c:
        yield c, calls


def test_route_returns_both_routes_within_budget(client_and_calls):
    c, _ = client_and_calls
    r = c.get("/v1/route", params={"from": NOTRE_DAME, "to": LOUVRE, "detour": 0.2})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["scenic_available"] and d["city"] == "paris"
    assert d["scenic"]["extra_pct"] <= 20
    assert d["scenic"]["extra_pct"] == pytest.approx(15, abs=0.5)  # strength 2 is the most scenic that fits
    assert d["attribution"] == "© OpenStreetMap contributors"
    assert d["scenic"]["google_maps_url"].startswith("https://www.google.com/maps/dir/?api=1")


def test_no_scenic_when_budget_too_small(client_and_calls):
    c, _ = client_and_calls
    d = c.get("/v1/route", params={"from": NOTRE_DAME, "to": LOUVRE, "detour": 0.01}).json()
    assert d["scenic_available"] is False and d["scenic"] is None


def test_stops_are_passed_in_order(client_and_calls):
    c, calls = client_and_calls
    c.get("/v1/route", params={"from": NOTRE_DAME, "via": ORSAY, "to": LOUVRE})
    assert calls[0]["points"] == [[2.3499, 48.853], [2.3266, 48.86], [2.3376, 48.8606]]


def test_cache_avoids_second_routing(client_and_calls):
    c, calls = client_and_calls
    params = {"from": NOTRE_DAME, "to": LOUVRE}
    c.get("/v1/route", params=params)
    n = len(calls)
    c.get("/v1/route", params=params)
    assert len(calls) == n


@pytest.mark.parametrize(
    "params,code",
    [
        ({"from": "48.8,2.3", "to": "51.5,-0.12"}, "OUT_OF_AREA"),
        ({"from": "nonsense", "to": LOUVRE}, "BAD_REQUEST"),
        ({"from": NOTRE_DAME, "to": LOUVRE, "style": "nope"}, "BAD_REQUEST"),
        ({"from": NOTRE_DAME, "to": LOUVRE, "detour": 0.9}, "BAD_REQUEST"),
    ],
)
def test_errors(client_and_calls, params, code):
    c, _ = client_and_calls
    r = c.get("/v1/route", params=params)
    assert r.status_code in (400, 422)
    assert r.json()["error"]["code"] == code


def test_health_and_cities(client_and_calls):
    c, _ = client_and_calls
    assert c.get("/healthz").json()["ok"] is True
    assert c.get("/v1/cities").json()["cities"][0]["name"] == "paris"


def test_rate_limit():
    from api.app import RateLimiter

    rl = RateLimiter(per_min=2)
    assert rl.allow("1.2.3.4") and rl.allow("1.2.3.4")
    assert not rl.allow("1.2.3.4")
    assert rl.allow("5.6.7.8")
    assert RateLimiter(per_min=0).allow("x")  # off
