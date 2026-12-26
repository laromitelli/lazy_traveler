import pytest

from lazy_traveler.config import Settings


def test_defaults_match_search_design() -> None:
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert (s.host, s.port) == ("127.0.0.1", 8090)
    assert s.search_max_requests == 500 and s.search_deadline_s == 60
    assert s.cache_fresh_s == 900 and s.cache_stale_s == 3600 and s.cache_empty_s == 21600
    assert s.destination_cap("flixbus") == 80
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


def test_adapter_caps_match_the_settings() -> None:
    """The engine cuts destinations at the settings cap, and adapters cut again at their own: they must agree,
    or the smaller one silently wins (FlixBus stayed at 40 after the settings went to 80)."""
    from lazy_traveler.providers import all_providers

    s = Settings(_env_file=None)  # type: ignore[call-arg]
    for name, p in all_providers().items():
        assert p.limits.cap == s.destination_cap(name), name
