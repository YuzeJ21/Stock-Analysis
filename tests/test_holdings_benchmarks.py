"""Private ETF comparisons use completed USD sessions and never contact a live provider."""

from datetime import date, datetime, timezone
import json
from urllib.error import HTTPError

import pytest
from streamlit.testing.v1 import AppTest

from src import holdings_benchmarks as funds
from src import online_company_prices as prices


NOW = datetime(2026, 10, 30, 21, tzinfo=timezone.utc)
SOURCE = "https://stockanalysis.com/etf/qqq/history/?p=daily"
CSV = b"ticker,date,close\nQQQ,2026-10-28,100\nQQQ,2026-10-29,105.25\n"


def _chart(symbol):
    stamps = [int(NOW.replace(day=day, hour=13, minute=30).timestamp()) for day in (27, 28, 29, 30)]
    end = int(NOW.replace(hour=20).timestamp())
    code, exchange = ("PCX", "NYSEArca") if symbol == "SPY" else ("NGM", "NasdaqGM")
    return dict(meta=dict(symbol=symbol, currency="USD", instrumentType="ETF", exchangeName=code,
                         fullExchangeName=exchange, exchangeTimezoneName="America/New_York",
                         currentTradingPeriod=dict(regular=dict(start=stamps[-1], end=end)),
                         regularMarketTime=end, regularMarketPrice=13),
                timestamp=stamps, indicators=dict(quote=[dict(open=[10] * 4, high=[15] * 4,
                low=[9] * 4, close=[10, 11, 12, 13], volume=[100] * 4)]))


def _response(chart, url):
    return json.dumps(dict(chart=dict(result=[chart], error=None))).encode(), url


@pytest.fixture
def scope(tmp_path, monkeypatch):
    monkeypatch.setattr(funds, "_now", lambda: NOW)
    return dict(profile_key="local", project_root=tmp_path, today=NOW.date())


def test_price_entry_points_keep_equities_and_funds_separate():
    def fetch(url):
        return _response(_chart("SPY"), url)

    assert prices.fetch_online_company_prices("SPY", fetcher=fetch, observed_at=NOW)["status"] == "unavailable"
    assert prices.fetch_benchmark_prices("SPY", fetcher=fetch, observed_at=NOW)["instrument_type"] == "ETF"
    assert prices.fetch_benchmark_prices("OTHER", fetcher=lambda _: pytest.fail(), observed_at=NOW)["status"] == "unavailable"


def test_limited_history_preserves_split_and_session_proof_on_reopen(scope, tmp_path):
    def fetch(url):
        ticker = "SPY" if "SPY" in url else "QQQ"
        row = _chart(ticker)
        if ticker == "SPY":
            row["events"] = dict(splits={"1": dict(date=row["timestamp"][2], numerator=2, denominator=1)})
        else:
            row["meta"]["regularMarketPrice"] = 12
        return _response(row, url)

    assert funds.load_benchmarks(**scope) == {} and not list(tmp_path.iterdir())
    assert funds.refresh_benchmarks(**scope, fetcher=fetch) == {}
    result = funds.load_benchmarks(**scope)
    assert result["SPY"] == (("2026-10-29", 12), ("2026-10-30", 13))
    assert result["QQQ"][-1] == ("2026-10-29", 12)
    assert not funds.load_benchmarks(**dict(scope, today=date(2026, 11, 7)))
    assert not (tmp_path / "data").exists()
    for cache in tmp_path.rglob("*.json"):
        assert (cache.stat().st_mode & 0o777) == 0o600
        assert b"indicators" not in cache.read_bytes()


def _split_fetch(index=None, *, before_close=False):
    def fetch(url):
        ticker = "SPY" if "SPY" in url else "QQQ"
        chart = _chart(ticker)
        if ticker == "QQQ":
            if index is not None:
                chart["events"] = dict(splits={"1": dict(date=chart["timestamp"][index], numerator=2, denominator=1)})
            if before_close:
                chart["meta"]["regularMarketPrice"] = 12
        return _response(chart, url)
    return fetch


def test_replay_clips_whole_sources_before_selection_and_preserves_later_split_restrictions(scope, tmp_path):
    funds.import_benchmark_csv("QQQ", CSV, source_url=SOURCE, **scope)
    assert not funds.refresh_benchmarks(**scope, fetcher=_split_fetch())
    before = {p: p.read_bytes() for p in tmp_path.rglob("*.json")}
    replay = dict(scope, today=date(2026, 11, 15), replay_end=date(2026, 10, 29))
    prices, notes = funds.benchmark_review(**replay)
    assert prices["SPY"] == prices["QQQ"] == (("2026-10-27", 10), ("2026-10-28", 11), ("2026-10-29", 12))
    assert any("QQQ · Yahoo · 2026-10-27 to 2026-10-29" in s for s in notes)
    assert not funds.load_benchmarks(**dict(scope, today=replay["today"]))
    assert before == {p: p.read_bytes() for p in tmp_path.rglob("*.json")}
    assert "QQQ" in funds.refresh_benchmarks(**scope, fetcher=_split_fetch(3))
    limited, notes = funds.benchmark_review(**replay)
    assert set(limited) == {"SPY"}
    assert any("QQQ" in s and "split on 2026-10-30" in s for s in notes)


