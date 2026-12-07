import type * as GeoJSON from "geojson";
import maplibregl, { GeoJSONSource, LngLatBoundsLike, Marker } from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import "./style.css";

// ---------- Types ----------
type LonLat = [number, number];
interface Place {
  label: string;
  lonlat: LonLat;
}
interface Highlight {
  name: string;
  kind: string;
  wikidata: string | null;
  lon: number;
  lat: number;
  along_m: number;
}
interface RouteOut {
  distance_m: number;
  duration_s: number;
  geometry: GeoJSON.LineString;
  highlights_count: number;
  google_maps_url: string;
  extra_pct?: number;
  highlights?: Highlight[];
}
interface RouteResponse {
  city: string;
  shortest: RouteOut;
  scenic: RouteOut | null;
  scenic_available: boolean;
}
interface City {
  name: string;
  bbox: [number, number, number, number];
}

// ---------- Config ----------
const API = (import.meta.env.VITE_API_URL as string | undefined) ?? "/api";
const MAP_STYLE = "https://tiles.openfreemap.org/styles/positron";
const NOMINATIM = "https://nominatim.openstreetmap.org/search";
const MAX_STOPS = 3;
const KIND_ICON: Record<string, string> = {
  attraction: "★", viewpoint: "👁", bridge: "⌒", museum: "🏛", historic: "🏰",
  place_of_worship: "⛪", canal: "≈", park: "🌳", market: "🧺",
};

// ---------- State ----------
// places[0] = start, places[last] = destination, in between = stops.
let places: (Place | null)[] = [null, null];
let activeIndex = 0;
let detour = 0.2;
let selected: "scenic" | "shortest" = "scenic";
let last: RouteResponse | null = null;
let cities: City[] = [];
let markers: Marker[] = [];
let inflight: AbortController | null = null;

const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;

// ---------- Map ----------
const map = new maplibregl.Map({
  container: "map",
  style: MAP_STYLE,
  center: [2.3376, 48.8606],
  zoom: 12.5,
  attributionControl: { compact: true },
});
map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");

const empty: GeoJSON.FeatureCollection = { type: "FeatureCollection", features: [] };
let mapReady = false;

map.on("load", () => {
  map.addSource("shortest", { type: "geojson", data: empty });
  map.addSource("scenic", { type: "geojson", data: empty });
  map.addSource("highlights", { type: "geojson", data: empty });

  map.addLayer({
    id: "shortest-line", type: "line", source: "shortest",
    layout: { "line-cap": "round", "line-join": "round" },
    paint: { "line-color": "#6b7280", "line-width": 4, "line-dasharray": [1, 2], "line-opacity": 0.9 },
  });
  map.addLayer({
    id: "scenic-casing", type: "line", source: "scenic",
    layout: { "line-cap": "round", "line-join": "round" },
    paint: { "line-color": "#ffffff", "line-width": 9 },
  });
  map.addLayer({
    id: "scenic-line", type: "line", source: "scenic",
    layout: { "line-cap": "round", "line-join": "round" },
    paint: { "line-color": "#0e8a6e", "line-width": 5 },
  });
  map.addLayer({
    id: "hl-dots", type: "circle", source: "highlights",
    paint: {
      "circle-radius": 6, "circle-color": "#e8a33d",
      "circle-stroke-color": "#ffffff", "circle-stroke-width": 2,
    },
  });
  map.addLayer({
    id: "hl-labels", type: "symbol", source: "highlights", minzoom: 13.5,
    layout: {
      "text-field": ["get", "name"], "text-size": 12, "text-offset": [0, 1.1],
      "text-anchor": "top", "text-font": ["Noto Sans Regular"], "text-optional": true,
    },
    paint: { "text-color": "#3b2a10", "text-halo-color": "#ffffff", "text-halo-width": 1.5 },
  });

  map.on("click", "hl-dots", (e) => {
    const f = e.features?.[0];
    if (!f) return;
    new maplibregl.Popup({ offset: 10 })
      .setLngLat(e.lngLat)
      .setText(`${KIND_ICON[f.properties.kind] ?? "•"} ${f.properties.name}`)
      .addTo(map);
  });
  map.on("mouseenter", "hl-dots", () => (map.getCanvas().style.cursor = "pointer"));
  map.on("mouseleave", "hl-dots", () => (map.getCanvas().style.cursor = ""));

  map.on("click", (e) => {
    if (map.queryRenderedFeatures(e.point, { layers: ["hl-dots"] }).length) return;
    const lonlat: LonLat = [round(e.lngLat.lng), round(e.lngLat.lat)];
    setPlace(targetIndex(), { label: `Pin ${lonlat[1].toFixed(4)}, ${lonlat[0].toFixed(4)}`, lonlat });
  });

  mapReady = true;
  if (last) drawRoute(true); // a route may have arrived before the map finished loading
});

