# Deploying TheBackpacker (v1: free)

```
Browser ──▶ Cloudflare Pages (web/, static)            free
   │
   └─ HTTPS ─▶ Oracle Cloud Always Free Arm server     free
               Caddy (HTTPS) ─▶ API ─▶ GraphHopper
```

Total: €0. A domain is optional (≈€10/year); without one, use `<ip-with-dashes>.sslip.io`.

> ⏰ v1 only. At the start of v2, choose hosting for the routing engine and API again (ADR-008).

---

## Test locally first (optional, Mac)
```sh
brew install colima docker docker-compose
colima start --cpu 4 --memory 8 --vm-type vz      # Arm Linux, like Oracle's servers
DOMAIN=:80 docker compose -f docker-compose.yml -f deploy/compose.local.yml up -d --build
curl localhost:8088/healthz
DOMAIN=:80 docker compose -f docker-compose.yml -f deploy/compose.local.yml down
colima stop
```
Tested 2026-12-07 (Colima, Arm Linux, 4 CPU / 8 GB): images build in ~47 s; data pipeline works in the container (same output as on macOS within 0.002%); stack healthy; same routes as local; rate limit holds and a spoofed `X-Forwarded-For` doesn't bypass it; memory ~800 MB in total (GraphHopper ~730 MB, API ~70 MB, Caddy ~11 MB). Warm timing: 0.44–0.49 s for a normal trip, 2.0–2.3 s for the 10.7 km walk with a stop.

## Checklist

### A. Oracle Cloud server (you, ~20 min)
- [ ] Sign up at cloud.oracle.com (card needed for identity; Always Free resources are not charged). **Pick the home region carefully: you can't change it.** A region close to users (e.g. France Central/Paris, Germany Central/Frankfurt) is best, but free Arm capacity sometimes runs out in popular regions.
- [ ] Compute → Instances → Create:
  - Image: **Canonical Ubuntu 24.04** (aarch64)
  - Shape: **VM.Standard.A1.Flex**, 2 OCPU / 12 GB is plenty (the free allowance is up to 4 OCPU / 24 GB in total)
  - Networking: public IPv4 address **on**
  - SSH: upload your public key (`~/.ssh/id_ed25519.pub`)
  - If it says "Out of capacity": try another availability domain, or try again later.
- [ ] Networking → your VCN → Security List → **Add ingress rules**: TCP 80 and TCP 443 from `0.0.0.0/0`.
- [ ] Note the **public IP**.
- [ ] Check Oracle's current Always Free terms (idle servers can be reclaimed).

### B. Get the code onto the server
Private repo: give the server a **read-only deploy key**.
```sh
ssh ubuntu@<IP>
ssh-keygen -t ed25519 -f ~/.ssh/thebackpacker -N "" && cat ~/.ssh/thebackpacker.pub
# on your Mac, with the printed key saved as key.pub:
gh repo deploy-key add key.pub --repo yx-lim/TheBackpacker --title oracle-server
# back on the server:
printf 'Host github.com\n  IdentityFile ~/.ssh/thebackpacker\n' >> ~/.ssh/config
git clone git@github.com:yx-lim/TheBackpacker.git && cd TheBackpacker
```
(If the repo is public by then: `git clone https://github.com/yx-lim/TheBackpacker.git`.)

### C. Start it (on the server, ~10 min)
```sh
bash deploy/server-setup.sh
```
This installs Docker, opens ports 80/443 in the server's own firewall (Oracle's Ubuntu images block them even after step A), writes `.env` with `DOMAIN=<ip-with-dashes>.sslip.io`, builds the map data and zones, and starts Caddy + API + GraphHopper.

- [ ] `curl https://<DOMAIN>/healthz` → `{"ok":true,"graphhopper":true}`
- [ ] `curl "https://<DOMAIN>/v1/route?from=48.8443,2.3744&to=48.8606,2.3376"` returns two routes

If the HTTPS certificate fails with sslip.io, use a free DuckDNS name or your own domain (point an A record at the IP) and change `DOMAIN` in `.env`, then `docker compose up -d caddy`.

### D. Website on Cloudflare Pages (you, ~10 min)
- [ ] Cloudflare dashboard → Workers & Pages → Create → Pages → **Connect to Git** → pick `TheBackpacker` (works with private repos).
- [ ] Build settings: root directory `web`, build command `npm run build`, output directory `dist`.
- [ ] Environment variables: `VITE_API_URL=https://<DOMAIN>`, `NODE_VERSION=22`.
- [ ] Deploy and note the address, e.g. `https://thebackpacker.pages.dev`.
- [ ] On the server: set `CORS_ORIGINS=https://thebackpacker.pages.dev` in `.env`, then `docker compose up -d api`.

Every push to `main` redeploys the website automatically. To update the server: `git pull && docker compose up -d --build`.

### E. Keep it running
- [ ] Weekly data refresh (`crontab -e` on the server):
  `0 4 * * 0 cd /home/ubuntu/TheBackpacker && bash deploy/refresh-data.sh >> refresh.log 2>&1`
- [ ] Free uptime monitor (UptimeRobot or Better Stack) on `https://<DOMAIN>/healthz`.
- [ ] Rate limit: 30 route requests per minute per IP (`RATE_LIMIT_PER_MIN` in `.env`).

### F. Final checks
- [ ] Website loads on a phone; your 23 Nov walk works through the share link.
- [ ] Map credit "© OpenStreetMap contributors" visible.
- [ ] Search uses the public Nominatim (max 1 request/second, only on Enter). If traffic grows, self-host Photon (ARCHITECTURE §11).
- [ ] Only ports 22, 80, 443 open; GraphHopper and the API are not reachable directly.

---

## Files
| File | What |
|---|---|
| `docker-compose.yml` | Caddy → API → GraphHopper |
| `deploy/graphhopper.Dockerfile` | GraphHopper 11.1 on Java 21 (Arm + x86) |
| `deploy/api.Dockerfile` | API + data pipeline (osmium, uv) |
| `deploy/Caddyfile` | HTTPS + compression |
| `deploy/server-setup.sh` | one-time server setup |
| `deploy/refresh-data.sh` | weekly OSM refresh |
| `.env.example` | settings |
| `.github/workflows/ci.yml` | tests + web build on every push |
