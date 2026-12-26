"""FastAPI app: search page and its result stream, city autocomplete, status page, health check."""

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from importlib.metadata import version
from pathlib import Path

from fastapi import FastAPI, Query, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from lazy_traveler.cities import Origins
from lazy_traveler.config import Settings, get_settings
from lazy_traveler.db import connect
from lazy_traveler.search.engine import Searcher, Snapshot, display
from lazy_traveler.search.models import SearchInput
from lazy_traveler.search.validation import Invalid, today_in_italy, validate
from lazy_traveler.web.render import HELPERS, form_values, query_string

WEB = Path(__file__).parent / "web"
log = logging.getLogger(__name__)
UPDATES_PER_S = 3  # stream at most this many result updates a second (UI.md, U5)


def load_origins(settings: Settings, destinations: bool = False) -> Origins:
    """The starting cities, or (destinations=True) every city a route reaches."""
    if not settings.db_path.exists():
        log.warning("no database at %s: run `lazy-traveler build-reference`", settings.db_path)
        return Origins([])
    con = connect(settings.db_path)
    try:
        return Origins.load_destinations(con) if destinations else Origins.load(con)
    finally:
        con.close()


def sse(event: str, html: str) -> str:
    data = "\n".join(f"data: {line}" for line in html.splitlines() or [""])
    return f"event: {event}\n{data}\n\n"


