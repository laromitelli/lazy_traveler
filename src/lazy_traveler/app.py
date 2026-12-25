"""FastAPI app. For now: the home page (the UI mockup) and a health check."""

from importlib.metadata import version
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from lazy_traveler.config import Settings, get_settings

WEB = Path(__file__).parent / "web"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(title="Lazy Traveler", docs_url=None, redoc_url=None)
    templates = Jinja2Templates(directory=WEB / "templates")
    app.mount("/static", StaticFiles(directory=WEB / "static"), name="static")

    @app.get("/", response_class=HTMLResponse)
    async def home(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(request, "index.html", {"settings": settings})

    @app.get("/healthz")
    async def healthz() -> dict[str, object]:
        return {"status": "ok", "version": version("lazy-traveler"), "operators": settings.operators}

    return app
