# PRD — TheBackpacker: scenic walking routes

| Field | Value |
|---|---|
| Owner | Nathan Lim |
| Status | Draft v0.2 |
| Last updated | 2026-12-07 |
| Related | [ARCHITECTURE.md](ARCHITECTURE.md) |

> **How to use this doc.** Every section is something a PRD needs. `✅ Decided` = settled. `❓ TBD` = waiting for a decision (all listed in §14). If you forget why something is here, read the *Why this section exists* line.

---

## 1. Problem and origin
*Why this section exists: so everyone knows what pain you are solving before they discuss solutions.*

On 23 November 2026, walking through Paris in the morning, Nathan took a small detour and saw much prettier places than the direct route would have shown. Map apps offer "fastest" or "shortest" walking routes. None offers **"the most scenic route, with only a small detour"**.

- Google Maps has no scenic route option. Gemini in Maps (rolling out in 2026) can *describe* how its own alternatives compare. It does not *search* for a prettier path.
- Small apps exist (scenic-walk apps on iOS, Walkonomics in 2015), but they are not open source, don't let you set the detour, and can't be extended to new cities by anyone.

## 2. Goals and non-goals
*Why: goals stop scope creep; non-goals stop endless "while we're at it" requests.*

**Goals** ✅
1. Given a start and destination, return a walking route that shows a **first-time visitor** the most iconic sights, best views and local life, **within a detour budget the user sets** (default +20%).
2. Explain *why* the route is better ("+7 min · passes Pont des Arts, Seine riverbank, 2 local bakeries").
3. Be **open source**, using only open data, so anyone can run it or add a city.

**Non-goals (for now)**
- Turn-by-turn voice navigation (hand off to Google Maps / Apple Maps / Organic Maps instead).
- Driving, cycling or public transport.
- Multi-day itinerary planning, bookings, opening-hours-aware tours.
- User accounts and social features.
- Native mobile apps (a mobile-friendly web app first).

## 3. Users and personas
*Why: design decisions get settled by asking "what would this persona need?"*

| Persona | Need | Priority |
|---|---|---|
| **First-time tourist** (primary) | Getting from A to B anyway; wants to see the city's highlights and local feel without planning a tour | P0 |
| Local explorer | Knows the city; wants "a nicer way home" or hidden local spots | P2 |
| Contributor / city maintainer | Wants to add their city or improve scoring | P1 (open source) |
| Self-hoster / developer | Wants to run the API in their own app | P2 |

## 4. User stories
*Why: turns goals into testable behaviour.*

- As a tourist, I enter my hotel and the Louvre and see the **shortest** and **scenic** routes side by side, with extra time shown.
- As a tourist, I use a **detour slider** (0–50%) and the route updates.
- As a tourist, I choose a **style**: *Iconic*, *Local* or *Balanced*.
- As a tourist, I see **what I'll pass** (landmarks and highlights), as pins and a list.
- As a tourist, I tap **"Open in Google Maps"** (or export GPX) to navigate.
- As a tourist with a pushchair or wheelchair, I can **avoid stairs** (step-free option). ❓ TBD v1 or v2
- As a contributor, I follow a README to **add a new city** with one config file and one command.

## 5. Scope and releases
*Why: decides what ships when, and protects the first weekend.*

| Release | Contents | Target |
|---|---|---|
| **v1: weekend prototype** | Paris only. GraphHopper custom model with GeoJSON zones (parks, Seine riverbanks, pedestrian streets, local-shop clusters). Hard detour cap. Web page with map, two routes, slider. | ❓ TBD date |
| **v2: landmarks** | **⏰ Reminders: (1) move the frontend from plain MapLibre + Vite to React (ADR-007); (2) re-choose hosting for the routing engine and API (ADR-008).** Iconic landmark waypoints (detour ellipse + famousness score from Wikipedia page views). Styles (Iconic / Local / Balanced). "What you'll pass" list. Share link. | ❓ |
| **v3: tuned + multi-city** | Score per street from our own preprocessing. Feedback (👍/👎 after a walk). Second city. "Add a city" guide. | ❓ |

## 6. Functional requirements
*Why: the exact list engineers build and test against.*

| ID | Requirement | Release |
|---|---|---|
| F1 | Input start and destination by search (geocoding) or by tapping the map; "use my location" | v1 |
| F2 | Return the shortest route and the scenic route | v1 |
| F3 | Scenic route length ≤ (1 + detour) × shortest length, **always** | v1 |
| F4 | Detour slider 0–50%, default 20% | v1 |
| F5 | Show time and distance difference | v1 |
| F6 | Style presets: Iconic / Local / Balanced | v2 |
| F7 | List and pins of highlights passed (name, type, photo optional) | v2 |
| F8 | "Open in Google Maps" deep link with waypoints; GPX export | v1 (link) / v2 (GPX) |
| F9 | Shareable URL encoding from, to, detour, style | v1 ✅ (from, via, to, detour; style in v2) |
| F10 | Step-free option | ❓ |
| F11 | Clear message when the route is outside a supported city | v1 |
| F12 | Optional 👍/👎 "was it worth it?" feedback, anonymous | v3 |

