CITY ?= paris
GH_VERSION ?= 11.1
GH_JAR := bin/graphhopper-web-$(GH_VERSION).jar
EXTRACT_URL := $(shell awk '/^extract_url:/{print $$2}' cities/$(CITY).yaml)
BBOX := $(shell awk '/^bbox:/{print $$2}' cities/$(CITY).yaml)
JAVA_OPTS ?= -Xmx2g

.PHONY: help data graphhopper run clean-graph test-route zones golden test api web review

help:
	@echo "make data         download + clip OSM extract for CITY=$(CITY)"
	@echo "make graphhopper  download GraphHopper $(GH_VERSION)"
	@echo "make run          import (first time) and start GraphHopper on :8989"
	@echo "make test-route   ask for one walking route (Gare de Lyon -> Louvre)"
	@echo "make zones        build scenic zones (data/$(CITY)/zones.geojson)"
	@echo "make golden       compare shortest vs scenic on golden routes (needs make run)"
	@echo "make api          start the Route API on :8000 (needs make run)"
	@echo "make web          start the map page on :5173 (needs make api)"
	@echo "make review       write the golden-route review kit (docs/review/)"
	@echo "make test         unit tests"
	@echo "make clean-graph  delete the built graph (rebuild on next run)"

data/region.osm.pbf:
	mkdir -p data
	curl -L --fail -o $@ $(EXTRACT_URL)

data/$(CITY).osm.pbf: data/region.osm.pbf cities/$(CITY).yaml
	osmium extract --bbox $(BBOX) --strategy smart --overwrite -o $@ $<

data: data/$(CITY).osm.pbf

$(GH_JAR):
	mkdir -p bin
	curl -L --fail -o $@ https://github.com/graphhopper/graphhopper/releases/download/$(GH_VERSION)/graphhopper-web-$(GH_VERSION).jar

graphhopper: $(GH_JAR)

run: data graphhopper
	java $(JAVA_OPTS) -jar $(GH_JAR) server config/graphhopper.yml

clean-graph:
	rm -rf graph-cache/$(CITY)

test-route:
	curl -s "http://localhost:8989/route?point=48.8443,2.3744&point=48.8606,2.3376&profile=foot&points_encoded=false" \
	  | python3 -c "import sys,json;p=json.load(sys.stdin)['paths'][0];print(f\"{p['distance']:.0f} m, {p['time']/60000:.1f} min\")"

data/$(CITY)/zones.geojson data/$(CITY)/highlights.geojson &: data/$(CITY).osm.pbf pipeline/build_zones.py
	uv run python -m pipeline.build_zones --city $(CITY)

zones: data/$(CITY)/zones.geojson

golden: zones
	uv run python -m api.golden --city $(CITY) --detour $(or $(DETOUR),0.2)

test:
	uv run pytest -q

api:
	uv run uvicorn api.app:app --reload --port 8000

web:
	cd web && npm install --silent && npx vite --port 5173

review: zones
	uv run python -m api.review --city $(CITY) --detour $(or $(DETOUR),0.2)