// ---------- Places / fields ----------
function round(x: number) {
  return Math.round(x * 1e5) / 1e5;
}

function fieldName(i: number) {
  if (i === 0) return "Start";
  if (i === places.length - 1) return "Destination";
  return `Stop ${i}`;
}

function markerLetter(i: number) {
  if (i === 0) return "A";
  if (i === places.length - 1) return "B";
  return String(i);
}

/** Where a map tap goes: the focused field, else the first empty one, else the destination. */
function targetIndex() {
  if (places[activeIndex] === null) return activeIndex;
  const firstEmpty = places.findIndex((p) => p === null);
  return firstEmpty >= 0 ? firstEmpty : places.length - 1;
}

function renderFields() {
  const box = $("fields");
  box.replaceChildren();
  places.forEach((p, i) => {
    const row = document.createElement("div");
    row.className = "field" + (i === activeIndex ? " active" : "");
    const badge = document.createElement("span");
    badge.className = "badge" + (i === 0 ? " start" : i === places.length - 1 ? " end" : "");
    badge.textContent = markerLetter(i);
    const input = document.createElement("input");
    input.type = "search";
    input.placeholder = fieldName(i);
    input.setAttribute("aria-label", fieldName(i));
    input.value = p?.label ?? "";
    input.addEventListener("focus", () => {
      activeIndex = i;
      document.querySelectorAll(".field").forEach((el, j) => el.classList.toggle("active", j === i));
    });
    input.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") {
        ev.preventDefault();
        void search(i, input.value);
      }
    });
    row.append(badge, input);
    if (i > 0 && i < places.length - 1) {
      const rm = document.createElement("button");
      rm.type = "button";
      rm.className = "remove";
      rm.setAttribute("aria-label", `Remove ${fieldName(i)}`);
      rm.textContent = "×";
      rm.onclick = () => {
        places.splice(i, 1);
        activeIndex = Math.min(activeIndex, places.length - 1);
        update();
      };
      row.append(rm);
    }
    box.append(row);
  });
  $<HTMLButtonElement>("add-stop").disabled = places.length - 2 >= MAX_STOPS;
}

function renderMarkers() {
  markers.forEach((m) => m.remove());
  markers = [];
  places.forEach((p, i) => {
    if (!p) return;
    // MapLibre sets `transform` on the marker element itself, so the rotated
    // teardrop shape lives in a child element.
    const el = document.createElement("div");
    const shape = document.createElement("div");
    shape.className = "pin" + (i === 0 ? " start" : i === places.length - 1 ? " end" : "");
    const letter = document.createElement("span");
    letter.textContent = markerLetter(i);
    shape.append(letter);
    el.append(shape);
    const m = new maplibregl.Marker({ element: el, draggable: true, anchor: "bottom", offset: [0, -4] }).setLngLat(p.lonlat).addTo(map);
    m.on("dragend", () => {
      const ll = m.getLngLat();
      const lonlat: LonLat = [round(ll.lng), round(ll.lat)];
      setPlace(i, { label: `Pin ${lonlat[1].toFixed(4)}, ${lonlat[0].toFixed(4)}`, lonlat });
    });
    markers.push(m);
  });
}