## 7. Non-functional requirements
*Why: these are the things people forget and that cause rewrites later.*

| Area | Requirement |
|---|---|
| **Performance** | p95 API response < 1.5 s; p50 < 500 ms (city scale) |
| **Scale** | 10,000 users ≈ 5,000 route requests/day, peak ~5 req/s. One server must handle 10× that |
| **Availability** | Best effort, ~99% (hobby/open-source project); no paid SLA |
| **Cost** | ≤ €40/month hosting at 10,000 users ❓ confirm budget |
| **Privacy (GDPR, EU users)** | No accounts. Do not store raw start/end coordinates; logs round coordinates to ~100 m or drop them; no third-party tracking cookies |
| **Accessibility** | WCAG 2.1 AA for the web UI; route list readable by screen readers |
| **Mobile** | Mobile-first layout; works on a 4G connection |
| **Internationalisation** | English first; UI strings in a translation file (French next) |
| **Licences** | Code: MIT ✅. Derived data: ODbL. Map credit "© OpenStreetMap contributors" always visible |
| **Safety** | Never route through areas that are closed or private (`access=private/no`); see risk R1 for night-time safety |

## 8. Scenic scoring model (the core of the product)
*Why: this is what makes the product different, so it needs a written definition everyone can argue with.*

**Constraint:** scenic route length ≤ (1 + d) × shortest length, where d is set with the slider.

**Signals** (all open data):

| Dimension | Signal | Source |
|---|---|---|
| Iconic | `tourism=attraction`, `historic=*`, monuments, weighted by Wikipedia page views (via the `wikidata=` tag) | OSM, Wikidata (CC0), Wikimedia page-view API |
| Views | `tourism=viewpoint`, bridges over water, riverbanks, high ground | OSM, elevation data |
| Pretty streets | Parks, water, `natural=tree_row`, `highway=pedestrian`, historic areas; **penalise** main roads (`highway=primary/trunk`) | OSM |
| Local | Density of independent cafés, bakeries, markets, bookshops (no `brand:wikidata` tag = independent) | OSM + name-suggestion-index |

**Styles** = weight sets over these dimensions (Iconic, Local, Balanced). ❓ initial weights are guesses; tune with feedback in v3.

**Explanation:** after routing, list highlights within ~40 m of the route.

## 9. Success metrics
*Why: without them you can't tell whether v2 is better than v1.*

| Metric | Target (initial guess) |
|---|---|
| **North star:** share of scenic routes rated 👍 "worth it" | > 70% |
| Average highlights passed per scenic route | ≥ 3 |
| Median extra time accepted | ≤ +15% |
| Scenic route chosen over shortest (click "Open in Maps") | > 50% |
| p95 latency | < 1.5 s |
| Open-source health | GitHub stars, external contributors, cities added by others |

How measured: privacy-friendly counts only (see §7). ❓ analytics tool.

## 10. Data sources and licences
*Why: open-source projects die from licence problems found late.*

| Data | Licence | Use |
|---|---|---|
| OpenStreetMap (Geofabrik extracts) | ODbL | Road network, POIs, zones |
| Wikidata | CC0 | Landmark identity, links |
| Wikimedia page views API | CC0 / open | Fame score |
| Map tiles: OpenFreeMap or Protomaps | ❓ check provider terms | Base map |
| Geocoding: Nominatim (public, ≤1 req/s) or Photon | ODbL | Search box. ❓ self-host if traffic grows |
| ❌ Not used: Google, Flickr | Terms forbid this redistribution | — |

## 11. Risks and open problems
*Why: write them down now so they are handled on purpose, not by surprise.*

| ID | Risk | Mitigation |
|---|---|---|
| R1 | Scenic at 2 pm, unsafe at 11 pm (dark parks, closed gardens) | v1: show a night warning; v2: penalise parks at night, use `opening_hours` / `lit=yes` |
| R2 | Parks closed at night (many Paris gardens lock at dusk) | Use `opening_hours` on park gates and areas |
| R3 | Over-touristy routes (crowds) | "Local" style; crowd data is out of scope |
| R4 | OSM data gaps in other cities | Show data coverage per city; contributor guide links to the OSM editor |
| R5 | Stairs (e.g. Montmartre) for wheelchairs and pushchairs | Step-free option (F10) |
| R6 | Abuse or heavy scraping of the API | Rate limits, caching (see ARCHITECTURE §9) |
| R7 | Public Nominatim or tile limits exceeded | Self-host or paid provider when needed |
| R8 | Weights feel arbitrary | Publish them; tune with feedback; let users pick styles |

## 12. Release plan and milestones
*Why: makes the weekend realistic.*