@pytest.mark.parametrize("next_event", [None, 0])
def test_benchmark_never_reopens_prices_before_a_known_split(scope, next_event):
    assert not funds.refresh_benchmarks(**scope, fetcher=_split_fetch(2))
    assert not funds.refresh_benchmarks(**scope, fetcher=_split_fetch(next_event))
    prices, sources = funds.benchmark_review(**scope)
    assert prices["QQQ"] == (("2026-10-29", 12), ("2026-10-30", 13))
    assert len(prices["SPY"]) == 4
    assert any("QQQ" in line and "split on 2026-10-29" in line for line in sources)


@pytest.mark.parametrize("before_close", [False, True])
def test_new_split_with_too_few_prices_holds_both_sources_and_survives_omission(scope, before_close):
    funds.import_benchmark_csv("QQQ", CSV, source_url=SOURCE, **scope)
    assert not funds.refresh_benchmarks(**scope, fetcher=_split_fetch(before_close=before_close))
    failures = funds.refresh_benchmarks(**scope, fetcher=_split_fetch(3, before_close=before_close))
    assert "two post-split closes" in failures["QQQ"]
    result, notes = funds.benchmark_review(**scope)
    assert set(result) == {"SPY"} and any("split on 2026-10-30" in line for line in notes)
    assert "QQQ" in funds.refresh_benchmarks(**scope, fetcher=_split_fetch())
    assert "QQQ" not in funds.load_benchmarks(**scope)


def test_new_split_overrides_prior_same_day_close_and_recovers_only_with_matching_dates(scope, monkeypatch):
    assert not funds.refresh_benchmarks(**scope, fetcher=_split_fetch())
    failures = funds.refresh_benchmarks(**scope, fetcher=_split_fetch(3, before_close=True))
    assert "QQQ" in failures and "QQQ" not in funds.load_benchmarks(**scope)
    later = NOW.replace(month=11, day=2)
    scope["today"] = later.date()

    def recovered(url):
        symbol = "SPY" if "SPY" in url else "QQQ"
        chart = _chart(symbol)
        chart["timestamp"] = chart["timestamp"][1:] + [int(later.replace(hour=14, minute=30).timestamp())]
        end = int(later.replace(hour=21).timestamp())
        chart["meta"].update(currentTradingPeriod=dict(regular=dict(start=chart["timestamp"][-1], end=end)),
                             regularMarketTime=end)
        return _response(chart, url)

    monkeypatch.setattr(funds, "_now", lambda: later.replace(hour=22))
    assert not funds.refresh_benchmarks(**scope, fetcher=recovered)
    assert funds.load_benchmarks(**scope)["QQQ"] == (("2026-10-30", 12), ("2026-11-02", 13))


def test_external_history_respects_expired_provider_split_without_splicing_or_rewriting(scope, tmp_path, monkeypatch):
    assert not funds.refresh_benchmarks(**scope, fetcher=_split_fetch(2))
    later = NOW.replace(month=11, day=12)
    monkeypatch.setattr(funds, "_now", lambda: later)
    scope["today"] = later.date()
    raw = CSV + b"QQQ,2026-11-11,120\nQQQ,2026-11-12,121\n"
    funds.import_benchmark_csv("QQQ", raw, source_url=SOURCE, **scope)
    before = {p: p.read_bytes() for p in tmp_path.rglob("*.json")}
    result, provenance = funds.benchmark_review(**scope)
    assert result == {"QQQ": (("2026-10-29", 105.25), ("2026-11-11", 120), ("2026-11-12", 121))}
    assert any("external import" in line and "2026-10-29 to 2026-11-12" in line for line in provenance)
    assert before == {p: p.read_bytes() for p in tmp_path.rglob("*.json")}


def test_corrupt_split_proof_does_not_enable_an_external_fallback(scope, tmp_path):
    funds.import_benchmark_csv("QQQ", CSV, source_url=SOURCE, **scope)
    assert not funds.refresh_benchmarks(**scope, fetcher=_split_fetch(2))
    target, = tmp_path.rglob("*.QQQ.yahoo.json")
    target.write_bytes(b"bad")
    result, notes = funds.benchmark_review(**scope)
    assert set(result) == {"SPY"} and any("QQQ · Could not verify" in line for line in notes)


@pytest.mark.parametrize("change", ["symbol", "currency", "instrumentType", "exchangeName", "fullExchangeName",
                                     "exchangeTimezoneName", "outage", "redirect"])
