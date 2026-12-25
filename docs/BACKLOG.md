# Implementation backlog (Q6)

The work from phases 0–7, as tasks that can become GitHub issues. Grouped in
milestones that each end with something that runs. Every task names the
design it implements.

## M1 — Project skeleton ✅ (2026-12-25)

1. ✅ Create the package layout, `pyproject.toml`, `uv.lock`, Python 3.13 (Q1, Q2).
2. ✅ ruff and mypy configuration; GitHub Actions workflow (Q2, Q4).
3. ✅ `config.py` with the `LT_` settings (Q5).
4. ✅ FastAPI app with a health endpoint and the static mockup as the home page.
5. ✅ Copy the spike fixtures to `tests/providers/fixtures/`; a fake transport that replays them (Q3).

## M2 — Reference data and routes in the app ✅ (2026-12-25)

6. ✅ Move the R5 build from `data/scripts/` into `lazy_traveler.refdata`, with `lazy-traveler build-reference` (Q1, R5).
7. ✅ `route` and `route_refresh` tables; `db.py` with WAL mode (N1, INFRA).
8. ✅ Route refresh for Ryanair, Wizz Air (with metro-area expansion), easyJet and FlixBus, with FlixBus destinations matched to cities (N2).
9. ✅ Trenitalia route probing in nightly batches of about 200 pairs, and the refresh rules: 60/180 days, `partial` under 70 % (N2, N3).
10. ✅ Autocomplete over starting cities (U4).

## M3 — Provider adapters ✅ (2026-12-25)

11. ✅ `providers/base.py` and `providers/http.py`: interface, errors, rate limit, timeouts, retry, circuit breaker (P1, P4, P6).
12. ✅ Ryanair adapter: outbound "anywhere" per airport, returns per country (S1, P1).
13. ✅ easyJet adapter: per route, return only if an outbound exists, `converted` flag for non-euro departures (S3, P8).
14. ✅ Wizz Air adapter: timetable out + back per destination, `price_kind = from`, use `originalPrice` (S2, P8).
15. ✅ FlixBus adapter: per pair, direct rides only, FlixTrain as `train`, €1.39 fee (S6).
16. ✅ Trenitalia adapter: paging, `SALEABLE` only, no FrecciaLink or bus legs (S4).
17. ✅ `lazy-traveler live-check` (Q3).

## M4 — Search engine ✅ (2026-12-25)

18. ✅ Models `TripQuery`, `Destination`, `Leg`, `Trip` (P2).
19. ✅ Validation (P7).
20. ✅ Engine steps 1–10: destinations, distance filter, plan, fetch, filter, pair, sort (P3).
21. ✅ Budget: caps per operator, ranking, 500 requests / 60 s, status per operator (P4).
22. ✅ In-memory price cache with stale-while-refresh and in-flight sharing (P5).

## M5 — Web interface ✅ (2026-12-25)

23. ✅ Templates from the mockup: form with range bars, results, states (U1–U3).
24. ✅ `/search` page and `/search/stream` with server-sent events; works without JavaScript (U5, D6).
25. ✅ Booking links per operator; Trenitalia fallback text (S1–S6).
26. ✅ `/status` page: per-operator health and last route refresh (I5).

## M6 — On the Pi (each step with the user's OK)

27. ✅ Clone, `uv sync`, `.env`; build reference data and first route refresh on the Pi.
28. ✅ `lazy-traveler.service` on 127.0.0.1:8090; systemd timers for route refresh, Trenitalia batches, weekly live check and backups (INFRA).
29. ✅ Try it on the Pi through the SSH tunnel (`ssh -N -L 8090:127.0.0.1:8090 raspberrypi`); no router, firewalld or nginx change (I6).
30. ◐ (nightly backup done; weekly copy to the Mac skipped for now) Nightly SQLite backup and weekly copy to the Mac (I4).
31. ◐ (route refresh, live check and one search done from the Pi) Run the full spikes from the Pi and compare with the Mac (I3).

## M7 — Going public (open to anyone; no router port)

32. Terms of use of each operator (L1) and what is acceptable for a public site (L2).
33. Affiliate or partner programmes, including asking Italo (L3).
34. Privacy notice, no tracking cookies, "prices are indicative" disclaimer, data credits (L4).
35. Domain and Cloudflare account (created by the user), `cloudflared` on the Pi, per-visitor limits, search queue (I6).

## Open checks carried over

36. Wizz Air and easyJet booking links in a normal browser; easyJet on a euro market (S2, S3).
37. Which Wizz Air price a non-member sees: `price` or `originalPrice` (S2, P8).
38. A Trenitalia deep link (S4).
39. Re-run the spikes around 2026-12-31 and compare with the fixtures (S7).
40. Tune the *start values* (caps, deadline, cache times) after the first weeks (P4, P5).
