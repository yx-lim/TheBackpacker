# System architecture — TheBackpacker

| Field | Value |
|---|---|
| Status | Draft v0.2 |
| Last updated | 2026-12-07 |
| Related | [PRD.md](PRD.md) |

> **How to use this doc.** Each section is something a system architecture document needs. `❓ TBD` items are collected in §16. The *Why* line reminds you why the section exists.

---

## 1. Context (who talks to what)
*Why: the one-picture overview. Shows system boundaries and every outside dependency.*

```
               ┌──────────────┐
  Tourist ───▶ │  Web app     │──── map tiles ───▶ OpenFreeMap / Protomaps
  (browser)    │ (MapLibre)   │──── search ──────▶ Nominatim / Photon
               └──────┬───────┘
                      │ HTTPS /v1/route
               ┌──────▼───────┐        ┌───────────────────┐
               │ Route API    │──────▶ │ GraphHopper       │
               │ (our code)   │        │ (foot, Paris)     │
               └──────┬───────┘        └─────────▲─────────┘
                      │ reads                    │ graph + zones
               ┌──────▼─────────────────────────┴──┐
               │ Data pipeline (offline, weekly)   │◀── Geofabrik OSM extract
               │ zones.geojson, landmarks.json     │◀── Wikidata + page views
               └───────────────────────────────────┘
```

## 2. Components and responsibilities
*Why: each box gets one clear job, so you know where new code belongs.*

| Component | Job | Tech | Status |
|---|---|---|---|
| **Data pipeline** | Download OSM extract; build scenic zones (GeoJSON) and scored landmarks; per-street scores in v3 | Python, `osmium`/`pyosmium`, `shapely`, `geopandas` | ✅ |
| **Routing engine** | Shortest and custom-cost paths; shortest-path tree (`/spt`) for the detour ellipse | GraphHopper (Docker), `foot` profile, LM preparation enabled so custom models per request are fast | ✅ |
| **Route API** | Public API. Validates input, calls GraphHopper, enforces the detour cap, picks landmark waypoints (v2), builds explanation, caches | Python 3.12+, FastAPI, `httpx` (async calls to GraphHopper), `pydantic` | ✅ |
| **Web app** | Map, search, two routes, slider, styles, highlights, "Open in Google Maps" | v1: MapLibre GL JS + Vite + TypeScript, no framework (`web/`, built 2026-12-07). Tiles: OpenFreeMap Positron. Search: Nominatim on Enter only (≤1 req/s), limited to the city's box. Dev server proxies `/api` → :8000; production uses `VITE_API_URL`. **v2: migrate to React** (ADR-007) | ✅ |
| **Cache** | Repeat routes, landmark lookups | In-memory LRU (v1) → Redis (if >1 API instance) | ✅ |
| **Reverse proxy** | TLS, rate limiting, compression | Caddy | ✅ suggestion |

**Rule:** the frontend never calls GraphHopper directly. Only the Route API does. This keeps the engine replaceable (ADR-003).

## 3. Request flow
*Why: walks through one request end to end; this is where latency and failures show up.*

**v1 (zones only)**
1. Browser → `GET /v1/route?from=lat,lon&to=lat,lon&detour=0.2&style=balanced`
2. API checks both points are inside a supported city's bounding box.
3. API → GraphHopper: shortest route (plain `foot`). Length = L.
4. API clips the zones to the **detour ellipse** (foci A and B, major axis (1+d)·L): no route within budget can leave it, and smaller polygons make GraphHopper much faster (all of Paris: 350–500 ms per request; clipped: ~60–400 ms for the whole request).
5. API → GraphHopper, **in parallel**, one request per ladder step `(strength k, distance_influence)` = (3,0), (2,0), (1,0), (1,30), (0.5,60) — the last is a gentle fallback. Strength k raises every penalty factor to the power k. The most scenic candidate within (1+d)·L wins; if none fits, return shortest with `"scenic_available": false`. Rules for zones missing from the ellipse are dropped (GraphHopper rejects unknown areas).
6. API computes highlights near the route; caches; returns both routes.

**v2 (landmark waypoints)**: between steps 3 and 4:
- 3a. GraphHopper `/spt` from A and from B (distance limit (1+d)·L) → distances to each candidate landmark P.
- 3b. Keep P with `dist(A,P) + dist(P,B) ≤ (1+d)·L` (the detour ellipse).
- 3c. Greedy: pick the best value-per-extra-metre landmark; insert in order along A→B; repeat while within budget (max 3 waypoints).
- 4. Route A → P1 → … → B with the scenic custom model; check total ≤ budget, else drop the lowest-value waypoint and retry.

## 4. Scenic cost model in GraphHopper
*Why: the core logic. Write down exactly how scores turn into costs.*

