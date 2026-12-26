"""Exercise the private combined refresh with synthetic Monitor checks and fund prices."""

from datetime import timedelta
import socket
from urllib.error import HTTPError

import pytest
from streamlit.testing.v1 import AppTest

from src import holdings_benchmarks as funds
from src import holdings_price_refresh as prices
from src import refresh_tracked as command
from src.online_company_prices import price_source_url
from src.personal_refresh_store import RefreshConflict, load_refresh
from src.personal_research_list import load_research_list, remove_research_issuer
from test_holdings_benchmarks import _chart, _response
from test_personal_filing_check import AGENT, FICT, OTHER, PROFILE
from test_personal_refresh_store import _track, monitor_sources as monitor_sources


@pytest.fixture(autouse=True)
def _offline_refresh(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Unexpected live price request")

    monkeypatch.setattr(socket, "create_connection", unexpected)


def _panel():
    from datetime import date
    from pathlib import Path

    import streamlit as st
    from src.holdings_price_refresh import render_price_refresh
    from src.personal_research_list import load_research_list

    root = Path(st.session_state["root"])
    tracked = load_research_list("local", project_root=root)
    render_price_refresh(st, tracked, profile_key=st.session_state.get("profile", "local"),
                         project_root=root, today=st.session_state.get("today", date(2026, 11, 13)))


@pytest.fixture
def fund_sources(sources, monkeypatch):
    monkeypatch.setattr(funds, "_now", lambda: sources["now"])
    original = funds.fetch_benchmark_prices

    def fetch(url):
        sources["calls"].append(url)
        ticker = "SPY" if url == price_source_url("SPY") else "QQQ"
        if ticker == sources.get("failed_fund"):
            raise HTTPError(url, sources.get("fund_error", 503), "private diagnostic", None, None)
        chart = _chart(ticker)
        shift = int(timedelta(days=14).total_seconds())
        chart["timestamp"] = [stamp + shift for stamp in chart["timestamp"]]
        session = chart["meta"]["currentTradingPeriod"]["regular"]
        for key in ("start", "end"):
            session[key] += shift
        chart["meta"]["regularMarketTime"] += shift
        return _response(chart, url)

    def check(ticker, *, observed_at, fetcher):
        return original(ticker, observed_at=observed_at, fetcher=fetch)

    monkeypatch.setattr(funds, "fetch_benchmark_prices", check)
    monkeypatch.setattr(command, "_today", lambda: sources["now"].date())


@pytest.fixture
def panel(tmp_path, sources, fund_sources):
    app = AppTest.from_function(_panel, default_timeout=15)
    app.session_state["root"] = str(tmp_path)
    app.run()
    assert not app.exception and not sources["calls"]
    return app


def _captions(app):
    return " ".join(item.value for item in app.caption)


def test_cli_combined_refresh_checks_funds_only_after_company_save(tmp_path, sources, fund_sources, monkeypatch, capsys):
    def changed(*args, **kwargs):
        raise RefreshConflict("private conflict")

    with monkeypatch.context() as patch:
        patch.setattr(command, "save_refresh", changed)
        assert command.main(["--refresh-with-benchmarks"], project_root=tmp_path) == 2
    assert sources["calls"] == [PROFILE, price_source_url("FICT")]
    assert not list(tmp_path.rglob("*.yahoo.json")) and "private conflict" not in capsys.readouterr().err
    sources["calls"].clear()
    assert command.main(["--refresh-with-benchmarks"], project_root=tmp_path) == 0
    assert sources["calls"] == [PROFILE, *(price_source_url(s) for s in ("FICT", "SPY", "QQQ"))]
    assert set(funds.load_benchmarks(profile_key="local", project_root=tmp_path, today=sources["now"].date())) == {
        "SPY", "QQQ"}


def test_cli_combined_refresh_and_independent_benchmark_retry(tmp_path, sources, fund_sources, capsys, monkeypatch):
    sources.update(failed_fund="QQQ")
    assert command.main(["--refresh-with-benchmarks"], project_root=tmp_path) == 1
    assert sources["calls"] == [PROFILE, *(price_source_url(s) for s in ("FICT", "SPY", "QQQ"))]
    report = capsys.readouterr().out
    assert "SEC filings at last check · 1 verified" in report
    assert "SPY · Yahoo history saved" in report and "--benchmarks-only QQQ" in report
    assert not any(token in report for token in ("FICT", FICT.sec_cik, AGENT, "11.00", "private diagnostic"))
    tracked = load_research_list("local", project_root=tmp_path)
    previous = load_refresh("local", tracked, project_root=tmp_path)
    spy, = tmp_path.rglob("*.SPY.yahoo.json")
    before = spy.stat()
    monkeypatch.delenv("SEC_USER_AGENT")
    sources.update(calls=[], failed_fund=None)
    assert command.main(["--benchmarks-only", "QQQ"], project_root=tmp_path) == 0
    assert sources["calls"] == [price_source_url("QQQ")]
    assert "QQQ · Yahoo history saved" in capsys.readouterr().out
    assert load_refresh("local", tracked, project_root=tmp_path) == previous and spy.stat() == before
    sources["calls"].clear()
    assert command.main([], project_root=tmp_path) == 0 and not sources["calls"]


def test_cli_deferred_funds_are_retried_without_company_checks(tmp_path, sources, fund_sources, capsys):
    sources.update(outage="Yahoo")
    assert command.main(["--refresh-with-benchmarks"], project_root=tmp_path) == 1
    assert sources["calls"] == [PROFILE, price_source_url("FICT")]
    report = capsys.readouterr().out
    assert "Deferred after the Yahoo interruption" in report and "--benchmarks-only both" in report
    sources.update(calls=[], failed_fund="SPY", fund_error=429)
    assert command.main(["--benchmarks-only", "both"], project_root=tmp_path) == 1
    assert sources["calls"] == [price_source_url("SPY")]
    assert "QQQ · Deferred" in capsys.readouterr().out
    sources.update(calls=[], failed_fund=None)
    assert command.main(["--benchmarks-only", "both"], project_root=tmp_path) == 0
    assert sources["calls"] == [price_source_url(s) for s in ("SPY", "QQQ")]


def test_cli_fund_success_cannot_mask_incomplete_company(tmp_path, sources, fund_sources, capsys):
    sources.update(outage="SEC")
    assert command.main(["--refresh-with-benchmarks"], project_root=tmp_path) == 1
    assert sources["calls"] == [PROFILE, price_source_url("SPY"), price_source_url("QQQ")]
    report = capsys.readouterr().out
    assert "Retry eligible now · 1 of 1" in report and "--benchmarks-only" not in report


def test_cli_combined_checks_respect_profile_identification_and_explicit_scope(
        tmp_path, sources, fund_sources, monkeypatch):
    monkeypatch.delenv("SEC_USER_AGENT")
    assert command.main(["--refresh-with-benchmarks"], project_root=tmp_path) == 2
    monkeypatch.setenv("SEC_USER_AGENT", "研究 synthetic@example.invalid")
    assert command.main(["--refresh-with-benchmarks"], project_root=tmp_path) == 2
    assert not sources["calls"] and not list(tmp_path.rglob("*.monitor.json.gz"))
    monkeypatch.setenv("COMMERCIAL_RESEARCH_MODE", "true")
    assert command.main(["--benchmarks-only", "SPY"], project_root=tmp_path) == 2
    for flags in (["--benchmarks-only", "FICT"], ["--refresh", "--benchmarks-only", "both"],
                  ["--retry-incomplete", "--refresh-with-benchmarks"]):
        with pytest.raises(SystemExit) as stop:
            command.main(flags, project_root=tmp_path)
        assert stop.value.code == 2
    assert not sources["calls"] and not list(tmp_path.rglob("*.yahoo.json"))


def test_one_click_checks_the_list_and_funds_and_reopens_once(tmp_path, panel, sources):
    panel.button[0].click().run()
    assert not panel.exception
    assert sources["calls"] == [PROFILE, *(price_source_url(s) for s in ("FICT", "SPY", "QQQ"))]
    assert "FICT · SEC checked · Yahoo checked" in _captions(panel)
    assert all(f"{s} · Yahoo history saved" in _captions(panel) for s in ("SPY", "QQQ"))
    assert AGENT not in _captions(panel)
    prices_by_fund = funds.load_benchmarks(profile_key="local", project_root=tmp_path, today=sources["now"].date())
    assert set(prices_by_fund) == {"SPY", "QQQ"}
    panel.run()
    assert not panel.exception and "Yahoo history saved" not in _captions(panel)
    assert len(sources["calls"]) == 4


def test_company_price_pause_applies_to_both_funds(panel, sources):
    sources["outage"] = "Yahoo"
    panel.button[0].click().run()
    assert not panel.exception and sources["calls"] == [PROFILE, price_source_url(FICT.ticker)]
    assert "Deferred after the Yahoo interruption" in _captions(panel)
    assert "SEC checked · Yahoo unavailable" in _captions(panel)
    sources.update(calls=[], outage=None, failed_fund="QQQ")
    next(b for b in panel.button if b.label == "Retry SPY and QQQ only").click().run()
    assert not panel.exception and sources["calls"] == [price_source_url(s) for s in ("SPY", "QQQ")]
    assert [b.label for b in panel.button if b.label.startswith("Retry")] == ["Retry QQQ only"]


def test_sec_interruption_does_not_prevent_fund_updates(panel, sources):
    sources["outage"] = "SEC"
    panel.button[0].click().run()
    assert not panel.exception and sources["calls"] == [PROFILE, price_source_url("SPY"), price_source_url("QQQ")]
    assert "SEC unavailable · Yahoo not attempted" in _captions(panel)
    assert "SPY · Yahoo history saved" in _captions(panel)


def test_combined_refresh_preserves_saved_filing_during_sec_interruption(tmp_path, panel, sources):
    panel.button[0].click().run()
    assert not panel.exception
    tracked = load_research_list("local", project_root=tmp_path)
    _, (verified,) = load_refresh("local", tracked, project_root=tmp_path)
    annual = verified["_filing_inventory"]["latest"]["annual"]
    sources.update(day=11, outage="SEC", calls=[])
    panel.button[0].click().run()
    assert not panel.exception and "SEC unavailable · Yahoo not attempted" in _captions(panel)
    _, (failed,) = load_refresh("local", tracked, project_root=tmp_path)
    assert failed["previous_filings"] == dict(anchors={"annual": annual}, observed_at=verified["observed_at"])
    assert failed["status"] == "unavailable" and "previous_price" not in failed
    assert sources["calls"] == [PROFILE, price_source_url("SPY"), price_source_url("QQQ")]


def test_benchmark_failure_does_not_discard_company_results(tmp_path, sources, panel, monkeypatch):
    def unavailable(**kwargs):
        raise OSError("private error")

    monkeypatch.setattr(prices, "refresh_benchmarks", unavailable)
    panel.button[0].click().run()
    assert not panel.exception and "Company results were saved" in _captions(panel)
    assert "private error" not in _captions(panel)
    tracked = load_research_list("local", project_root=tmp_path)
    _, rows = load_refresh("local", tracked, project_root=tmp_path)
    assert rows[0]["price"]["date"] == "2026-11-10"


@pytest.mark.parametrize("failed,other", [("SPY", "QQQ"), ("QQQ", "SPY")])
def test_retry_one_fund_preserves_delayed_company_and_sibling_history(
        tmp_path, sources, panel, monkeypatch, failed, other):
    from src.personal_filing_check import daily_check_summary

    panel.button[0].click().run()
    sources.update(day=11, completed_today=False, failed_fund=failed)
    panel.button[0].click().run()
    assert not panel.exception and "SEC checked · Yahoo unavailable" in _captions(panel)
    assert "private diagnostic" not in _captions(panel)
    assert f"{other} · Yahoo history saved" in _captions(panel)
    tracked = load_research_list("local", project_root=tmp_path)
    revision, before = load_refresh("local", tracked, project_root=tmp_path)
    assert "1 verified of 2 attempted" in daily_check_summary(before)[2]
    sibling, = tmp_path.rglob(f"*.{other}.yahoo.json")
    sibling_stat = sibling.stat()
    monkeypatch.delenv("SEC_USER_AGENT")
    sources["calls"].clear()

    def retry():
        panel.run()
        assert not panel.exception and not sources["calls"] and "Yahoo history saved" not in _captions(panel)
        next(b for b in panel.button if b.label == f"Retry {failed} only").click().run()
        assert not panel.exception and sources["calls"] == [price_source_url(failed)]
        assert load_refresh("local", tracked, project_root=tmp_path) == (revision, before)
        assert sibling.stat() == sibling_stat
        sources["calls"].clear()

    retry()  # The fund is still unavailable.
    sources.update(failed_fund=None)
    retry()
    assert f"{failed} · Yahoo history saved" in _captions(panel)
    assert not any(b.label.startswith("Retry") for b in panel.button)
    panel.run()
    assert not sources["calls"] and "Yahoo history saved" not in _captions(panel)


@pytest.mark.parametrize("change", ["yahoo", "external", "next_day", "profile", "list_replaced"])
def test_discard_old_retry_when_benchmark_or_scope_changes(tmp_path, sources, panel, change):
    sources.update(failed_fund="QQQ")
    panel.button[0].click().run()
    retry = next(b for b in panel.button if b.label == "Retry QQQ only")
    scope = dict(profile_key="local", project_root=tmp_path, today=sources["now"].date())
    if change == "yahoo":
        sources.update(failed_fund=None)
        assert not funds.refresh_benchmarks(**scope, tickers=("QQQ",))
    elif change == "external":
        funds.import_benchmark_csv("QQQ", b"ticker,date,close\nQQQ,2026-11-11,50\nQQQ,2026-11-12,51\n",
                                   source_url="https://stockanalysis.com/etf/qqq/history/", **scope)
    elif change == "next_day":
        panel.session_state["today"] = scope["today"] + timedelta(days=1)
    elif change == "list_replaced":
        _track(tmp_path, OTHER)
        remove_research_issuer("local", OTHER.sec_cik, project_root=tmp_path)
    else:
        panel.session_state["profile"] = "default"
    sources["calls"].clear()
    retry.click().run()
    assert not panel.exception and not sources["calls"]
    assert not any(b.label.startswith("Retry") for b in panel.button)


def test_recovered_fund_retires_only_its_retry_and_stale_pair_click_is_ignored(tmp_path, sources, panel):
    sources.update(outage="Yahoo")
    panel.button[0].click().run()
    retry = next(b for b in panel.button if b.label == "Retry SPY and QQQ only")
    sources.update(outage=None)
    assert not funds.refresh_benchmarks(profile_key="local", project_root=tmp_path,
                                        today=sources["now"].date(), tickers=("SPY",))
    sources["calls"].clear()
    retry.click().run()
    assert not panel.exception and not sources["calls"]
    assert [b.label for b in panel.button if b.label.startswith("Retry")] == ["Retry QQQ only"]
    next(b for b in panel.button if b.label == "Retry QQQ only").click().run()
    assert not panel.exception and sources["calls"] == [price_source_url("QQQ")]
    assert not any(b.label.startswith("Retry") for b in panel.button)


def test_fund_retry_after_rate_limit_is_explicit_and_does_not_follow_a_list_change(tmp_path, sources, panel):
    sources.update(failed_fund="SPY", fund_error=429)
    panel.button[0].click().run()
    assert "QQQ · Deferred" in _captions(panel) and price_source_url("QQQ") not in sources["calls"]
    sources["calls"].clear()
    _track(tmp_path, OTHER)
    next(b for b in panel.button if b.label == "Retry SPY and QQQ only").click().run()
    assert not panel.exception and not sources["calls"]
    assert not any(b.label.startswith("Retry") for b in panel.button)


def test_missing_identification_or_changed_scope_sends_nothing(tmp_path, panel, sources, monkeypatch):
    monkeypatch.delenv("SEC_USER_AGENT")
    panel.button[0].click().run()
    assert not panel.exception and panel.warning and not sources["calls"]
    monkeypatch.setenv("SEC_USER_AGENT", AGENT)
    tracked = load_research_list("local", project_root=tmp_path)
    _track(tmp_path, OTHER)
    with pytest.raises(RefreshConflict):
        prices._refresh(tracked, profile_key="local", project_root=tmp_path,
                        today=sources["now"].date(), user_agent=AGENT)
    old_key = panel.button[0].key
    panel.button[0].click().run()
    assert not panel.exception and panel.button[0].key != old_key and not sources["calls"]
    panel.session_state["profile"] = "default"
    panel.run()
    assert not panel.exception and not panel.button and not sources["calls"]


def test_combined_refresh_carries_restrictions_into_first_new_attempt_only(tmp_path, panel, sources):
    sources.update(split_day=9)
    panel.button[0].click().run()
    assert not panel.exception
    tracked = _track(tmp_path, OTHER)
    revision, limits = load_refresh("local", tracked, project_root=tmp_path)
    with pytest.raises(ValueError):
        prices.save_refresh("local", tracked, limits, project_root=tmp_path, revision=revision)
    sources.update(day=11, split_day=None, calls=[])
    panel.button[0].click().run()  # Click from the earlier list cannot authorize the added symbol.
    assert not panel.exception and not sources["calls"]
    panel.button[0].click().run()
    assert not panel.exception and len(sources["calls"]) == 6
    _, rows = load_refresh("local", tracked, project_root=tmp_path)
    assert [len(row["_history"]) for row in rows] == [1, 1]
    assert rows[0]["_last_quote"]["last_split"] == "2026-11-09"
    assert rows[1]["_last_quote"]["last_split"] is None


@pytest.mark.parametrize("damaged", [b"", b"truncated"])
def test_corrupt_benchmark_requires_recovery_instead_of_another_retry(tmp_path, panel, sources, capsys, damaged):
    panel.button[0].click().run()
    cache, = tmp_path.rglob("*.QQQ.yahoo.json")
    cache.write_bytes(damaged)
    sources.update(calls=[], failed_fund="SPY")
    panel.button[0].click().run()
    assert not panel.exception and "restore a verified copy" in _captions(panel).lower()
    assert [b.label for b in panel.button if b.label.startswith("Retry")] == ["Retry SPY only"]
    assert price_source_url("QQQ") not in sources["calls"]
    sources["calls"].clear()
    assert command.main(["--benchmarks-only", "QQQ"], project_root=tmp_path) == 1
    report = capsys.readouterr().out
    assert "restore a verified copy" in report.lower() and "--benchmarks-only" not in report
    assert not sources["calls"] and cache.read_bytes() == damaged
    sources.update(outage="Yahoo")
    next(b for b in panel.button if b.label.startswith("Refresh tracked")).click().run()
    assert not panel.exception and sources["calls"] == [PROFILE, price_source_url("FICT")]
    assert [b.label for b in panel.button if b.label.startswith("Retry")] == ["Retry SPY only"]
