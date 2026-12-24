# Spike S5 — Italo

**Verdict: ⏸️ postpone.** No acceptable way to get Italo prices was found.
The only known price API needs a login with a username and password built into
Italo's website code, and the booking website is behind bot protection. Italo
should be left out of v1 until an official or partner access is found.

Tested on 2026-12-25 from a Mac on a home connection. No spike script: nothing
got far enough to run a search. Saved response: [fixtures/](fixtures/).

## What was found

| Source | What it gives | Usable? |
|---|---|---|
| Booking API `https://big.ntvspa.it/BIG/v7/Rest/BookingManager.svc/GetAvailableTrains` (found in the open-source [italo-api](https://github.com/newfla/italo-api) crate) | Trains and prices for a pair and date | ❌ Needs a session from `SessionManager.svc/Login`, which logs in with a **username and password embedded in Italo's web client** (the crate ships them in its source). Logging in with someone else's credentials is not something this project should do, even "anonymous" ones, and it would very likely break Italo's terms of use. **Not tested.** |
| Booking website `https://biglietti.italotreno.com/en/booking/ricerca` | The real search, in English and EUR | ❌ A Next.js app that loads a script wrapping all its network calls first (`/public/<hash>`), the usual sign of a **bot-protection product**. In the built-in browser, typing into the station fields did not register. Driving it with a headless browser would mean working around that protection. |
| Real-time board `https://italoinviaggio.italotreno.com/api/RicercaStazioneService?&CodiceStazione=MC_` | Live arrivals and departures for a station (train number, destination, time, delay, platform) | ✅ Open, no login. **No prices**, and only the next few hours. |
| Station list `https://italoinviaggio.italotreno.com/it/stazione` | HTML page with Italo stations and their codes | ✅ Open, no login. No prices. |

Note: the `italotreno.it` hosts now redirect to `italotreno.com`.

## Checklist (from ANALYSIS.md)

| # | Question | Answer |
|---|---|---|
| 1 | Routes | ⚠️ No route endpoint. The Italo network is small and changes rarely, so it could be written by hand from Italo's destination pages (not counted in this spike). |
| 2 | Prices | ❌ No acceptable source. |
| 3 | Booking link | ⚠️ Only the search page, `https://biglietti.italotreno.com/en/booking/ricerca`. No route or date in the URL found. |
| 4 | Protection | ❌ Price API needs embedded credentials; booking site has bot protection. |
| 5 | Cost per search | — |
| 6 | Stability | — |

## Options for later

1. **Partner access (L3):** Italo runs a travel agency portal
   ([italoagenzie.it](https://www.italoagenzie.it/en)). Ask whether a partner
   or affiliate API exists for a price comparison site. This is the only clean
   way.
2. **Show Italo without prices:** list Italo direct trains from our own route
   data with a link to the search page ("check price on Italo"). Low value,
   since the app is about prices.
3. **Leave it out** of v1 and keep the provider list open for it.

## Consequences for the design

- **Scope:** v1 has five operators. Trenitalia covers the same main Italian
  high-speed lines, so the loss is mainly price competition on those routes.
- **D5, headless browser:** Italo does not justify adding Playwright on the Pi.
- **L3:** add "ask Italo about partner access" to the legal tasks.
