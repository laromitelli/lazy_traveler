# User interface (Phase 6)

Design for U1–U5 in [ANALYSIS.md](ANALYSIS.md). One page: the search form on
top, the results under it. Server-rendered HTML with HTMX (D2), results
streamed as operators answer (D6), English only (D10).

**Mockup:** [docs/mockup/index.html](mockup/index.html), a static page with
sample prices from the spikes (Milan, 14 → 17 February 2027). Open it in a
browser and narrow the window to see the phone layout. Its only JavaScript
is the hour range bars (about 25 lines); its HTML and CSS are meant to become
the first templates.

## Search form (U1)

| Field | Control | Default |
|---|---|---|
| From | Text with autocomplete (U4) | Empty; the last city used, if remembered by the browser |
| Departure | Date picker | Empty (required) |
| Return | Date picker | Empty (required) |
| Leave between | Range bar with two handles, 0–24 in whole hours | 00:00–24:00 ("any time") |
| Come back between | Range bar with two handles | 00:00–24:00 ("any time") |
| At least (km) | Number, step 50 | 0 |
| Results | Number | 20 |
| Transport | Three checkboxes: Plane, Train, Bus | All checked |

- **Desktop:** city, departure and return on the first row; the two hour
  bars side by side on the second; distance, results and transport on the
  third; the Search button under them.
- **Hour range bars:** drag either handle; the chosen range is written above
  the bar ("08:00 – 14:00", or "any time" for the whole day), with ticks at
  0, 6, 12, 18 and 24. The handles can't cross: they stay at least one hour
  apart, and dragging one into the other pushes it along. Each bar is two
  native `input type="range"` fields on one track, so the keyboard works
  (Tab to a handle, ←/→ one hour, Home/End), screen readers announce
  "Leave between: from, 08:00", touch works on phones, and the form still
  sends plain numbers (`out_from=8&out_to=14`). Without JavaScript the handles
  still move, but the label doesn't update and they can cross; the server
  check (P7) catches that.
- **Phone (under 700 px):** city on its own row, the dates side by side,
  each hour bar full width, distance and results side by side, a full-width Search button. No hidden "more options"
  panel: everything fits in about one screen, and hiding options would hide
  the distance filter, which matters a lot.
- Validation messages (P7) appear under the field, in red, and the form is
  not sent. The server checks the same rules.

## Results list (U2)

One card per **destination city**, cheapest first:

- **Left:** city name, country and distance (between city centres, R6).
- **Middle:** two lines, **Out** and **Back**. Each line has:
  - day and local times (`Sun 14 · 09:30 → 11:10`), with the arrival day in
    bold when it is the next day (night buses and trains);
  - a coloured type badge (Plane, Train, Bus) and the operator name, with the
    flight or train number when known;
  - the hubs (`Milan Malpensa → Palermo`), so mixed airports are visible
    (out from MXP, back to BGY);
  - the price as a link to the operator, opening in a new tab (↗).
- **Right:** the total, and under it "checked N min ago" plus any fee
  included ("incl. €1.39 FlixBus fee").
- **Price wording:** Wizz Air prices are "from €19.99" with a tooltip
  ("Cheapest Wizz Air fare that day"); easyJet prices converted from another
  currency are "≈ €28.83" (P8).
- **Trenitalia** has no deep link yet: the link goes to the Trenitalia site,
  and its tooltip names the train ("search train FR 9550 on trenitalia.com").
- **Phone:** the total moves next to the city name; each leg's operator and
  hubs go on a second line under the times.
- **Footer:** prices are per adult in EUR, before baggage and seat fees; the
  ISTAT, GeoNames and OurAirports credits required by their licences.

## Loading, empty and error states (U3)

- **While searching:** a line "Searching 162 destinations…", a thin progress
  bar (planned requests done / total), and one chip per operator:
  `✓ Ryanair` when done, `… Trenitalia 11 of 25` while running. Cards appear
  and move into place as cheaper pairs arrive. The chips are an
  `aria-live` region, so screen readers hear progress without every card
  being read out.
- **Finished with problems:** the chips stay, in amber, with the reason:
  "Wizz Air is unavailable right now", "Trenitalia: 18 of 25 destinations
  (time limit)" (P6).
- **Empty:** "No round trips found. Try a smaller minimum distance, wider
  hours, or other dates." If the minimum distance removed most destinations,
  say how many it removed.
- **All operators failed:** "We couldn't reach the operators right now.
  Please try again in a few minutes."
- **Input errors:** under the field (see U1).

## City autocomplete (U4)

- `GET /cities?q=mil` returns an HTML fragment (the `listbox` options),
  loaded 150 ms after the last key, from the first character. M2 does this
  with 40 lines of plain JS (`static/cities.js`, arrow keys, Enter, Escape);
  HTMX arrives with the search in M4.
- Searches **only starting cities** (`is_origin`, 105 in v1), so the list can
  be held in memory and matched in microseconds.
