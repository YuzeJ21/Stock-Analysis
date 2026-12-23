"""Exercise the one-shot local command against synthetic provider responses."""

import pytest

from src import personal_filing_check as monitor
from src import refresh_tracked as command
from test_personal_filing_check import CLOSE_CHECK_TIME, PROFILE, price_source_url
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


def test_same_evening_recovery_keeps_original_score_and_reopens_with_no_requests(tmp_path, sources, capsys):
    sources.update(outage="SEC")
    assert command.main(["--refresh"], project_root=tmp_path) == 1
    sources.update(day=11, hour=1, close_day=10, outage=None)
    assert command.main(["--retry-incomplete"], project_root=tmp_path) == 0
    capsys.readouterr()
    sources["calls"].clear()
    cache, = tmp_path.rglob("*.monitor.json.gz")
    before = cache.read_bytes()
    assert command.main([], project_root=tmp_path) == 0
    report = capsys.readouterr().out
    assert "1/10 days" in report and "SEC filings · Collecting · 0 verified of 1 attempted" in report
    assert "Yahoo close · Collecting · 0 verified of 0 attempted" in report
    assert report.count("1 recovered on retry") == 2
    assert "FICT" not in report and "example.com" not in report and "11.00" not in report
    app = _open(tmp_path)
    app.session_state["monitor-history:local"] = True
    app.run()
    assert not app.exception and not sources["calls"] and cache.read_bytes() == before
    assert app.dataframe[0].value.to_dict("records") == [{
        "Date (ET)": "2026-11-10", "Company": "FICT", "Retries": 1,
        "SEC filings": "Unavailable → Verified", "Yahoo close": "Deferred → Verified",
    }]
    assert len(app.dataframe[1].value) == 2


def test_cli_sec_outages_preserve_verified_filings_on_offline_reopen_until_recovery(tmp_path, sources):
    assert command.main(["--refresh"], project_root=tmp_path) == 0
    cache, = tmp_path.rglob("*.monitor.json.gz")
    for day, action in ((11, "--refresh"), (12, "--retry-incomplete")):
        sources.update(day=day, outage="SEC", calls=[])
        assert command.main([action], project_root=tmp_path) == 1
        before = cache.read_bytes()
        reopened = _open(tmp_path)
        assert sources["calls"] == [PROFILE] and cache.read_bytes() == before
        status = _status(reopened)
        assert status["filing_status"] == "unavailable" and status["price_status"] == "not_attempted"
        assert status["filing_attempt_at"] == f"2026-11-{day}T22:00:00Z"
        assert status["filing_success_at"] == "2026-11-10T22:00:00Z"
        row = reopened.table[0].value.iloc[0]
        assert row["Annual filed"] == "2026-03-01 · Last verified"
        assert row["Quarterly filed"] == row["Yahoo close"] == "Unavailable"
        assert any("Previous SEC filing observation 2026-11-10T22:00:00Z" in node.value for node in reopened.caption)
        assert any("Last verified [10-K · 0000001234-26-000001]"
                   "(https://www.sec.gov/Archives/edgar/data/1234/000000123426000001/report.htm)" in node.value
                   for node in reopened.markdown)
    sources.update(day=13, outage=None, calls=[])
    assert command.main(["--retry-incomplete"], project_root=tmp_path) == 0
    recovered = _open(tmp_path)
    assert _status(recovered)["filing_success_at"] == "2026-11-13T22:00:00Z"
    assert recovered.table[0].value.iloc[0]["Annual filed"] == "2026-03-01"
    assert not any("Previous SEC filing observation" in node.value for node in recovered.caption)
    assert sources["calls"] == [PROFILE, price_source_url("FICT")]


def test_cli_missing_sec_resource_blocks_fallback_even_during_next_interruption(tmp_path, sources, monkeypatch):
    assert command.main(["--refresh"], project_root=tmp_path) == 0
    sources.update(day=11, outage="SEC")
    assert command.main(["--refresh"], project_root=tmp_path) == 1

    def missing(url, **kwargs):
        sources["calls"].append(url)
        return dict(status="unavailable", reason="sec_receipt_unavailable", transport_status="resource_not_found")

    sources.update(day=12, calls=[])
    with monkeypatch.context() as patch:
        patch.setattr(monitor, "fetch_sec_json_receipt", missing)
        assert command.main(["--retry-incomplete"], project_root=tmp_path) == 1
    assert _open(tmp_path).table[0].value.iloc[0]["Annual filed"] == "Unavailable"
    sources.update(day=13)
    assert command.main(["--retry-incomplete"], project_root=tmp_path) == 1
    reopened = _open(tmp_path)
    assert reopened.table[0].value.iloc[0]["Annual filed"] == "Unavailable"
    assert not any("Previous SEC filing observation" in node.value for node in reopened.caption)
    assert sources["calls"] == [PROFILE, PROFILE]


def test_cli_retries_aged_closes_and_keeps_the_previous_check_success(tmp_path, sources, capsys):
    assert command.main(["--refresh"], project_root=tmp_path) == 0
    capsys.readouterr()
    sources.update(day=18, now=CLOSE_CHECK_TIME.replace(day=18), calls=[])
    assert command.main([], project_root=tmp_path) == 0
    report = capsys.readouterr().out
    assert "Yahoo closes at last check · 1 verified" in report
    assert "Retry eligible now · 1 of 1" in report and "FICT" not in report
    assert not sources["calls"]
    assert command.main(["--retry-incomplete"], project_root=tmp_path) == 0
    assert sources["calls"] == [PROFILE, price_source_url("FICT")]
    assert _status(_open(tmp_path))["close_date"] == "2026-11-18"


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


def test_edited_list_has_no_attempts_until_an_explicit_refresh(tmp_path, sources, capsys):
    from test_personal_refresh_store import OTHER, _track

    sources["split_day"] = 9
    assert command.main(["--refresh"], project_root=tmp_path) == 0
    _track(tmp_path, OTHER)
    sources.update(calls=[], day=11, split_day=None)
    capsys.readouterr()
    assert command.main([], project_root=tmp_path) == 0
    assert command.main(["--retry-incomplete"], project_root=tmp_path) == 0
    output = capsys.readouterr().out
    assert "No checks saved" in output and "No incomplete" in output and not sources["calls"]
    assert "FICT" not in output and "2026-11-09" not in output
    assert command.main(["--refresh"], project_root=tmp_path) == 0
    assert _status(_open(tmp_path))["last_split"] == "2026-11-09"
