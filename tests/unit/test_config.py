import pytest

from lazy_traveler.config import Settings


def test_defaults_match_search_design() -> None:
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert (s.host, s.port) == ("127.0.0.1", 8090)
    assert s.search_max_requests == 500 and s.search_deadline_s == 60
    assert s.cache_fresh_s == 900 and s.cache_stale_s == 3600 and s.cache_empty_s == 21600
    assert s.destination_cap("flixbus") == 40
    assert s.destination_cap("ryanair") is None


def test_environment_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LT_PORT", "9999")
    monkeypatch.setenv("LT_OPERATORS", '["ryanair","flixbus"]')
    monkeypatch.setenv("LT_CAP_FLIXBUS", "10")
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.port == 9999
    assert s.operators == ["ryanair", "flixbus"]
    assert s.destination_cap("flixbus") == 10


def test_invalid_values_are_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LT_SEARCH_MAX_REQUESTS", "0")
    with pytest.raises(ValueError):
        Settings(_env_file=None)  # type: ignore[call-arg]