- Matches on the normalised name (accents and punctuation removed, so
  `forli` finds Forlì) against `name_en`, `name_local` and `aliases`
  (Mailand → Milan, Bozen → Bolzano, Reggio Emilia → Reggio nell'Emilia).
- **Order:** exact match, then names starting with the text, then aliases
  starting with it, then names containing it; within each, by the number of
  operators serving the city (a good stand-in for size).
- Shows `Milan` with `Milano, Italy` in grey; at most 8 suggestions.
- Keyboard: ↑/↓ to move, Enter to pick, Esc to close. The form sends the
  city **id** (`milan`), held in a hidden field; free text that matches
  exactly one city is accepted too (P7).

## Search in the URL (U5)

**Yes.** The form is a plain `GET`, so every search has its own address:

```
/search?from=milan&out=2027-02-14&back=2027-02-17
       &out_from=8&out_to=14&min_km=300
       &types=plane,train,bus&max=20
```

- The results page can be bookmarked, shared, and reloaded. Reloading runs
  the search again, mostly from the price cache (P5).
- Parameters left at their default are left out of the URL.
- The page itself returns at once with the form filled in and an empty list;
  results come over a stream (`/search/stream?...`, same parameters) as
  server-sent events. Each event replaces the list and the status chips with
  freshly rendered HTML (at most 100 cards, debounced to about 3 updates a
  second), which is simpler and more robust than patching single cards.
- Without JavaScript, the page waits for the whole search and renders the
  final list (slower, but it works).

## As built in M5

- Templates: `base.html`, `index.html`, `search.html`, `_form.html` (also
  shows the submitted values and errors under each field), `_results.html`
  (chips, progress bar, cards and empty states; rendered whole for the page
  and for every streamed update) and `status.html`. Formatting lives in
  `web/render.py`.
- `/search` returns at once with the form filled in, then
  `static/stream.js` opens `/search/stream` (same parameters). Events:
  `results` (at most 3 a second) and `done`; each carries the whole results
  block. If the stream drops before `done`, the page loads the
  no-JavaScript version instead of reconnecting, because a reconnect would
  start the search again.
- Without JavaScript, a `<noscript>` refresh loads `/search?wait=1&...`,
  which waits for the whole search.
- An input error returns HTTP 400 with the messages under the fields.
- Hubs go on their own line under the operator on every width, because
  mixed airports (out from Bergamo, back to Malpensa) must stay visible.
- Operators with no route from the starting city get no chip, unless they
  had a problem.
- `/status` shows each operator's state (ok, blocked, paused, disabled),
  requests since start, last success and error, route count and last route
  refresh, plus the size of the price cache.
- First live run in the browser: Milan, 20 → 23 Jan 2027, at least 300 km.
  It checked 183 destinations in about 30 s, and the repeat was instant from
  the cache.

## Optional destination (added after M6)

- Under From, an **Everywhere** checkbox, ticked by default. Unticking it
  shows a **To** field, with the same autocomplete. The list holds every city that a route
  reaches (about 860), not only the starting cities. Cities added by a route
  refresh appear after an app restart.
- With a destination, "At least (km)" is turned off. The results list the
  cheapest **outbound + return combinations** to that city, up to the
  Results number, instead of one card per city. Only operators with a
  direct route there are asked, so the search sends a handful of requests.
- While Everywhere is ticked, the To field is disabled, so it isn't sent. Without JavaScript
  the field is always shown, and leaving it empty means anywhere.
- URL: `&to=<city id>`. Errors: "Choose a destination from the list.", "The
  destination is the starting city." Empty states: "No direct routes to X",
  and "No round trips to X on these dates".
- First run: Milan → Barcelona, 20 → 23 Jan 2027, gave 5 options in a few
  seconds. The cheapest was €34.98: easyJet out from Malpensa, Ryanair back
  to Bergamo.

## One way (added after M6)

- Under Return, a **One way** checkbox. Ticking it disables the return date
  and the "Come back between" hours. Each card then has only the outbound
  leg, and its total is that price plus any FlixBus fee.
- No return requests are sent. Most operators ask the return as a
  follow-up, so a one-way search sends about half the requests. Wizz Air is
  the exception: one request returns both directions.
- URL: `&oneway=1`, without `back`. CLI: `search --one-way`.
- Flag labels (Everywhere, One way) are lighter when off and dark when on.

## Form defaults (added after M6)

- "At least (km)" defaults to **100 km**. The URL leaves it out at 100 and
  carries `min_km=0` when someone asks for 0.
- Picking a departure sets the return to the same day, unless the return is
  already later (`static/form.js`). The return picker can't go before the
  departure.

## Show more (added after M6)

- A search keeps every trip it finds, up to 100 (`max_results_cap`). The
  page shows the first **40**, and a **Show 40 more** button reveals the
  next ones at once, with no new search.
- The "Results" field is gone. A `max` in the URL still sets the page size.
  Without JavaScript the button is a link to the same search with one more
  page (`max` + 40), answered mostly from the cache.
- Streamed updates replace the whole list. `static/more.js` remembers how
  many cards were revealed and applies that again.

## Not in v1

Logos (operator names in text avoid trademark questions), sorting other than
by price, filters on the results page, several options per city, saved
searches, and an Italian translation.
