from pathlib import Path

from fastapi.testclient import TestClient

from lazy_traveler.app import create_app
from lazy_traveler.config import Settings


def client(**overrides: object) -> TestClient:
    return TestClient(create_app(Settings(_env_file=None, db_path=Path("/nonexistent.sqlite"), **overrides)))  # type: ignore[arg-type]


def test_healthz() -> None:
    r = client().get("/healthz")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert body["version"] == "0.1.0"
    assert body["operators"] == ["ryanair", "easyjet", "wizzair", "flixbus", "trenitalia"]


def test_home_page_renders_form_with_settings() -> None:
    r = client(max_results_cap=50, default_max_results=10).get("/")
    assert r.status_code == 200
    html = r.text
    assert "<form" in html and 'name="out_from"' in html and 'name="back_to"' in html
    assert 'name="max"' not in html  # no "Results" field: "Show more" pages through the list
    assert '<link rel="stylesheet" href="/static/app.css">' in html


def test_static_files_are_served() -> None:
    c = client()
    assert "range" in c.get("/static/app.css").text
    assert "data-range" in c.get("/static/range.js").text
