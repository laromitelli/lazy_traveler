"""FastAPI app: the home page (the UI mockup, search not connected yet), city autocomplete, health check."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.metadata import version
from pathlib import Path

from fastapi import FastAPI, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from lazy_traveler.cities import Origins
from lazy_traveler.config import Settings, get_settings
from lazy_traveler.db import connect

WEB = Path(__file__).parent / "web"
log = logging.getLogger(__name__)


def load_origins(settings: Settings) -> Origins:
    if not settings.db_path.exists():
        log.warning("no database at %s: run `lazy-traveler build-reference`", settings.db_path)
        return Origins([])
    con = connect(settings.db_path)
    try:
        return Origins.load(con)
    finally:
        con.close()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    templates = Jinja2Templates(directory=WEB / "templates")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.origins = load_origins(settings)
        yield

    app = FastAPI(title="Lazy Traveler", docs_url=None, redoc_url=None, lifespan=lifespan)
    app.state.origins = Origins([])  # loaded at startup
    app.mount("/static", StaticFiles(directory=WEB / "static"), name="static")

    @app.get("/", response_class=HTMLResponse)
    async def home(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(request, "index.html", {"settings": settings})

    @app.get("/cities", response_class=HTMLResponse)
    async def cities(request: Request, q: str = Query("", max_length=60)) -> HTMLResponse:
        origins: Origins = request.app.state.origins
        return templates.TemplateResponse(request, "_cities.html", {"suggestions": origins.suggest(q)})

    @app.get("/healthz")
    async def healthz(request: Request) -> dict[str, object]:
        return {
            "status": "ok",
            "version": version("lazy-traveler"),
            "operators": settings.operators,
            "starting_cities": len(request.app.state.origins.all),
        }

    return app
