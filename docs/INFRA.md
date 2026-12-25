# Raspberry Pi and infrastructure (Phase 7)

Design for I1–I6 in [ANALYSIS.md](ANALYSIS.md). Everything below was checked
on the Pi itself over SSH on 2026-12-25, read-only: nothing was installed or
changed.

## The Pi today (I1)

| | Found | Enough? |
|---|---|---|
| Model | Raspberry Pi 4 Model B, 4 cores | ✅ |
| RAM | 3.7 GiB, 3.2 GiB free; 2 GiB zram swap | ✅ The app needs about 150–250 MB. |
| OS | Debian 13 (trixie), 64-bit (aarch64), kernel 6.12 | ✅ Already what I1 asked for. |
| Python | 3.13.5, SQLite 3.46.1 | ✅ No extra runtime needed. |
| Storage | 32 GB SD card, 21 GB free, no SSD | ⚠️ See below. |
| Health | up 40 days, load 0.0–0.1, 51 °C, never throttled | ✅ |
| Network | public IP on a different connection from this Mac | ✅ |

**Storage.** Large writes reach 13.5 MB/s, but small synced writes only
**0.8 MB/s (about 200 a second)**, which is what SQLite does on every commit.
That rules out writing every fetched price to disk. So:

- `reference.sqlite` (cities, hubs, codes) and the **route network** live on
  the SD card: written once a month, read constantly.
- The **price cache lives in memory**, in the app process (a dict with
  expiry times, at most a few tens of MB). It is disposable anyway (P5); a
  restart just means a few minutes of uncached searches.
- SQLite runs in WAL mode.
- An SSD is **not needed for v1**. Worth it later if the SD card wears out or
  phase 2 traffic grows.

**Already running on the Pi** (not to be touched): `copycat@live` (a trading
bot with real money) and `copycat@sandbox`, `capiamo` (uvicorn on port 9090,
behind nginx on 6969 with HTTPS and a password), nginx (80, 6969), firewalld,
fail2ban, and cron jobs that set up **policy routing** for the `vpnuser`
account (iptables marks and a separate routing table through `wlan0`).

## Docker or not (I2, and D7)

**Decision (2026-12-25): no Docker.** D7 changed from Docker Compose to a
plain **systemd service with a Python virtual environment**, the way
`capiamo` already runs:

- Docker rewrites iptables/nftables rules and adds its own zones next to
  firewalld. This Pi relies on custom iptables marks and policy routing for
  the copycat bot, which trades real money. A networking surprise there costs
  more than anything Docker saves.
- Everything Docker would bring is already on the Pi: Python 3.13, SQLite,
  nginx, systemd.
- The app has no system dependencies beyond Python packages, so a venv is
  enough, and moving to another machine in phase 2 is `git clone`, create a
  venv, copy one unit file.

**Proposed layout:**

| What | Where |
|---|---|
| Code | `/home/luca/lazy_traveler` (git clone of the repo) |
| Virtual env | `/home/luca/lazy_traveler/.venv` |
| Data (SQLite, raw downloads) | `/home/luca/lazy_traveler/data/` |
| Service | `lazy-traveler.service`: uvicorn on **127.0.0.1:8090**, user `luca`, restart on failure, memory limit 400 MB |
| Refresh jobs | systemd timers: route network monthly (airlines, FlixBus), Trenitalia nightly batch of about 200 pairs (N3) |
| Logs | journald (`journalctl -u lazy-traveler`) |

Port 8090 is free, and binding it to `127.0.0.1` means it is reachable only
through nginx: no firewall change needed for phase 1 at home.

## Operators from the Pi (I3)

Checked from the Pi with the same requests as the spikes:

| Operator | From the Pi |
|---|---|
| Ryanair | ✅ airports and fares, 200 |
| easyJet | ✅ route map and fares, 200 |
| FlixBus | ✅ autocomplete, 200 |
| Trenitalia | ✅ a real search, Milan → Rome 10 Feb 2027, prices from €44.90, 2.8 s |
| Wizz Air | ✅ with Python (homepage, version 29.33.0, the same as from the Mac). **`curl` gets `405`**: Wizz Air rejects curl's connection fingerprint, not the Pi's address. The app uses Python's HTTP client, so this doesn't affect it, but quick manual checks with curl will look like a block. |

Still to do from the Pi: run the full spikes there once the code is installed
(the price searches, not only single requests), to compare speeds with the
Mac.

## Backups (I4)