- **Penalise, don't reward.** Costs work best when everything is ≤ 1 priority: ordinary streets get `multiply_by: 0.6`, scenic zones keep `1.0`, main roads `0.3`. The relative difference is what matters.
- `distance_influence` controls "how far are you willing to go for prettiness"; the API tunes it to meet the detour cap.
- Zones are passed as GeoJSON `areas`, referenced as `in_<zone_id>` in conditions.
- Style presets = different multipliers (JSON files in `config/styles/`); `balanced.json` exists.
- **Strength ladder:** the same style is sent at several strengths (factors raised to the power k) so long trips and short trips both use the detour budget sensibly.
- **Why not load zones into GraphHopper at import?** `custom_areas.directory` only exposes areas to Java tag parsers, so it needs a Java plugin. That is the v3 per-street-score path (ADR-005).

Example sketch (v1), written as penalties only:
```json
{
  "distance_influence": 30,
  "priority": [
    { "if": "!(in_parks || in_riverbank || in_pedestrian)", "multiply_by": "0.6" },
    { "if": "road_class == PRIMARY || road_class == TRUNK", "multiply_by": "0.5" }
  ],
  "areas": { "type": "FeatureCollection", "features": [ "..." ] }
}
```
> ✅ Checked 2026-12-07 (GraphHopper 11.1 docs, `docs/core/custom-models.md`): default priority is 1 and the docs say to **decrease the priority of everything else** to prefer something. So all style weights are penalties ≤ 1. This also keeps per-request custom models compatible with LM (landmark) speed-up.

## 5. Data pipeline
*Why: most of the product's quality comes from here; it must be repeatable.*

| Step | Input | Output |
|---|---|---|
| 1. Download | Geofabrik `ile-de-france-latest.osm.pbf` | raw extract + date |
| 2. Clip | city bounding polygon | `paris.osm.pbf` |
| 3. Zones | parks (+15 m), water/riverbanks (+40 m), viewpoints (+60 m), independent-shop density (100 m cells, top 15%), **busy** penalty zone (10 m around trunk/primary/secondary; needed because pavements are mapped as separate footways) | `zones.geojson` |
| 3b. Highlights | named attractions, viewpoints, museums, bridges, historic sites, places of worship with Wikidata, markets, parks ≥1 ha, canals | `highlights.geojson` |
| 4. Landmarks (v2) | OSM POIs with `wikidata` → Wikidata → page views (last 12 months) | `landmarks.json` (id, name, type, lat/lon, fame score) |
| 5. Graph build | `paris.osm.pbf` | GraphHopper graph folder |
| 6. Validate | golden routes | pass/fail report |

- **Reproducible:** one command per city: `make city CITY=paris`. City settings in `cities/paris.yaml` (bbox, extract URL, language).
- **Schedule:** weekly rebuild (OSM changes constantly). Build into a new folder, run golden-route checks, then switch (blue/green). Keep the previous build for rollback.
- **Licence:** outputs are ODbL; publish them with a `DATA_LICENSE.md` notice.

## 6. API contract
*Why: the frontend, other developers and tests all depend on it. Version it from day one.*

`GET /v1/route` — implemented in `api/app.py` (M3, 2026-12-07). Interactive docs at `/docs`.

| Param | Type | Default | Notes |
|---|---|---|---|
| `from`, `to` | `lat,lon` | required | all points must be inside one supported city |
| `via` | `lat,lon`, repeatable | none | up to 3 stops, visited in order |
| `detour` | float 0–0.5 | 0.2 | |
| `style` | name of a file in `config/styles/` | `balanced` | only `balanced` exists in v1 |
| `step_free` | bool | false | ❓ not built yet |

Response (shape):
```json
{
  "city": "paris",
  "shortest": { "distance_m": 10733, "duration_s": 7740, "geometry": { "type": "LineString", "coordinates": [[2.3431, 48.8865], "..."] },
                "highlights_count": 52, "google_maps_url": "https://www.google.com/maps/dir/?api=1&..." },
  "scenic":   { "distance_m": 12156, "duration_s": 8820, "geometry": { "...": "..." }, "highlights_count": 55,
                "extra_pct": 13.3, "google_maps_url": "...",
                "highlights": [ { "name": "Pont des Arts", "kind": "bridge", "wikidata": "Q...", "lon": 2.3375, "lat": 48.8583, "along_m": 7937 } ] },
  "scenic_available": true,
  "detour": 0.2, "style": "balanced",
  "data_version": "2026-12-07",
  "attribution": "© OpenStreetMap contributors"
}
```
- Geometry is GeoJSON (MapLibre draws it directly), not an encoded polyline. Switch if response size becomes a problem.
- `highlights`: named places within 40 m of the scenic route, at most 20, in walking order (`along_m`). Kinds: attraction, viewpoint, bridge, museum, historic, place_of_worship, canal, park, market. Built by the pipeline into `data/<city>/highlights.geojson`.
- `google_maps_url`: walking directions through the user's stops plus sampled points so Google roughly follows our route (mobile allows only ~3 waypoints, so it is approximate).
- Cache: in memory, key = coordinates rounded to 3 decimals (~100 m) + detour + style, 24 h TTL, 2,048 entries. Repeat request: ~12 ms.

