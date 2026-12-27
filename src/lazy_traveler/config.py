"""Settings from environment variables with the prefix LT_ (docs/PROJECT.md, Q5).

Defaults are the start values from docs/SEARCH.md; tune them on the Pi with a .env file.
"""

from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

OPERATORS = ("ryanair", "easyjet", "wizzair", "flixbus", "trenitalia")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="LT_", env_file=".env", extra="ignore")

    host: str = "127.0.0.1"
    port: int = 8090
    log_level: str = "INFO"
    data_dir: Path = Path("data")
    db_path: Path = Path("data/build/lazy_traveler.sqlite")

    operators: list[str] = Field(default_factory=lambda: list(OPERATORS))
    max_results_cap: Annotated[int, Field(ge=1)] = 100
    default_max_results: Annotated[int, Field(ge=1)] = 40

    search_max_requests: Annotated[int, Field(ge=1)] = 500
    search_deadline_s: Annotated[float, Field(gt=0)] = 60
    max_concurrent_searches: Annotated[int, Field(ge=1)] = 5  # more get "busy"
    rate_per_operator: Annotated[float, Field(gt=0)] = 5

    cap_wizzair: int = 80
    cap_easyjet: int = 60
    cap_flixbus: int = 80
    cap_trenitalia: int = 25

    cache_fresh_s: int = 900
    cache_stale_s: int = 3600
    cache_empty_s: int = 21600

    same_day_gap_min: int = 90
    route_max_age_days: int = 60

    def destination_cap(self, operator: str) -> int | None:
        """Destinations per search for an operator; None means no cap (Ryanair)."""
        value = getattr(self, f"cap_{operator}", None)
        return value if isinstance(value, int) else None


@lru_cache
def get_settings() -> Settings:
    return Settings()
