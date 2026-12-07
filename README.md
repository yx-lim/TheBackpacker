# TheBackpacker

Scenic walking routes for first-time visitors: see a city's iconic sights, best
views and local life, with only a small detour. Open source (MIT), built on
OpenStreetMap and GraphHopper. Paris first.

- Product requirements: [docs/PRD.md](docs/PRD.md)
- Architecture: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)

## Quick start (local)

Needs: Java 17+ (21 recommended), `osmium-tool` (`brew install osmium-tool`), `curl`, `make`.

```sh
make data         # download Île-de-France extract, clip to Paris (~57 MB)
make run          # build the walking graph on first run (~20 s), serve on :8989
make test-route   # Gare de Lyon -> Louvre, shortest walking route
make zones        # build scenic zones from the map (~15 s)
make golden       # shortest vs scenic on the golden routes (DETOUR=0.1 to change)
make test         # unit tests
```

Python deps: [uv](https://docs.astral.sh/uv/) (`uv sync`). Web: Node 20+ (`cd web && npm install`).

To run everything locally, use three terminals: `make run` (GraphHopper), `make api` (API on :8000), `make web` (map on :5173).

Another city: add `cities/<name>.yaml`, then `make run CITY=<name>`
(and set `datareader.file` / `graph.location` in `config/graphhopper.yml`).

## Status

- [x] M1 GraphHopper running for Paris (walking profile, LM for per-request custom models)
- [x] M2 Scenic zones pipeline + custom model (`make zones`, `make golden`)
- [x] M3 Route API (FastAPI) — `make api`, docs at http://localhost:8000/docs
- [x] M4 Web map (MapLibre + Vite) — `make web`, open http://localhost:5173
- [ ] M5 Golden routes walked and judged — kit ready (`make review`), scores pending
- [ ] M6 Public repo + deploy (Oracle Cloud Always Free + Cloudflare Pages) — repo public; Docker stack tested locally on Arm; server and website not deployed yet ([docs/DEPLOY.md](docs/DEPLOY.md))

## Licences

Code: MIT ([LICENSE](LICENSE)). Map data © OpenStreetMap contributors, ODbL
([DATA_LICENSE.md](DATA_LICENSE.md)).
