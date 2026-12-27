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

## Open to the internet: port 6970 (added 2026-12-27)

`https://93.55.240.107:6970/<secret path>` opens the app from anywhere:

```
internet :6970 → router forward → Pi :6970 (nginx, nginx/lazy-traveler) → 127.0.0.1:8090 (the app)
```

- **nginx** ([nginx/lazy-traveler](nginx/lazy-traveler)) in `/etc/nginx/sites-available/`, linked from
  `sites-enabled/`. HTTPS with the app's own self-signed certificate, so browsers show a warning until a
  device trusts it (see below). GET and HEAD only. Per visitor: 6 search requests a minute (a search is the page
  plus its stream, burst 6), 10 other requests a second, 6 connections; above that, 429.
- **Secret path as a key**: opening the secret path sets a cookie (`lt_key`, a year, Secure, HttpOnly) and
  redirects to `/`. Without the cookie nginx closes the connection with no answer (444), so scanners see
  nothing. The path and the cookie value are only on the Pi, in `/etc/nginx/lazy-traveler-secret/`
  (`map.conf`, `door.conf`, root-only), never in this public repo. To change them, edit both files (same
  value in each) and reload nginx; existing visitors then need the new link. To turn the gate off, remove
  the two `if ($lt_ok = 0)` lines from the site file. The site from before is in
  `~/lazy-traveler.nginx.before-secret` on the Pi.
- **Certificate**: `/etc/ssl/lazy-traveler/cert.pem` and `key.pem` (root-only), made on the Pi on
  2026-12-27, valid until 2036-12-24, CN "Lazy Traveler", for IP 93.55.240.107 and 192.168.1.89. The public
  half is [nginx/lazy-traveler.crt](nginx/lazy-traveler.crt), SHA-256 fingerprint
  `10:CC:FA:A0:71:85:0F:EE:EC:34:12:C7:0D:E4:24:DE:AE:70:91:E3:B1:BF:41:AF:00:48:AF:37:61:BE:57:67`.
  Recreate it (for example if the public IP changes):

  ```
  sudo openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 3650 \
    -keyout /etc/ssl/lazy-traveler/key.pem -out /etc/ssl/lazy-traveler/cert.pem -subj "/CN=Lazy Traveler" \
    -addext "subjectAltName=IP:<public IP>,IP:192.168.1.89" -addext "basicConstraints=critical,CA:FALSE" \
    -addext "keyUsage=critical,digitalSignature" -addext "extendedKeyUsage=serverAuth"
  sudo nginx -t && sudo systemctl reload nginx
  ```
- **firewalld**: `6970/tcp` open in the public zone.
- **router**: forward external 6970 → 192.168.1.89:6970 (the 6666 SSH forward is separate: never touch it).
- `~/pre-6970-snapshot.txt` on the Pi holds the firewall and sites state from before.
- **The app's service is sandboxed** (`systemd/lazy-traveler.service`): in `/home` it sees only its own
  folder (read-only, `data/` writable), `/opt` and copycat's folders are hidden, and it has no capabilities
  or privileged system calls. `systemd-analyze security lazy-traveler` scores it 1.4 (was 8.4). The unit
  from before is in `~/lazy-traveler.service.before-sandbox` on the Pi.
- **At most 5 searches run at once**; a 6th visitor gets "Busy, try again in a minute" instead of waiting.

Update the site: copy the file to `/etc/nginx/sites-available/lazy-traveler`, then
`sudo nginx -t && sudo systemctl reload nginx`.

Undo, all three:

```
sudo rm /etc/nginx/sites-enabled/lazy-traveler && sudo nginx -t && sudo systemctl reload nginx
sudo firewall-cmd --permanent --remove-port=6970/tcp && sudo firewall-cmd --reload
```

and delete the 6970 rule on the router.