def create_app(settings: Settings | None = None, searcher: Searcher | None = None) -> FastAPI:
    settings = settings or get_settings()
    templates = Jinja2Templates(directory=WEB / "templates")
    templates.env.globals.update(HELPERS)
    templates.env.globals["settings"] = settings

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.origins = load_origins(settings)
        app.state.destinations = load_origins(settings, destinations=True)
        app.state.searcher = searcher or Searcher(settings)
        yield
        await app.state.searcher.aclose()

    app = FastAPI(title="Lazy Traveler", docs_url=None, redoc_url=None, lifespan=lifespan)
    app.state.origins = Origins([])  # loaded at startup
    app.state.destinations = Origins([])
    app.mount("/static", StaticFiles(directory=WEB / "static"), name="static")

    def page(request: Request, name: str, status: int = 200, **ctx: object) -> HTMLResponse:
        return templates.TemplateResponse(request, name, {"today": today_in_italy().isoformat(), **ctx},
                                          status_code=status)  # fmt: skip

    def parse(request: Request) -> SearchInput:
        params = {k: request.query_params.getlist(k) for k in request.query_params}
        return validate(params, request.app.state.origins, max_cap=settings.max_results_cap,
                        destinations=request.app.state.destinations)  # fmt: skip

    def form(request: Request) -> dict[str, object]:
        return form_values({k: request.query_params.getlist(k) for k in request.query_params},
                           settings.default_max_results)  # fmt: skip

    def paging(s: SearchInput) -> dict[str, str | int]:
        """Page size, and the no-JavaScript "Show more" link: the same search with one more page."""
        more = replace(
            s, max_results=min(settings.max_results_cap, s.max_results + settings.default_max_results)
        )
        return {"page": s.max_results, "more_url": f"/search?{query_string(more, s.origin)}"}

    async def final(request: Request, s: SearchInput) -> Snapshot:
        srch: Searcher = request.app.state.searcher
        async for snap in srch.search(s):
            if snap.final:
                return snap
        raise RuntimeError("search ended without a final snapshot")

    @app.get("/", response_class=HTMLResponse)
    async def home(request: Request) -> HTMLResponse:
        return page(request, "index.html", form=form_values({}, settings.default_max_results))

    @app.get("/search", response_class=HTMLResponse)
    async def search(request: Request) -> HTMLResponse:
        try:
            s = parse(request)
        except Invalid as e:
            return page(
                request, "search.html", 400, form=form(request), errors=e.errors, title="Search", snap=None
            )
        origin = request.app.state.origins.by_id[s.origin]
        values = {**form(request), "from": origin.name_en}
        title = f"From {origin.name_en}"
        if s.dest:
            values["to"] = request.app.state.destinations.by_id[s.dest].name_en
            title += f" to {values['to']}"
        qs = query_string(s, s.origin)
        if request.query_params.get("wait"):  # no JavaScript: the whole search, then the page
            return page(request, "search.html", form=values, title=title, snap=await final(request, s),
                        dest=values.get("to") if s.dest else None, paging=paging(s))  # fmt: skip
        return page(request, "search.html", form=values, title=title, snap=None,
                    stream_url=f"/search/stream?{qs}", wait_url=f"/search?wait=1&{qs}")  # fmt: skip

    @app.get("/search/stream")
    async def stream(request: Request) -> StreamingResponse:
        try:
            s = parse(request)
        except Invalid as e:
            msg = "; ".join(e.errors.values())
            return StreamingResponse(iter([sse("done", f'<div class="empty"><b>Invalid search.</b>{msg}</div>')]),
                                     media_type="text/event-stream")  # fmt: skip
        results = templates.get_template("_results.html")
        dest = request.app.state.destinations.by_id[s.dest].name_en if s.dest else None
        pg = paging(s)

        async def events() -> AsyncIterator[str]:
            yield sse("results", results.render(snap=Snapshot([], []), dest=dest, **pg))
            last = 0.0
            pending: Snapshot | None = None
            async for snap in request.app.state.searcher.search(s):
                if snap.final:
                    yield sse("done", results.render(snap=snap, dest=dest, **pg))
                    return
                pending = snap
                if time.monotonic() - last >= 1 / UPDATES_PER_S:
                    last = time.monotonic()
                    yield sse("results", results.render(snap=pending, dest=dest, **pg))
                    pending = None
                await asyncio.sleep(0)

        return StreamingResponse(events(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})  # fmt: skip

    @app.get("/cities", response_class=HTMLResponse)
    async def cities(request: Request, q: str = Query("", max_length=60),
                     field: str = Query("from", pattern="^(from|to)$")) -> HTMLResponse:  # fmt: skip
        places: Origins = request.app.state.destinations if field == "to" else request.app.state.origins
        return templates.TemplateResponse(
            request, "_cities.html", {"suggestions": places.suggest(q), "field": field}
        )

    @app.get("/status", response_class=HTMLResponse)
    async def status(request: Request) -> HTMLResponse:
        srch: Searcher = request.app.state.searcher
        refresh: dict[str, dict[str, object]] = {}
        routes: dict[str, str] = {}
        if settings.db_path.exists():
            con = connect(settings.db_path)
            try:
                for r in con.execute("SELECT * FROM route_refresh ORDER BY started"):
                    refresh[r["operator"]] = dict(r)
                for r in con.execute(
                    "SELECT operator, count(*) n, max(last_seen) seen FROM route GROUP BY 1"
                ):
                    routes[r["operator"]] = f"{r['n']} routes, last seen {r['seen']}"
            finally:
                con.close()
        now_mono, now = time.monotonic(), time.time()

        def ago(t: float | None) -> str:
            return time.strftime("%Y-%m-%d %H:%M", time.localtime(now - (now_mono - t))) if t else ""

        ops = []
        for name, c in srch.clients.items():
            h = c.health
            state = h.state(c.clock())
            until = h.blocked_until if state == "blocked" else h.paused_until if state == "paused" else 0
            ops.append({"name": display(name), "state": state, "until": ago(until), "requests": h.requests,
                        "last_success": ago(h.last_success), "last_error": h.disabled or h.last_error,
                        "refresh": refresh.get(name), "routes": routes.get(name, "no routes")})  # fmt: skip
        return page(request, "status.html", operators=ops, cache_entries=len(srch.cache),
                    starting_cities=len(request.app.state.origins.all), version=version("lazy-traveler"))  # fmt: skip

    @app.get("/healthz")
    async def healthz(request: Request) -> dict[str, object]:
        return {
            "status": "ok",
            "version": version("lazy-traveler"),
            "operators": settings.operators,
            "starting_cities": len(request.app.state.origins.all),
        }

    return app