def test_provider_failure_isolated_and_prior_success_keeps_original_date(scope, change):
    assert not funds.refresh_benchmarks(**scope, fetcher=lambda url: _response(
        _chart("SPY" if "SPY" in url else "QQQ"), url))
    previous = funds.load_benchmarks(**scope)

    def fetch(url):
        if "SPY" in url:
            if change == "outage":
                raise OSError("private diagnostic")
            if change == "redirect":
                return _response(_chart("SPY"), "https://example.invalid")
            row = _chart("SPY")
            row["meta"][change] = "OTHER"
        else:
            row = _chart("QQQ")
            row["indicators"]["quote"][0]["close"][1] = 10.5
        return _response(row, url)

    failures = funds.refresh_benchmarks(**scope, fetcher=fetch)
    assert list(failures) == ["SPY"] and "private" not in failures["SPY"]
    current = funds.load_benchmarks(**scope)
    assert current["SPY"] == previous["SPY"]
    assert current["QQQ"] != previous["QQQ"]


@pytest.mark.parametrize("profile,mode", [("default", None), ("local", "commercial"), ("local", "hosted")])
def test_profiles_and_permission_boundaries_block_reads_and_requests(scope, monkeypatch, profile, mode):
    funds.import_benchmark_csv("QQQ", CSV, source_url=SOURCE, **scope)
    scope["profile_key"] = profile
    if mode == "commercial":
        monkeypatch.setenv("COMMERCIAL_RESEARCH_MODE", "true")
    if mode == "hosted":
        monkeypatch.setenv("STOCK_RESEARCH_ACCESS_MODE", "workspace")
    assert not funds.load_benchmarks(**scope)
    with pytest.raises(ValueError):
        funds.refresh_benchmarks(**scope, fetcher=lambda _: pytest.fail())
    with pytest.raises(ValueError):
        funds.import_benchmark_csv("QQQ", CSV, source_url=SOURCE, **scope)


@pytest.mark.parametrize("requested", [(), ("SPY", "OTHER"), ("QQQ", "QQQ"), "SPY", None])
def test_invalid_retry_scope_is_rejected_before_any_fund_request(scope, requested):
    with pytest.raises(ValueError):
        funds.refresh_benchmarks(**scope, tickers=requested, fetcher=lambda _: pytest.fail("Unexpected request"))


def test_provider_rate_limit_defers_next_request_but_retains_import(scope):
    funds.import_benchmark_csv("QQQ", CSV, source_url=SOURCE, **scope)
    calls = []

    def denied(url):
        calls.append(url)
        raise HTTPError(url, 429, "private detail", None, None)

    failures = funds.refresh_benchmarks(**scope, fetcher=denied)
    assert calls == [prices.price_source_url("SPY")]
    assert "rate limiting" in failures["SPY"] and "Deferred" in failures["QQQ"]
    assert "QQQ" in funds.load_benchmarks(**scope)


def test_external_series_cannot_claim_a_same_day_price_before_the_close(scope, monkeypatch):
    monkeypatch.setattr(funds, "_now", lambda: NOW.replace(hour=18))
    with pytest.raises(ValueError):
        funds.import_benchmark_csv("QQQ", CSV.replace(b"10-29", b"10-30"), source_url=SOURCE, **scope)


def test_older_delivery_cannot_overwrite_a_current_same_source_series(scope):
    funds.import_benchmark_csv("QQQ", CSV, source_url=SOURCE, **scope)
    older = CSV.replace(b"10-28", b"10-27").replace(b"10-29", b"10-28")
    with pytest.raises(ValueError):
        funds.import_benchmark_csv("QQQ", older, source_url=SOURCE, **scope)
    assert funds.load_benchmarks(**scope)["QQQ"][-1] == ("2026-10-29", 105.25)


def test_external_close_history_keeps_distinct_provenance_and_cannot_override_newer_provider(scope, tmp_path):
    funds.import_benchmark_csv("QQQ", CSV, source_url=SOURCE, **scope)
    assert funds.load_benchmarks(**scope) == {"QQQ": (("2026-10-28", 100), ("2026-10-29", 105.25))}
    cache, = tmp_path.rglob("*.json")
    data = cache.read_text()
    assert SOURCE in data and "2026-10-30" in data and "yahoo" not in data.lower()
    funds.refresh_benchmarks(**scope, fetcher=lambda url: _response(_chart("QQQ"), url))
    assert funds.load_benchmarks(**scope)["QQQ"][-1] == ("2026-10-30", 13)
    assert cache.read_text() == data


