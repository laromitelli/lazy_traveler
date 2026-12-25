# Deploying to the Pi (M6)

No Docker (D7). The app runs as `luca` from a git clone, in a venv created by
the Pi's own Python 3.13. It installs the exact locked versions from
`requirements.lock`, with hashes, so the Pi needs no `uv`. Regenerate the
lock file after any dependency change:

```bash
uv export --no-dev --no-emit-project --locked --format requirements-txt -q -o deploy/requirements.lock
```

## First install

```bash
# on the Mac: the downloaded open data (~95 MB, not in git)
rsync -a data/raw/ raspberrypi:lazy_traveler/data/raw/

# on the Pi
git clone https://github.com/laromitelli/lazy_traveler.git ~/lazy_traveler   # before the rsync
cd ~/lazy_traveler
python3 -m venv .venv
.venv/bin/pip install --require-hashes -r deploy/requirements.lock
.venv/bin/pip install --no-deps .
.venv/bin/lazy-traveler build-reference
.venv/bin/lazy-traveler refresh-routes            # ~130 requests
.venv/bin/lazy-traveler live-check
sudo cp deploy/systemd/lazy-traveler* /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now lazy-traveler.service
sudo systemctl enable --now lazy-traveler-{backup,trenitalia,routes,live-check}.timer
```

## Update

```bash
cd ~/lazy_traveler && git pull --ff-only
.venv/bin/pip install --require-hashes -r deploy/requirements.lock && .venv/bin/pip install --no-deps .
sudo systemctl restart lazy-traveler
```

## Jobs

| Timer | When | What |
|---|---|---|
| `lazy-traveler-backup` | nightly 02:30 | `backup`: `data/backups/`, newest 7 |
| `lazy-traveler-trenitalia` | nightly 03:00 | Trenitalia pairs, big cities first: 2,800 while some pair was never probed (first pass in two nights), then 200 (every pair re-checked about monthly) |
| `lazy-traveler-routes` | 1st of the month 04:00 | airline and FlixBus routes |
| `lazy-traveler-live-check` | Mondays 05:00 | a few requests per operator; result in the journal |

Logs: `journalctl -u lazy-traveler` (and `-u lazy-traveler-trenitalia`, …).

## Try it

```bash
ssh -N -L 8090:127.0.0.1:8090 raspberrypi   # then open http://localhost:8090
```