| Data | Value | Backup |
|---|---|---|
| `data/curated/` (hand-checked Trenitalia ids, overrides) | High: hours of manual work | Already in **git** |
| `reference.sqlite` | Low: rebuilt in about 5 minutes | None needed |
| Route network (in `reference.sqlite`) | Medium: Trenitalia takes about a month of nightly probes to rebuild | **Nightly copy** with `sqlite3 .backup`, keep 7, plus a weekly copy to the Mac with `rsync` over SSH |
| Price cache | None (in memory) | — |
| Logs | Low | journald rotation |

`rsync` is on the Pi. The SQLite command-line tool isn't, so the backup uses
Python's `sqlite3` backup API (one short script, run by a systemd timer).

## Logging and monitoring (I5)

- Every operator request is logged as one line: operator, kind (routes /
  price), status, duration, number of results. Errors carry the type from P1
  (`Blocked`, `Timeout`, `Unavailable`, `FormatChanged`).
- A **`/status` page** (behind the same password as phase 1, see I6) shows
  per operator: last success, success rate and median time over the last
  hour and the last day, the circuit breaker state (P6), and the last route
  refresh with its result (`route_refresh`, N3).
- **Alerts:** a `FormatChanged`, a breaker that stays open for more than 2
  hours, or a failed route refresh writes a warning to the log. Sending it
  somewhere (e-mail, Telegram) is a later step; the status page is enough to
  start.
- Pi health (disk free, temperature) is already easy to see over SSH; not
  part of the app.

## Exposure (I6)

**Goal (decided 2026-12-25):** the web app will be **open to anyone**, from
any browser. That comes later, after M7; until then nobody but the user
reaches it. **No router port is opened at any stage.**

**While building:** the app runs on the Mac (`http://localhost:8090`).

**On the Pi, before going public: SSH tunnel.** The app listens only on
`127.0.0.1:8090`. From the Mac:

```bash
ssh -N -L 8090:127.0.0.1:8090 raspberrypi
```

then `http://localhost:8090` in the Mac's browser is served by the Pi. It
uses the SSH port that is already reachable (6666), so it works from
anywhere, with no router, firewalld or nginx change, and nothing exposed.

**Going public (after M7):**

- **Cloudflare Tunnel** (D8) fits this Pi best: `cloudflared` makes an
  outbound connection, so no router port and no firewalld change, real HTTPS
  with a domain, and Cloudflare's rate limiting in front. Not installed yet.
- Needs a domain name (any registrar, then its DNS moved to Cloudflare) and a
  free Cloudflare account, both created by the user. Setting it up needs no
  access to the home router, so it can be done from anywhere.
- Router port forwarding + nginx + a certificate was considered and dropped:
  it needs the router, shows the home IP to every visitor, and puts all
  traffic straight on the Pi.
- **Abuse protection**, in this order: per-visitor limit (e.g. 10 searches an
  hour per IP, done in the app and in Cloudflare), the global operator rate
  limit (P4), the price cache shared between visitors, and a search queue
  when too many run at once (at most 3 concurrent searches on the Pi).
- The Pi's home IP is then hidden behind Cloudflare, which also protects
  `copycat` and `capiamo` on the same connection.

## As built in M6 (2026-12-25)

- Installed as planned: `/home/luca/lazy_traveler`, a venv made with the
  Pi's own Python 3.13 and `pip install --require-hashes -r
  deploy/requirements.lock`. No `uv` on the Pi. Steps in
  [deploy/README.md](../deploy/README.md).
- `data/raw` was copied from the Mac with rsync, not downloaded again.
  `build-reference` took 22 s on the Pi.
- From the Pi, the route refresh found the same routes as the Mac in 7 s:
  Ryanair 1,001, Wizz Air 471, easyJet 285, FlixBus 5,599. The live check
  passed for all five operators.
- `lazy-traveler.service` runs on 127.0.0.1:8090 with `ProtectSystem=strict`
  and write access only to `data/`. Four timers: backup at 02:30, Trenitalia
  at 03:00 (200 pairs), routes on the 1st of the month, live check on
  Mondays.
- First search on the Pi (Rome, 3 → 7 Feb 2027, ≥ 300 km): 166
  destinations in about 30 s, 10 trips. The app used 86 MB, and the load
  stayed near 0.
- Not changed: nginx, firewalld, the router, copycat and capiamo (both still
  active).
- Skipped for now: the weekly copy of the backups to the Mac.

## What is needed, in order

1. **Nothing to buy or install for phase 1** (D7: systemd): the Pi already
   has Python, SQLite and nginx.
2. When the first code runs: clone the repo, create the venv, add
   `lazy-traveler.service` on 127.0.0.1:8090, and try it through the SSH
   tunnel. Each is a small change on the Pi, to be done with your OK.
3. Going public (after M7): a domain, a Cloudflare account and `cloudflared`
   on the Pi. No router change.
4. Later, optional: an SSD.