function setPlace(i: number, p: Place) {
  places[i] = p;
  const next = places.findIndex((x) => x === null);
  activeIndex = next >= 0 ? next : i;
  update();
}

function update() {
  renderFields();
  renderMarkers();
  writeHash();
  void fetchRoute();
}

$("add-stop").addEventListener("click", () => {
  if (places.length - 2 >= MAX_STOPS) return;
  places.splice(places.length - 1, 0, null);
  activeIndex = places.length - 2;
  renderFields();
  (document.querySelectorAll<HTMLInputElement>("#fields input")[activeIndex])?.focus();
  setHint("Type the stop and press Enter, or tap the map.");
});

$("locate").addEventListener("click", () => {
  if (!navigator.geolocation) return showError("Your browser can't share its location.");
  setHint("Finding you…");
  navigator.geolocation.getCurrentPosition(
    (pos) => {
      setHint("");
      setPlace(0, {
        label: "My location",
        lonlat: [round(pos.coords.longitude), round(pos.coords.latitude)],
      });
    },
    () => showError("Couldn't get your location. Type a place or tap the map instead."),
    { enableHighAccuracy: true, timeout: 10000 },
  );
});

// ---------- Search (Nominatim: max 1 request/second, only on Enter) ----------
async function search(i: number, q: string) {
  q = q.trim();
  if (!q) return;
  const params = new URLSearchParams({ q, format: "jsonv2", limit: "1", "accept-language": "en" });
  const city = cities[0];
  if (city) {
    const [w, s, e, n] = city.bbox;
    params.set("viewbox", `${w},${n},${e},${s}`);
    params.set("bounded", "1");
  }
  setHint("Searching…");
  try {
    const r = await fetch(`${NOMINATIM}?${params}`);
    const hits = (await r.json()) as { lat: string; lon: string; name?: string; display_name: string }[];
    if (!hits.length) return showError(`No match for "${q}" in the supported area.`);
    setHint("");
    const h = hits[0];
    setPlace(i, { label: h.name || h.display_name.split(",")[0], lonlat: [round(+h.lon), round(+h.lat)] });
  } catch {
    showError("Search is unavailable right now. Tap the map instead.");
  }
}

// ---------- Detour slider ----------
const slider = $<HTMLInputElement>("detour");
let sliderTimer: number | undefined;
slider.addEventListener("input", () => {
  detour = +slider.value / 100;
  $("detour-label").textContent = `${slider.value}%`;
  window.clearTimeout(sliderTimer);
  sliderTimer = window.setTimeout(() => {
    writeHash();
    void fetchRoute();
  }, 250);
});

// ---------- Route ----------
async function fetchRoute() {
  const ready = places.every((p) => p !== null);
  if (!ready) {
    clearRoute();
    setHint(places[0] ? "Now pick where you're going." : "Type a place and press Enter, or tap the map.");
    return;
  }
  const pts = places as Place[];
  const params = new URLSearchParams({
    from: `${pts[0].lonlat[1]},${pts[0].lonlat[0]}`,
    to: `${pts[pts.length - 1].lonlat[1]},${pts[pts.length - 1].lonlat[0]}`,
    detour: detour.toFixed(2),
  });
  pts.slice(1, -1).forEach((p) => params.append("via", `${p.lonlat[1]},${p.lonlat[0]}`));

  inflight?.abort();
  inflight = new AbortController();
  document.body.classList.add("loading");
  setHint("Finding the scenic way…");
  try {
    const r = await fetch(`${API}/v1/route?${params}`, { signal: inflight.signal });
    const body = await r.json();
    if (!r.ok) {
      const code = body?.error?.code;
      const names = cities.map((c) => c.name[0].toUpperCase() + c.name.slice(1)).join(", ") || "Paris";
      if (code === "OUT_OF_AREA") return showError(`TheBackpacker only covers ${names} for now. Keep all points inside it.`);
      if (code === "NO_ROUTE") return showError("There's no walking route between these points. Try moving a pin.");
      return showError(body?.error?.message ?? "Something went wrong.");
    }
    last = body as RouteResponse;
    hideError();
    setHint("");
    drawRoute(true);
  } catch (e) {
    if ((e as Error).name !== "AbortError") showError("Can't reach the route server. Is `make api` running?");
  } finally {
    document.body.classList.remove("loading");
  }
}