Also: `GET /v1/cities` (supported cities + bbox), `GET /healthz` (503 if GraphHopper is down).
Errors: JSON `{ "error": { "code": "OUT_OF_AREA", "message": "..." } }`.

| Code | HTTP | When |
|---|---|---|
| `BAD_REQUEST` | 400 | bad coordinates, unknown style, detour out of range, too many stops |
| `OUT_OF_AREA` | 422 | points not all inside one supported city |
| `NO_ROUTE` | 422 | no walking connection |
| `UPSTREAM_ERROR` | 502 / 503 | GraphHopper error / unreachable |
| `RATE_LIMITED` | 429 | (M6, in Caddy) |

Env vars: `GH_URL` (default `http://localhost:8989`), `CORS_ORIGINS` (default `*`, comma-separated).

## 7. Data storage
*Why: be clear about what is stored, so privacy and backups are easy.*

| Data | Where | Personal data? |
|---|---|---|
| Graph, zones, landmarks | Files on disk, rebuilt weekly | No |
| Route cache | Memory / Redis, TTL 24 h, keys from coords rounded to ~50 m | No (rounded) |
| Logs | stdout → file, 14-day retention, coordinates dropped or rounded | No |
| Feedback (v3) | SQLite/Postgres: route hash, 👍/👎, style, detour; no IP | No |

No database is needed for v1.

## 8. Deployment and environments
*Why: where it runs, how it gets there, and what it costs.*

- **Environments:** local (Docker Compose) → production. Staging ❓ (probably not needed for v1).
- **Production v1 (free):** ✅ **Oracle Cloud Always Free** Arm server (up to 4 CPUs / 24 GB RAM). Caveats: free capacity can be unavailable in busy regions; Oracle may reclaim idle free servers; card needed at sign-up. Verify current terms before signing up.
  - Fallback if Oracle fails: Hetzner or OVH VPS (~€10–20/month). Same Docker Compose, about an hour to move.
  - ⏰ **At the start of v2: re-decide hosting for the routing engine and API** (options: Oracle free, Hetzner/OVH VPS, Fly.io/Render, AWS/GCP/Azure, Kubernetes, GraphHopper hosted API — see the 2026-12-07 comparison in the PRD decision log).
  - `docker compose`: `graphhopper`, `api`, `caddy`.
  - Frontend: ✅ **Cloudflare Pages** (free).
  - Map tiles: OpenFreeMap (free). Geocoding: public Nominatim (≤1 req/s), Photon on the same server if traffic grows.
  - Local development: GraphHopper jar on Java 21 directly (Docker not needed locally).
- **Domain + TLS:** ❓ domain name; Caddy handles certificates automatically.
- **CI/CD:** GitHub Actions (`.github/workflows/ci.yml`): Python tests + web build on every push and pull request. Website redeploys automatically from Cloudflare Pages' Git integration. Server update: `git pull && docker compose up -d --build` (manual in v1).
- **How-to:** [DEPLOY.md](DEPLOY.md). Without a domain the API uses `<ip-with-dashes>.sslip.io` for HTTPS.
- **Secrets:** none required for v1 (all open data). Keep `.env` out of git anyway.

## 9. Security and abuse
*Why: a public free API will be scraped; plan for it.*

- Rate limit per IP in the API: `RATE_LIMIT_PER_MIN` (default 30 in production, off locally). In memory, so it assumes one API process.
- Validate everything: coordinate ranges, detour bounds, supported city.
- CORS: only the official frontend + documented public use. ❓ allow all for open use?
- GraphHopper is **not** exposed to the internet (internal network only).
- Dependency updates: Dependabot.
- No user data stored → small attack surface.

## 10. Observability
*Why: so you find out it's broken before users tell you.*

- **Health:** `/healthz` checks the API and GraphHopper; free uptime monitor (e.g. UptimeRobot, Better Stack).
- **Metrics:** request count, p50/p95 latency, error rate, cache hit rate, `scenic_available=false` rate.
- **Logs:** structured JSON, request ID.
- **Product analytics:** ❓ none / Plausible / Umami (privacy-friendly).

## 11. Performance and scaling plan
*Why: know in advance what you'll change at each growth stage, and don't build for it early.*

| Users | Load | Setup |
|---|---|---|
| ≤10,000 | ~5 req/s peak | 1 VPS, in-memory cache |
| ~100,000 | ~50 req/s | Bigger VPS or 2 API instances + Redis; self-host Nominatim/Photon; tile provider limits |
| 1M+ / many cities | — | Several GraphHopper nodes (one per region), load balancer; consider Valhalla for memory |

