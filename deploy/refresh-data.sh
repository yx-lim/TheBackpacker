#!/usr/bin/env bash
# Weekly: fresh OpenStreetMap data, zones and graph. Run from the repo folder.
# Cron (Sunday 04:00):  0 4 * * 0 cd /home/ubuntu/TheBackpacker && bash deploy/refresh-data.sh >> refresh.log 2>&1
set -euo pipefail
date
rm -f data/region.osm.pbf data/*.osm.pbf
docker compose run --rm api make data zones
# Rebuild the graph from the new extract, then restart the API so it loads new zones.
docker compose stop graphhopper
docker compose rm -f graphhopper
docker volume rm "$(basename "$PWD" | tr '[:upper:]' '[:lower:]')_graph" || true
docker compose up -d graphhopper
sleep 60
docker compose restart api
curl -fsS "https://$(grep ^DOMAIN= .env | cut -d= -f2)/healthz" && echo " refreshed"