function clearRoute() {
  last = null;
  $("result").hidden = true;
  if (!mapReady) return;
  for (const id of ["shortest", "scenic", "highlights"]) {
    (map.getSource(id) as GeoJSONSource | undefined)?.setData(empty);
  }
}

function fmtMin(s: number) {
  const m = Math.round(s / 60);
  return m >= 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${m} min`;
}
function fmtKm(m: number) {
  return m >= 1000 ? `${(m / 1000).toFixed(1)} km` : `${Math.round(m)} m`;
}

function drawRoute(fit: boolean) {
  if (!last) return;
  if (!mapReady) {
    renderPanel();
    return; // map layers are drawn on "load"
  }
  const { shortest, scenic } = last;
  if (!scenic) selected = "shortest";
  const asFeature = (r: RouteOut | null): GeoJSON.FeatureCollection =>
    r ? { type: "FeatureCollection", features: [{ type: "Feature", properties: {}, geometry: r.geometry }] } : empty;
  renderPanel();
  (map.getSource("shortest") as GeoJSONSource).setData(asFeature(shortest));
  (map.getSource("scenic") as GeoJSONSource).setData(asFeature(scenic));

  // Selected route on top; the other one faded.
  const scenicOn = selected === "scenic";
  map.setPaintProperty("scenic-line", "line-opacity", scenicOn ? 1 : 0.35);
  map.setPaintProperty("scenic-casing", "line-opacity", scenicOn ? 1 : 0.35);
  map.setPaintProperty("shortest-line", "line-opacity", scenicOn ? 0.7 : 1);
  if (scenicOn) map.moveLayer("shortest-line", "scenic-casing");
  else map.moveLayer("shortest-line", "hl-dots");

  const hls = scenic?.highlights ?? [];
  (map.getSource("highlights") as GeoJSONSource).setData({
    type: "FeatureCollection",
    features: scenicOn
      ? hls.map((h) => ({
          type: "Feature", properties: { name: h.name, kind: h.kind },
          geometry: { type: "Point", coordinates: [h.lon, h.lat] },
        }))
      : [],
  });

  if (fit) {
    const coords = [...shortest.geometry.coordinates, ...(scenic?.geometry.coordinates ?? [])];
    const lons = coords.map((c) => c[0]);
    const lats = coords.map((c) => c[1]);
    const bounds: LngLatBoundsLike = [
      [Math.min(...lons), Math.min(...lats)],
      [Math.max(...lons), Math.max(...lats)],
    ];
    // Keep the route clear of the panel (left column on desktop, bottom sheet on phones).
    const panel = $("panel").getBoundingClientRect();
    const wide = window.innerWidth > 760;
    map.fitBounds(bounds, {
      padding: wide
        ? { top: 50, bottom: 50, left: panel.right + 40, right: 60 }
        : { top: 50, bottom: window.innerHeight - panel.top + 30, left: 30, right: 30 },
      duration: 600,
    });
  }
}

function renderPanel() {
  if (!last) return;
  const { shortest, scenic } = last;
  if (!scenic) selected = "shortest";
  const scenicOn = selected === "scenic";
  const hls = scenic?.highlights ?? [];
  // Cards
  $("shortest-main").textContent = fmtMin(shortest.duration_s);
  $("shortest-sub").textContent = `${fmtKm(shortest.distance_m)} · quickest`;
  const cardScenic = $<HTMLButtonElement>("card-scenic");
  if (scenic) {
    const extraMin = Math.round((scenic.duration_s - shortest.duration_s) / 60);
    $("scenic-main").textContent = fmtMin(scenic.duration_s);
    $("scenic-sub").textContent =
      `${fmtKm(scenic.distance_m)} · +${extraMin} min · ${hls.length} sights`;
    cardScenic.disabled = false;
  } else {
    $("scenic-main").textContent = "Not available";
    $("scenic-sub").textContent = "Try allowing more extra walking";
    cardScenic.disabled = true;
  }
  cardScenic.classList.toggle("active", scenicOn);
  cardScenic.setAttribute("aria-pressed", String(scenicOn));
  $("card-shortest").classList.toggle("active", !scenicOn);
  $("card-shortest").setAttribute("aria-pressed", String(!scenicOn));

  const chosen = scenicOn && scenic ? scenic : shortest;
  $<HTMLAnchorElement>("gmaps").href = chosen.google_maps_url;

  // Notice: night-time parks (risk R1 in the PRD)
  const hour = +new Intl.DateTimeFormat("en-GB", { hour: "numeric", hour12: false, timeZone: "Europe/Paris" })
    .format(new Date());
  const notice = $("notice");
  notice.hidden = !(scenicOn && (hour >= 20 || hour < 7));
  notice.textContent = "It's dark out: some parks close at night and may not be open on this route.";

  // Highlights list
  const list = $("highlights");
  list.replaceChildren();
  $("hl-title").hidden = !scenicOn || hls.length === 0;
  if (scenicOn) {
    for (const h of hls) {
      const li = document.createElement("li");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.innerHTML = `<span class="icon" aria-hidden="true"></span><span class="name"></span><span class="at"></span>`;
      btn.querySelector(".icon")!.textContent = KIND_ICON[h.kind] ?? "•";
      btn.querySelector(".name")!.textContent = h.name;
      btn.querySelector(".at")!.textContent = fmtKm(h.along_m);
      btn.onclick = () => map.flyTo({ center: [h.lon, h.lat], zoom: 16 });
      li.append(btn);
      list.append(li);
    }
  }
  $("result").hidden = false;

}

$("card-scenic").addEventListener("click", () => {
  selected = "scenic";
  drawRoute(false);
});
$("card-shortest").addEventListener("click", () => {
  selected = "shortest";
  drawRoute(false);
});

// ---------- Messages ----------
function setHint(t: string) {
  const h = $("hint");
  h.textContent = t;
  h.hidden = !t;
}
function showError(msg: string) {
  const e = $("error");
  e.textContent = msg;
  e.hidden = false;
  setHint("");
}
function hideError() {
  $("error").hidden = true;
}

// ---------- Shareable URL (#from=lat,lon&via=lat,lon&to=lat,lon&detour=20) ----------
function writeHash() {
  const q = new URLSearchParams();
  const ll = (p: Place) => `${p.lonlat[1]},${p.lonlat[0]}`;
  if (places[0]) q.set("from", ll(places[0]));
  places.slice(1, -1).forEach((p) => p && q.append("via", ll(p)));
  const end = places[places.length - 1];
  if (end) q.set("to", ll(end));
  q.set("detour", String(Math.round(detour * 100)));
  history.replaceState(null, "", `#${q}`);
}

function readHash() {
  const q = new URLSearchParams(location.hash.slice(1));
  const parse = (s: string | null): Place | null => {
    if (!s) return null;
    const [lat, lon] = s.split(",").map(Number);
    return Number.isFinite(lat) && Number.isFinite(lon)
      ? { label: `Pin ${lat.toFixed(4)}, ${lon.toFixed(4)}`, lonlat: [lon, lat] }
      : null;
  };
  const d = Number(q.get("detour"));
  if (Number.isFinite(d) && q.has("detour")) {
    detour = Math.min(Math.max(d, 0), 50) / 100;
    slider.value = String(Math.round(detour * 100));
    $("detour-label").textContent = `${slider.value}%`;
  }
  places = [parse(q.get("from")), ...q.getAll("via").slice(0, MAX_STOPS).map(parse), parse(q.get("to"))];
  activeIndex = Math.max(places.findIndex((p) => p === null), 0);
  update();
}

// ---------- Boot ----------
readHash();
fetch(`${API}/v1/cities`)
  .then((r) => r.json())
  .then((b: { cities: City[] }) => (cities = b.cities))
  .catch(() => showError("Can't reach the route server. Is `make api` running?"));