@pytest.mark.parametrize("bad", [b"ticker,date,close\n", CSV.replace(b"QQQ", b"SPY", 1),
    CSV.replace(b"10-28", b"10-29"), CSV.replace(b"10-29", b"11-02"), CSV.replace(b"10-28", b"10-25"),
    CSV.replace(b"105.25", b"nan"), CSV.replace(b"100", b"0"), CSV.replace(b"date", b"ticker")])
def test_manual_prices_cannot_silently_change_symbol_or_invent_usable_closes(scope, bad):
    with pytest.raises(ValueError):
        funds.import_benchmark_csv("QQQ", bad, source_url=SOURCE, **scope)
    assert not funds.load_benchmarks(**scope)


def test_untrusted_source_or_corrupt_file_is_withheld(scope, tmp_path):
    with pytest.raises(ValueError):
        funds.import_benchmark_csv("QQQ", CSV, source_url=SOURCE.replace("qqq", "spy"), **scope)
    funds.import_benchmark_csv("QQQ", CSV, source_url=SOURCE, **scope)
    cache, = tmp_path.rglob("*.json")
    cache.write_bytes(cache.read_bytes().replace(b"105.25", b"105.75"))
    assert not funds.load_benchmarks(**scope)
    cache.unlink()
    other = tmp_path / "unchanged"
    other.write_bytes(b"link")
    cache.symlink_to(other)
    with pytest.raises((ValueError, OSError)):
        funds.import_benchmark_csv("QQQ", CSV, source_url=SOURCE, **scope)
    assert other.read_bytes() == b"link" and cache.is_symlink()


def _view():
    import streamlit as st
    from src.holdings_benchmarks import render_benchmarks

    st.session_state["result"] = render_benchmarks(st, **st.session_state["scope"])


def test_only_an_explicit_refresh_calls_provider(scope, monkeypatch):
    calls = []

    def fetch(url):
        calls.append(url)
        return _response(_chart("SPY" if "SPY" in url else "QQQ"), url)

    monkeypatch.setattr(prices, "_raw_fetch", fetch)
    app = AppTest.from_function(_view)
    app.session_state["scope"] = scope
    app.run()
    assert not app.exception and not calls
    app.button(key="holdings-refresh-benchmarks").click().run()
    assert not app.exception and len(calls) == 2
    app.run()
    assert set(app.session_state["result"]) == {"SPY", "QQQ"} and len(calls) == 2


def test_external_import_requires_explicit_save_and_remains_labelled(scope, monkeypatch):
    monkeypatch.setattr(prices, "_raw_fetch", lambda _: pytest.fail("Unexpected benchmark request"))
    app = AppTest.from_function(_view)
    app.session_state["scope"] = scope
    app.run()
    app.checkbox(key="benchmark-import").check().run()
    app.selectbox(key="benchmark-import-ticker").select("QQQ").run()
    app.file_uploader[0].set_value(("data.csv", CSV, "text/csv")).run()
    assert not app.session_state["result"]
    app.button(key="save-benchmark-import").click().run()
    assert not app.exception and app.session_state["result"]["QQQ"][-1][1] == 105.25
    app.checkbox(key="benchmark-import").uncheck().run()
    assert any("External history import" in row.value and "unverified" in row.value for row in app.caption)


def test_retry_cannot_discard_an_unreadable_split_restriction(scope, tmp_path):
    funds.import_benchmark_csv("QQQ", CSV, source_url=SOURCE, **scope)
    assert not funds.refresh_benchmarks(**scope, fetcher=_split_fetch(2))
    cache, = tmp_path.rglob("*.QQQ.yahoo.json")
    verified = cache.read_bytes()
    cache.write_bytes(b"incomplete record")
    failures = funds.refresh_benchmarks(**scope, fetcher=_split_fetch())
    assert set(failures) == {"QQQ"} and "restore" in failures["QQQ"].lower()
    assert cache.read_bytes() == b"incomplete record"
    available, sources = funds.benchmark_review(**scope)
    assert set(available) == {"SPY"}
    assert any("QQQ" in line and "restore" in line.lower() for line in sources)
    cache.write_bytes(verified)
    assert not funds.refresh_benchmarks(**scope, fetcher=_split_fetch())
    assert funds.load_benchmarks(**scope)["QQQ"] == (("2026-10-29", 12), ("2026-10-30", 13))


def test_unreadable_history_during_the_request_is_rechecked_before_save(scope, tmp_path):
    assert not funds.refresh_benchmarks(**scope, fetcher=_split_fetch(2))
    cache, = tmp_path.rglob("*.QQQ.yahoo.json")

    def interrupted(url):
        cache.write_bytes(b"unreadable after request")
        return _split_fetch()(url)

    failures = funds.refresh_benchmarks(**scope, tickers=("QQQ",), fetcher=interrupted)
    assert "restore" in failures["QQQ"].lower()
    assert cache.read_bytes() == b"unreadable after request"
    assert set(funds.load_benchmarks(**scope)) == {"SPY"}
