"""Exercise the one-shot local command against synthetic provider responses."""

import pytest

from src import refresh_tracked as command
from test_personal_filing_check import PROFILE, price_source_url
from test_personal_refresh_store import _open, _status, monitor_sources as monitor_sources


def test_cli_status_never_requests_sources_or_exposes_watchlist(tmp_path, sources, capsys):
    assert command.main([], project_root=tmp_path) == 0
    assert "1 tracked" in capsys.readouterr().out
    assert not sources["calls"] and not list(tmp_path.rglob("*.gz"))
    assert command.main(["--retry-incomplete"], project_root=tmp_path) == 0
    assert not sources["calls"]
    assert command.main(["--refresh"], project_root=tmp_path) == 0
    output = capsys.readouterr().out
    assert "FICT" not in output and "example.com" not in output
    assert "1 verified" in output
    assert _status(_open(tmp_path))["close_date"] == "2026-11-10"
    assert command.main(["--retry-incomplete"], project_root=tmp_path) == 0
    assert command.main([], project_root=tmp_path) == 0
    report = capsys.readouterr().out
    assert "Daily checks · 1/10 days" in report
    assert "FICT" not in report and "example.com" not in report
    assert sources["calls"] == [PROFILE, price_source_url("FICT")]


def test_incomplete_checks_survive_for_explicit_retry(tmp_path, sources, capsys):
    sources["outage"] = "Yahoo"
    assert command.main(["--refresh"], project_root=tmp_path) == 1
    assert "1 unavailable" in capsys.readouterr().out
    assert _status(_open(tmp_path))["price_status"] == "unavailable"
    sources.update(day=11, outage=None)
    assert command.main(["--retry-incomplete"], project_root=tmp_path) == 0
    assert _status(_open(tmp_path))["close_date"] == "2026-11-11"
    assert sources["calls"] == [PROFILE, price_source_url("FICT")] * 2


@pytest.mark.parametrize("key,value", [
    ("SEC_USER_AGENT", ""), ("SEC_USER_AGENT", "invalid\ncontact"),
    ("COMMERCIAL_RESEARCH_MODE", "true"), ("STOCK_RESEARCH_ACCESS_MODE", "workspace"),
])
def test_cli_invalid_authorization_never_fetches_or_writes(tmp_path, sources, monkeypatch, key, value):
    monkeypatch.setenv(key, value)
    assert command.main(["--refresh"], project_root=tmp_path) == 2
    assert not sources["calls"] and not list(tmp_path.rglob("*.gz"))


def test_cli_empty_does_not_create_a_profile(tmp_path, monkeypatch):
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    assert command.main(["--refresh"], project_root=tmp_path) == 0
    assert not list(tmp_path.iterdir())
