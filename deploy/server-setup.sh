#!/usr/bin/env bash
# One-time setup on a fresh Ubuntu 24.04 server (Oracle Cloud Ampere A1 or any VPS).
# Run as the default user (ubuntu) from the repo folder:  bash deploy/server-setup.sh
set -euo pipefail

echo "==> Installing Docker, Compose, git, make"
sudo apt-get update -y
sudo apt-get install -y docker.io docker-compose-v2 git make
sudo usermod -aG docker "$USER"

echo "==> Opening ports 80 and 443 in the server firewall"
# Oracle's Ubuntu images ship iptables rules that reject everything except SSH,
# even after you open the ports in the Oracle console. Both are needed.
if ! sudo iptables -C INPUT -p tcp -m multiport --dports 80,443 -m state --state NEW -j ACCEPT 2>/dev/null; then
  sudo iptables -I INPUT 1 -p tcp -m multiport --dports 80,443 -m state --state NEW -j ACCEPT
fi
if command -v netfilter-persistent >/dev/null; then sudo netfilter-persistent save; fi

if [ ! -f .env ]; then
  cp .env.example .env
  ip=$(curl -fsS https://api.ipify.org || true)
  if [ -n "$ip" ]; then sed -i "s/^DOMAIN=.*/DOMAIN=${ip//./-}.sslip.io/" .env; fi
  echo "==> Created .env (DOMAIN=${ip//./-}.sslip.io). Edit CORS_ORIGINS once the website has an address."
fi

echo "==> Building images"
sudo docker compose build

echo "==> Building map data and scenic zones (downloads ~330 MB, a few minutes)"
sudo docker compose run --rm api make data zones

echo "==> Starting"
sudo docker compose up -d
echo "Done. GraphHopper needs ~30 s to build the graph on first start."
echo "Check: curl https://\$(grep ^DOMAIN= .env | cut -d= -f2)/healthz"