- [ ] M0: repo, licence, README, PRD + architecture docs
- [x] M1: GraphHopper running for Paris (local Java, foot profile) — 2026-12-07: graph ~20 s build, ~570 MB RAM, custom-model request 89 ms
- [x] M2: zone GeoJSON pipeline + scenic custom model; detour cap working — 2026-12-07: 6 golden routes, all within +20%, scenic share 34–95% vs 22–58% for shortest, 57–435 ms
- [x] M3: API endpoint `/v1/route` — 2026-12-07: stops, highlights, Google Maps link, cache, error codes; 15 tests. Nathan's 23 Nov walk: +13%, 48% → 85% in scenic zones, 0.9 s
- [x] M4: web map page (MapLibre) with two routes + slider — 2026-12-07: search, map taps, draggable pins, stops, slider, route cards, places list, Google Maps link, share link, night warning; checked on desktop + phone screenshots and 14 automated click-through checks
- [ ] M5: walk 3 golden routes in Paris (incl. the 23 November one) and judge them — **kit ready 2026-12-07** (`make review` → `docs/review/`); **waiting for Nathan's scores**.
  - Finding 1: Paris maps most pavements as separate footways, so the busy-road penalty via `road_class` barely worked (Arc → Opéra shortest = 92% footway). Fixed with a `busy` penalty zone (10 m around trunk/primary/secondary roads). Busy-road share of scenic routes now 3–22% vs 9–84% for shortest.
  - Finding 2: a 15 m busy zone also swallowed the Seine's lower riverside paths (Notre-Dame → Eiffel fell from 95% to 60% scenic); 10 m + softer penalty restored 95%.
  - Finding 3: with the busy penalty, some trips had no candidate within budget; added a gentle fallback setting (strength 0.5).
  - Open: Gare du Nord → République now barely detours (+2%; was +16% along the canal). Nathan's 23 Nov walk takes ~1.7 s (target p95 < 1.5 s).
- [ ] M6: public repo + deploy — **deployment files ready 2026-12-07** (docker-compose, Dockerfiles, Caddy, setup/refresh scripts, CI, rate limit; guide in [DEPLOY.md](DEPLOY.md)). Repo made public 2026-12-07. Docker stack tested locally on Arm Linux (Colima): works. Waiting on: Oracle + Cloudflare accounts (Nathan)

## 13. Open-source project setup
*Why: anyone can use it, so they need to know how to.*

- [ ] `LICENSE` (MIT) + `DATA_LICENSE.md` (ODbL for derived data)
- [ ] `README.md`: what, demo, quick start, credit to OSM
- [ ] `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`
- [ ] `docs/add-a-city.md`
- [ ] Issue templates (bug, city request, scoring idea)
- [ ] CI: tests + lint on pull requests
- [ ] Decision records in `docs/adr/`

## 14. Open questions (decide these)
1. ~~Product name~~ → **TheBackpacker** ✅
2. ~~Code licence~~ → **MIT** ✅
3. ~~API language~~ → **Python (FastAPI)** ✅
4. v1 date and how much time per week.
5. Step-free routing in v1 or v2?
6. ~~Hosting~~ → v1: Oracle Cloud Always Free + Cloudflare Pages ✅. **⏰ Re-decide routing engine/API hosting at start of v2.**
7. Analytics: none, Plausible, Umami, or server logs only?
8. Second city for v3.

## 15. Decision log
| Date | Decision | Why |
|---|---|---|
| 2026-12-07 | Build on OpenStreetMap, not Google Maps APIs | Google's Routes API doesn't allow custom costs; cost; terms limit storing/mixing data |
| 2026-12-07 | GraphHopper over Valhalla | Custom models + GeoJSON areas express scenic scoring without forking; 10,000 users fits one server either way |
| 2026-12-07 | Primary user is a first-time tourist; "pretty" = iconic + views + local | Nathan's definition |
| 2026-12-07 | Open source, usable by anyone | Nathan's decision |
| 2026-12-07 | Start with simple zone-based costs, upgrade later; keep scoring outside the engine | Learn what "pretty" means from use; keep engine replaceable |
| 2026-12-07 | Name: TheBackpacker | Nathan's decision |
| 2026-12-07 | Code licence: MIT | Simple, widely used; data stays ODbL |
| 2026-12-07 | API in Python (FastAPI) | Same language as the data pipeline |
| 2026-12-07 | Frontend v1: plain MapLibre + Vite; **move to React in v2** | Fast to start; React once the UI grows (styles, highlights list, share links) |
| 2026-12-07 | Hosting: no budget limit | Nathan's decision; provider still open |
| 2026-12-07 | v1 hosting free: Oracle Cloud Always Free (engine + API) + Cloudflare Pages (web) | Only free option with enough RAM for GraphHopper; Docker makes moving easy. Re-decide at v2 |
| 2026-12-07 | Scenic weights are penalties only (priority ≤ 1) | GraphHopper 11.1 custom-model docs |