**Latency budget (v1):** validation 5 ms + shortest 30 ms + clipping ~10 ms + 4 parallel scenic requests 50–400 ms + highlights 20 ms. **Measured 2026-12-07 on a laptop (M-series, 16 GB): 57–435 ms per golden route.** Load-test with k6 before launch: 4 GraphHopper requests per user request means ~20 GraphHopper req/s at peak.

## 12. Testing strategy
*Why: "is the route pretty?" can't be unit-tested, so mix kinds of tests.*

- **Unit:** zone building, detour-cap logic, waypoint greedy selection, API validation.
- **Golden routes:** fixed A→B pairs in Paris with expectations ("must pass the Seine", "≤ +20%"). Include the 23 November 2026 walk.
- **Property tests:** for random A, B: scenic ≤ (1+d)·shortest, always.
- **Load test:** k6 at 10× expected peak.
- **Human check:** walk or look at the golden routes after each scoring change.

## 13. Repository structure
*Why: newcomers (and future you) find things fast.*

```
gmap/
├── api/                 # Route API
├── web/                 # Frontend (MapLibre)
├── pipeline/            # OSM → zones, landmarks
├── config/
│   ├── styles/          # iconic.json, local.json, balanced.json
│   └── graphhopper.yml
├── cities/paris.yaml
├── tests/golden/        # golden route cases
├── docs/                # PRD, ARCHITECTURE, adr/, add-a-city.md
├── docker-compose.yml
├── Makefile
├── LICENSE  DATA_LICENSE.md  README.md  CONTRIBUTING.md
```

## 14. Architecture decision records (ADRs)
*Why: you will forget why you chose X; ADRs remember for you.*

| ADR | Decision | Status |
|---|---|---|
| 001 | OpenStreetMap as the only map data source | Accepted |
| 002 | GraphHopper as the routing engine | Accepted |
| 003 | Frontend never calls the engine; our API wraps it | Accepted |
| 004 | Scenic scores computed in our pipeline, not inside the engine | Accepted |
| 005 | v1 uses zone-based custom models; per-street scores later | Accepted |
| 006 | API in Python (FastAPI) | Accepted |
| 007 | Frontend: plain MapLibre + Vite in v1; **migrate to React at the start of v2** (trigger: adding styles, highlights list or share links) | Accepted |
| 008 | v1 hosting: Oracle Cloud Always Free + Cloudflare Pages; **re-decide at start of v2** | Accepted (v1 only) |

## 15. Setup checklist (things that need creating)
*Why: the bad-memory list.*

- [ ] GitHub repo `TheBackpacker` (public), MIT licence, README
- [ ] Docker + Docker Compose locally; Java not needed if using the GraphHopper Docker image
- [ ] Download Paris/Île-de-France extract from Geofabrik
- [ ] GraphHopper config with `foot` profile + LM preparation
- [ ] Python env for pipeline (`uv`/`venv`), `pyosmium`, `shapely`, `geopandas`
- [ ] Tile provider chosen and attribution shown
- [ ] Geocoder chosen (public Nominatim: max 1 req/s, custom User-Agent, attribution)
- [ ] Domain name
- [ ] Oracle Cloud account; Arm Always Free server; SSH key; firewall / security list (only 80/443/22 open)
- [ ] Cloudflare account; Pages project for `web/`
- [ ] Uptime monitor
- [ ] GitHub Actions CI
- [ ] Golden route list (≥ 5 Paris routes)

## 15b. Known limitations (found while building v1)
- **More slack doesn't always mean a more scenic route.** The strongest setting tried is strength 3; when that already fits within 20%, raising the detour to 50% changes nothing. v2: add stronger settings, or search the strength until the budget is used.
- Highlight dots for large areas (parks, squares) sit at the area's inner point, which can be off the route line.
- Google Maps links only roughly follow the scenic route (about 3 waypoints).
- Long multi-stop trips are slow: Nathan's 10.7 km walk takes ~1.7 s natively, 2.0–2.3 s in Docker on Arm (5 parallel requests with clipped zones). v2 options: try strong settings first and stop early, cache per leg, or the Java plugin (zones at import).
- Review kit: `make review` writes `docs/review/<date>-<city>-golden-review.md` (numbers, automatic checks, Street View links where routes differ, score sheet).

## 16. Open questions
1. ~~API language~~ → Python (FastAPI) ✅
2. ~~Frontend framework~~ → Vite + MapLibre now, React in v2 ✅
3. ~~Hosting~~ → Oracle Always Free + Cloudflare Pages for v1 ✅ (re-decide at v2). Domain still open (`*.pages.dev` is free).
4. Analytics choice.
5. CORS: open public API or frontend-only?
6. Staging environment: needed?
