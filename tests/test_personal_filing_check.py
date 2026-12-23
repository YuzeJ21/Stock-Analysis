from datetime import datetime, timezone
from http.client import BadStatusLine, IncompleteRead
import json
import socket
from urllib.error import HTTPError, URLError

import pytest
from streamlit.testing.v1 import AppTest

from src.online_company_prices import price_source_url
from src.online_filing_context import build_filing_inventory
from src.personal_filing_check import check_latest_sec_filings
from src.personal_research_list import TrackedIssuer
from test_online_company_prices import _fetch as _fetch_yahoo, _payload as _yahoo_payload
from test_online_filing_context import CIK, NOW, PROFILE, _filing, _profile, _receipt
from test_online_research_context_store import context, save, snapshot_path


FICT = TrackedIssuer("FICT", CIK, "Fictional Company", "saved_research")
OTHER = TrackedIssuer("OTHER", "0000005678", "Other Company", "reviewed_identity")
SCOPE = dict(profile_key="local", ticker=FICT.ticker, sec_cik=FICT.sec_cik)
CHECK_TIME = datetime(2026, 11, 10, 12, tzinfo=timezone.utc)
CLOSE_CHECK_TIME = CHECK_TIME.replace(hour=22)
AGENT = "Research Tool contact@example.com"


def check(root, fetcher, *issuers, profile_key="local", user_agent=AGENT, observed_at=CHECK_TIME, **options):
    return check_latest_sec_filings(issuers, profile_key=profile_key, user_agent=user_agent,
                                   project_root=root, fetcher=fetcher, observed_at=observed_at, **options)


def response(rows, *, issuer=FICT, exchanges=("Nasdaq",)):
    payload = {**_profile(rows), "cik": int(issuer.sec_cik), "tickers": [issuer.ticker], "exchanges": list(exchanges)}
    return lambda url, agent: (json.dumps(payload).encode(), {}, url)


def _price_response(*, symbol="FICT", exchange="NMS", venue="NasdaqGS", completed_today=True, close_day=10):
    payload = _yahoo_payload()
    chart = payload["chart"]["result"][0]
    chart["timestamp"] = [int(datetime(2026, 11, day, 14, 30, tzinfo=timezone.utc).timestamp())
                          for day in (5, 6, 9, close_day)]
    chart["meta"].update(symbol=symbol, exchangeName=exchange, fullExchangeName=venue)
    if completed_today:
        end = int(CLOSE_CHECK_TIME.replace(day=close_day, hour=21).timestamp())
        chart["meta"].update(currentTradingPeriod={"regular": {"start": chart["timestamp"][-1], "end": end}},
                             regularMarketTime=end, regularMarketPrice=11)
    return _fetch_yahoo(payload)


def test_checks_periodic_filing_changes_against_exact_saved_inventory_without_writing(tmp_path):
    annual = _filing()
    old_quarter = _filing("2026-06-30", "2026-08-01", "0000001234-26-000002", "10-Q")
    new_quarter = _filing("2026-09-30", "2026-11-09", "0000001234-26-000003", "10-Q")
    inventory = build_filing_inventory(_receipt(_profile([annual, old_quarter])), ticker=FICT.ticker,
                                       expected_cik=FICT.sec_cik, as_of=NOW)
    saved = save(context(**SCOPE, observed_at=inventory["observed_at"], filing_inventory=inventory), tmp_path, **SCOPE)
    path = snapshot_path(tmp_path, saved)
    original = path.read_bytes()

    result, = check(tmp_path, response([annual, old_quarter, new_quarter]), FICT)
    assert result["status"] == "checked" and result["source_url"] == PROFILE
    annual_result, quarter_result = result["filings"]
    assert annual_result["status"] == "same_as_saved"
    assert quarter_result["status"] == "newer_than_saved"
    assert quarter_result["saved"]["accession"] == old_quarter["accessionNumber"]
    assert quarter_result["current"]["accession"] == new_quarter["accessionNumber"]
    assert quarter_result["current"]["source_url"].endswith("/000000123426000003/report.htm")
    assert path.read_bytes() == original and list(tmp_path.rglob("*.json")) == [path]

    alternate, = check(tmp_path, response([annual, new_quarter]), FICT, profile_key="default")
    assert [row["status"] for row in alternate["filings"]] == ["baseline_missing", "baseline_missing"]


def test_direct_check_keeps_verified_baseline_beyond_ten_later_saves(tmp_path):
    annual = _filing()
    inventory = build_filing_inventory(_receipt(_profile([annual])), ticker=FICT.ticker,
                                       expected_cik=FICT.sec_cik, as_of=NOW)
    save(context(**SCOPE, observed_at=inventory["observed_at"], filing_inventory=inventory), tmp_path, **SCOPE)
    for index in range(10):
        save(context(**SCOPE, filing_inventory=None, notes={"thesis": f"Later save {index}"}), tmp_path, **SCOPE)
    result, = check(tmp_path, response([annual]), FICT)
    assert result["filings"][0]["status"] == "same_as_saved"


@pytest.mark.parametrize("saved_time, current_time, same_accession, expected", [
    ("12:00:00Z", "12:00:00.2Z", False, "newer_than_saved"),
    ("12:00:00+00:00", "12:00:00Z", False, "different_from_saved"),
    ("12:00:00+00:00", "12:00:00Z", True, "same_as_saved"),
    ("12:00:00Z", "12:00:00.2Z", True, "metadata_changed"),
])
def test_periodic_comparison_reads_utc_instants(tmp_path, saved_time, current_time, same_accession, expected):
    original = {**_filing(), "acceptanceDateTime": "2026-03-01T" + saved_time}
    inventory = build_filing_inventory(_receipt(_profile([original])), ticker=FICT.ticker,
                                       expected_cik=FICT.sec_cik, as_of=NOW)
    save(context(**SCOPE, observed_at=inventory["observed_at"], filing_inventory=inventory), tmp_path, **SCOPE)
    observed = {**original, "acceptanceDateTime": "2026-03-01T" + current_time}
    if not same_accession:
        observed["accessionNumber"] = "0000001234-26-000002"
    checked, = check(tmp_path, response([observed]), FICT)
    assert checked["filings"][0]["status"] == expected


def test_periodic_conflict_is_distinct_from_absence_on_each_side(tmp_path):
    annual = _filing()
    conflicting = {**annual, "accessionNumber": "0000001234-26-000002", "primaryDocument": "alternate.htm"}
    checked, = check(tmp_path, response([annual, conflicting]), FICT)
    assert [row["status"] for row in checked["filings"]] == ["ambiguous", "not_found"]
    assert checked["filings"][0]["current"] is None

    inventory = build_filing_inventory(_receipt(_profile([annual, conflicting])), ticker=FICT.ticker,
                                       expected_cik=FICT.sec_cik, as_of=NOW)
    save(context(**SCOPE, observed_at=inventory["observed_at"], filing_inventory=inventory), tmp_path, **SCOPE)
    checked, = check(tmp_path, response([annual]), FICT)
    baseline = checked["filings"][0]
    assert baseline["status"] == "baseline_held" and baseline["saved"] is None
    assert baseline["current"]["accession"] == annual["accessionNumber"]


def test_missing_primary_document_has_an_explicit_hold(tmp_path):
    held, = check(tmp_path, response([{**_filing(), "primaryDocument": ""}]), FICT)
    assert held["status"] == "unavailable"
    assert "verifiable primary document" in held["message"]
    assert held["filings"] == [] and not list(tmp_path.iterdir())


def test_saved_annual_review_confirms_same_filing_without_creating_a_submissions_baseline(tmp_path, monkeypatch):
    from src import personal_filing_check
    from src.sec_research_review import capture_review, compare_reviews, save_review
    from test_multi_company_sec_review import issuer_view

    ticker, cik = "AMD", "0000002488"
    issuer = TrackedIssuer(ticker, cik, "Fixture issuer", "reviewed_identity")
    review = capture_review(issuer_view(ticker, cik), profile_key="local", saved_at="2026-11-02T22:00:00Z")
    path = save_review(review, tmp_path)
    original = path.read_bytes()
    filing = _filing(review["period_end"], review["filing_date"], review["accession"], review["form"])
    report = _filing("", "2026-11-09", "0000002488-26-000010", "8-K")

    def fetch(url, agent):
        profile = {**_profile([filing, report]), "cik": int(cik), "tickers": [ticker]}
        return json.dumps(profile).encode(), {}, url

    checked, = check(tmp_path, fetch, issuer)
    annual, quarter = checked["filings"]
    assert annual["status"] == "same_as_annual_review" and annual["saved"] is None
    assert quarter["status"] == "not_found"
    assert checked["current_reports"][0]["status"] == "baseline_missing"
    assert path.read_bytes() == original and list(tmp_path.rglob("*.json")) == [path]

    isolated, = check(tmp_path, fetch, issuer, profile_key="default")
    assert isolated["filings"][0]["status"] == "baseline_missing"
    filing["form"] = "10-K/A"
    different, = check(tmp_path, fetch, issuer)
    assert different["filings"][0]["status"] == "baseline_missing"
    filing["form"] = review["form"]

    other_registry = tmp_path / "rights.yml"
    other_registry.write_text("sources: []\n")
    monkeypatch.setattr(personal_filing_check, "compare_reviews",
                        lambda before, after: compare_reviews(before, after, registry_path=other_registry))
    held, = check(tmp_path, fetch, issuer)
    assert held["filings"][0]["status"] == "baseline_missing"


def _current_filing(number, filed, form="8-K", **kwargs):
    return _filing("", filed, f"0000001234-26-{number:06}", form, **kwargs)


def test_surfaces_current_reports_from_the_same_response_and_compares_saved_accessions(tmp_path):
    earlier = _current_filing(10, "2026-11-07")
    changed = _current_filing(11, "2026-11-05")
    unobserved = _current_filing(12, "2026-11-06")
    results = _current_filing(13, "2026-11-09", items="2.02, 9.01")
    foreign = _current_filing(14, "2026-11-10", "6-K", items="2.02")
    foreign["acceptanceDateTime"] = "2026-11-10T10:00:00Z"
    prior_rows = [_filing(), earlier, changed]
    inventory = build_filing_inventory(_receipt(_profile(prior_rows)), ticker=FICT.ticker,
                                       expected_cik=FICT.sec_cik, as_of=NOW)
    saved = save(context(**SCOPE, observed_at=inventory["observed_at"], filing_inventory=inventory), tmp_path, **SCOPE)
    path = snapshot_path(tmp_path, saved)
    original = path.read_bytes()
    checked_rows = [_filing(), earlier, {**changed, "primaryDocument": "amended-index.htm"}, unobserved, results, foreign]
    calls = []

    def fetch(url, agent):
        calls.append(url)
        return response(checked_rows)(url, agent)

    checked, = check(tmp_path, fetch, FICT)
    assert calls == [PROFILE]
    assert checked["current_reports_withheld"] == 0
    assert [row["status"] for row in checked["current_reports"]] == [
        "filed_since_saved", "filed_since_saved", "previously_saved", "absent_from_saved", "metadata_changed"]
    assert [row["results_item"] for row in checked["current_reports"]] == [False, True, False, False, False]
    assert checked["current_reports"][1]["anchor"]["source_url"].endswith("/000000123426000013/report.htm")
    assert checked["current_reports"][1]["anchor"]["period_end"] is None
    assert [row["kind"] for row in checked["filings"]] == ["annual", "quarterly"]
    assert path.read_bytes() == original and list(tmp_path.rglob("*.json")) == [path]
    other_profile, = check(tmp_path, fetch, FICT, profile_key="default")
    assert {row["status"] for row in other_profile["current_reports"]} == {"baseline_missing"}


def test_current_reports_withhold_ambiguous_accessions_and_bound_links(tmp_path):
    rows = [_current_filing(n, f"2026-11-0{n}") for n in range(1, 8)]
    conflicted = _current_filing(8, "2026-11-08")
    missing = {**_current_filing(9, "2026-11-09"), "primaryDocument": ""}
    crosses_form = {**_current_filing(10, "2026-11-09"), "accessionNumber": _filing()["accessionNumber"]}
    checked, = check(tmp_path, response([_filing(), *rows, conflicted,
        {**conflicted, "primaryDocument": "conflict.htm"}, missing, crosses_form]), FICT)
    assert checked["status"] == "checked"
    assert checked["current_reports_withheld"] == 3
    assert [row["anchor"]["filed"] for row in checked["current_reports"]] == [
        "2026-11-07", "2026-11-06", "2026-11-05", "2026-11-04", "2026-11-03"]
    assert all(row["status"] == "baseline_missing" for row in checked["current_reports"])


@pytest.mark.parametrize("completed_today, close_date", [(True, "2026-11-10"), (False, "2026-11-09")])
def test_combined_refresh_matches_only_a_completed_close_and_uses_each_source_once(tmp_path, completed_today, close_date):
    request_urls = []
    annual = _filing()

    def fetch_sec(url, agent):
        request_urls.append(url)
        return response([annual])(url, agent)

    def fetch_price(url):
        request_urls.append(url)
        return _price_response(completed_today=completed_today)(url)

    checked, = check(tmp_path, fetch_sec, FICT, include_prices=True,
                     observed_at=CLOSE_CHECK_TIME, price_fetcher=fetch_price)
    assert request_urls == [PROFILE, price_source_url(FICT.ticker)]
    assert checked["status"] == "checked" and checked["sec_cik"] == FICT.sec_cik
    assert checked["filings"][0]["current"]["accession"] == annual["accessionNumber"]
    assert checked["price"] == dict(date=close_date, close=11, observed_at="2026-11-10T22:00:00Z",
                                   source_url=price_source_url(FICT.ticker), stale=False, venue="Nasdaq")
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("symbol, exchange, venue, issue", [
    ("UNRELATED", "NMS", "NasdaqGS", "different symbol"),
    ("FICT", "NYQ", "NYSE", "could not be matched"),
])
def test_combined_refresh_holds_unmatched_yahoo_metadata_but_keeps_sec_filings(tmp_path, symbol, exchange, venue, issue):
    annual = _filing()
    checked, = check(tmp_path, response([annual]), FICT, include_prices=True, observed_at=CLOSE_CHECK_TIME,
                     price_fetcher=_price_response(symbol=symbol, exchange=exchange, venue=venue))
    assert checked["status"] == "checked" and checked["message"] is None
    assert checked["filings"][0]["current"]["accession"] == annual["accessionNumber"]
    assert "close" not in checked["price"]
    assert "date" not in checked["price"] and issue in checked["price"]["message"]
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("code, missing", [("Not Found", True), ("Unauthorized", False), ("Unknown", False)])
def test_missing_chart_is_local_to_one_symbol_but_unknown_failures_pause_prices(tmp_path, code, missing):
    price_calls = []

    def fetch_sec(url, agent):
        issuer = FICT if url == PROFILE else OTHER
        return response([_filing(accession=f"{issuer.sec_cik}-26-000001")], issuer=issuer)(url, agent)

    def fetch_price(url):
        price_calls.append(url)
        if url == price_source_url(FICT.ticker):
            return _fetch_yahoo({"chart": {"result": None, "error": {
                "code": code, "description": "private diagnostic"}}})(url)
        return _price_response(symbol=OTHER.ticker)(url)

    first, second = check(tmp_path, fetch_sec, FICT, OTHER, include_prices=True,
                          observed_at=CLOSE_CHECK_TIME, price_fetcher=fetch_price)
    assert first["status"] == second["status"] == "checked"
    assert "date" not in first["price"] and "private" not in str((first, second))
    if missing:
        assert not any(row.get("_price_provider_paused") for row in (first, second))
        assert price_calls == [price_source_url(FICT.ticker), price_source_url(OTHER.ticker)]
        assert "no resource" in first["price"]["message"]
        assert second["price"]["date"] == "2026-11-10"
    else:
        assert price_calls == [price_source_url(FICT.ticker)]
        assert "deferred" in second["price"]["message"]


def test_yahoo_outage_defers_remaining_prices_and_preserves_all_filing_checks(tmp_path):
    requested_sec, requested_prices = [], []
    other_url = f"https://data.sec.gov/submissions/CIK{OTHER.sec_cik}.json"

    def fetch_sec(url, agent):
        requested_sec.append(url)
        issuer = FICT if url == PROFILE else OTHER
        return response([_filing(accession=f"{issuer.sec_cik}-26-000001")], issuer=issuer)(url, agent)

    def fetch_price(url):
        requested_prices.append(url)
        raise HTTPError(url, 429, "private Yahoo failure message", None, None)

    first, second = check(tmp_path, fetch_sec, FICT, OTHER, include_prices=True,
                          observed_at=CLOSE_CHECK_TIME, price_fetcher=fetch_price)
    assert requested_sec == [PROFILE, other_url] and requested_prices == [price_source_url(FICT.ticker)]
    assert all(row["status"] == "checked" and row["filings"][0]["current"] for row in (first, second))
    assert "rate limiting" in first["price"]["message"] and "deferred" in second["price"]["message"]
    assert all(row["_price_provider_paused"] for row in (first, second))
    assert "private" not in str((first, second))
    assert not list(tmp_path.iterdir())


def test_price_fetch_is_held_before_transport_for_wrong_cik_and_duplicate_alias(tmp_path):
    def unexpected_price(*args):
        pytest.fail("A price request must have a verified, unambiguous SEC listing scope")

    wrong, = check(tmp_path, response([_filing()]), OTHER, include_prices=True, price_fetcher=unexpected_price)
    assert wrong["status"] == "unavailable" and set(wrong["price"]) == {"message"}

    first = TrackedIssuer("FICT.A", CIK, "First fixture issuer", "saved_research")
    second = TrackedIssuer("FICT-A", OTHER.sec_cik, "Second fixture issuer", "reviewed_identity")
    issuers_by_url = {f"https://data.sec.gov/submissions/CIK{issuer.sec_cik}.json": issuer for issuer in (first, second)}
    requested_sec = []

    def fetch_sec(url, agent):
        requested_sec.append(url)
        issuer = issuers_by_url[url]
        return response([_filing(accession=f"{issuer.sec_cik}-26-000001")], issuer=issuer)(url, agent)

    duplicate = check(tmp_path, fetch_sec, first, second, include_prices=True, price_fetcher=unexpected_price)
    assert requested_sec == list(issuers_by_url)
    assert [row["sec_cik"] for row in duplicate] == [first.sec_cik, second.sec_cik]
    assert all(row["status"] == "checked" and "share this price-provider symbol" in row["price"]["message"]
               for row in duplicate)
    assert not list(tmp_path.iterdir())


def _filing_check_app():
    import streamlit as st
    from src.personal_filing_check import render_latest_sec_filing_check

    render_latest_sec_filing_check(st, st.session_state["test_tracked"],
                                   profile_key=st.session_state.get("test_profile", "local"),
                                   project_root=st.session_state["test_root"])


def _run_with_filing_sources(tmp_path, monkeypatch, fetch_sec, fetch_price, observed_at):
    from src import personal_filing_check

    class CheckClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return observed_at().astimezone(tz)

    monkeypatch.setattr(personal_filing_check, "datetime", CheckClock)

    def check_at(tracked, **kwargs):
        return check_latest_sec_filings(tracked, **kwargs, observed_at=observed_at(),
                                        fetcher=fetch_sec, price_fetcher=fetch_price)

    monkeypatch.setattr(personal_filing_check, "check_latest_sec_filings", check_at)
    monkeypatch.setenv("SEC_USER_AGENT", AGENT)
    app = AppTest.from_function(_filing_check_app)
    app.session_state["test_root"] = str(tmp_path)
    app.session_state["test_tracked"] = (FICT,)
    return app.run()


@pytest.mark.parametrize("observed_day, expected", [
    (10, "USD 10.37 · 2026-11-09"),
    (19, "USD 10.49 · 2026-11-10 · Older"),
])
def test_display_binds_amount_to_completed_date_and_marks_old_observations(
        tmp_path, monkeypatch, observed_day, expected):
    def fetch_price(url):
        raw, url = _price_response(completed_today=False)(url)
        payload = json.loads(raw)
        chart = payload["chart"]["result"][0]
        chart["indicators"]["quote"][0]["close"][-2:] = [10.37, 10.49]
        chart["meta"]["regularMarketPrice"] = 11.99
        return _fetch_yahoo(payload)(url)

    app = _run_with_filing_sources(tmp_path, monkeypatch, response([_filing()]), fetch_price,
                                   lambda: CLOSE_CHECK_TIME.replace(day=observed_day))
    app.button(key="personal-sec-filings:local:check").click().run()
    assert not app.exception
    assert app.table[0].value.iloc[0]["Yahoo close"] == expected
    assert any(b.label == "Retry incomplete checks" for b in app.button) == (observed_day == 19)
    assert any("adjustment basis" in node.value for node in app.caption)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("empty_list", [False, True], ids=["changed-CIK", "empty-list"])
def test_combined_refresh_shows_source_dates_once_and_expires_after_scope_change(tmp_path, monkeypatch, empty_list):
    filing = _current_filing(42, "2026-11-09", items="2.02")
    calls = []

    def fetch_sec(url, agent):
        calls.append(url)
        return response([filing])(url, agent)

    def fetch_price(url):
        calls.append(url)
        return _price_response()(url)

    app = _run_with_filing_sources(tmp_path, monkeypatch, fetch_sec, fetch_price, lambda: CLOSE_CHECK_TIME)
    assert not calls and not app.exception

    key = "personal-sec-filings:local"
    app.button(key=f"{key}:check").click().run()
    expected_requests = [PROFILE, price_source_url(FICT.ticker)]
    assert not app.exception and calls == expected_requests
    assert app.table[0].value.iloc[0]["Yahoo close"] == "USD 11.00 · 2026-11-10"
    assert any(item.label == "Filing links and source details" for item in app.expander)
    markdown = "\n".join(node.value for node in app.markdown)
    assert "Results of operations (Item 2.02)" in markdown
    assert "No saved SEC submissions observation" in markdown
    assert "https://www.sec.gov/Archives/edgar/data/1234/000000123426000042/report.htm" in markdown
    assert f"[Yahoo completed close]({price_source_url(FICT.ticker)}) dated 2026-11-10" in markdown
    assert "period ended None" not in markdown
    assert any("Price observed 2026-11-10T22:00:00Z" in node.value for node in app.caption)
    app.run()
    assert calls == expected_requests

    app.session_state["test_profile"] = "default"
    app.run()
    assert not app.exception and calls == expected_requests
    assert not any("Yahoo completed close" in node.value for node in app.markdown)
    app.session_state["test_profile"] = "local"
    app.session_state["test_tracked"] = () if empty_list else (
        TrackedIssuer(FICT.ticker, OTHER.sec_cik, OTHER.title, OTHER.origin),)
    app.run()
    assert not app.exception and calls == expected_requests
    assert key not in app.session_state
    assert not app.table
    assert not any("Yahoo completed close" in node.value or "Item 2.02" in node.value for node in app.markdown)
    app.session_state["test_tracked"] = (FICT,)
    app.run()
    assert not app.exception and calls == expected_requests and not app.table
    assert not list(tmp_path.iterdir())


def _temporary_provider_failure(url, failure):
    if failure == "truncated":
        return IncompleteRead(b"private partial response")
    if failure == "reset":
        return URLError(ConnectionResetError("private reset"))
    if failure == "dns":
        return URLError(socket.gaierror(socket.EAI_NONAME, "private DNS error"))
    if failure == "timeout":
        return URLError(TimeoutError("private simulated timeout"))
    return HTTPError(url, failure, "private simulated outage", None, None)


@pytest.mark.parametrize("source", ["SEC", "Yahoo"])
@pytest.mark.parametrize("failure, expected_message", [
    ("timeout", "timed out"), (429, "rate limiting"), (503, "temporarily unavailable"),
    ("truncated", "interrupted"), ("reset", "interrupted"), ("dns", "network connection"),
])
def test_refresh_retains_only_the_interrupted_source_across_repeated_failures_and_recovers(
        tmp_path, monkeypatch, source, failure, expected_message):
    attempt_day = 10
    initial_filing = _filing(filed="2026-03-01")
    price_url = price_source_url(FICT.ticker)
    calls = []

    def fetch_sec(url, agent):
        calls.append(url)
        if source == "SEC" and attempt_day in (11, 12):
            raise _temporary_provider_failure(url, failure)
        filing = (initial_filing if attempt_day == 10 else
                  _filing(filed=f"2026-11-{attempt_day}", accession=f"0000001234-26-{attempt_day:06}", form="10-K/A"))
        return response([filing])(url, agent)

    def fetch_price(url):
        calls.append(url)
        if source == "Yahoo" and attempt_day in (11, 12):
            raise _temporary_provider_failure(url, failure)
        return _price_response(close_day=attempt_day)(url)

    app = _run_with_filing_sources(tmp_path, monkeypatch, fetch_sec, fetch_price,
                                   lambda: CLOSE_CHECK_TIME.replace(day=attempt_day))
    key = "personal-sec-filings:local:check"
    app.button(key=key).click().run()
    assert not app.exception and calls == [PROFILE, price_url]
    assert app.table[0].value.iloc[0].to_dict() == {
        "Company": f"{FICT.ticker} · {FICT.sec_cik}", "Yahoo close": "USD 11.00 · 2026-11-10",
        "Annual filed": "2026-03-01", "Quarterly filed": "None found",
    }

    for attempt_day in (11, 12):
        app.button(key=key).click().run()
        assert not app.exception
        row = app.table[0].value.iloc[0]
        captions = [node.value for node in app.caption]
        assert any(expected_message in value for value in captions)
        assert not any("private simulated" in value for value in captions)
        if source == "Yahoo":
            assert row["Yahoo close"] == "USD 11.00 · 2026-11-10 · Last verified"
            assert row["Annual filed"] == f"2026-11-{attempt_day}"
            assert "Previous price observation 2026-11-10T22:00:00Z (UTC)" in captions
            assert not any("Previous SEC filing observation" in value for value in captions)
        else:
            assert row["Annual filed"] == "2026-03-01 · Last verified"
            assert row["Quarterly filed"] == "Unavailable"
            assert row["Yahoo close"] == "Unavailable"
            assert "Previous SEC filing observation 2026-11-10T22:00:00Z (UTC)" in captions
            assert not any("Previous price observation" in value for value in captions)

    outage_calls = [PROFILE, price_url] if source == "Yahoo" else [PROFILE]
    assert calls == [PROFILE, price_url, *outage_calls, *outage_calls]
    attempt_day = 13
    app.button(key=key).click().run()
    assert not app.exception and calls == [PROFILE, price_url, *outage_calls, *outage_calls, PROFILE, price_url]
    row = app.table[0].value.iloc[0]
    assert row["Annual filed"] == "2026-11-13" and row["Yahoo close"] == "USD 11.00 · 2026-11-13"
    assert not any("Previous " in node.value for node in app.caption)
    assert any("Price observed 2026-11-13T22:00:00Z" in node.value for node in app.caption)
    assert any("SEC filings observed 2026-11-13T22:00:00Z" in node.value for node in app.caption)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("source", ["SEC", "Yahoo"])
def test_malformed_http_does_not_carry_over_previous_evidence(tmp_path, source):
    def malformed(*args):
        raise BadStatusLine("private malformed response")

    result, = check(tmp_path, malformed if source == "SEC" else response([_filing()]), FICT,
                    include_prices=True, observed_at=CLOSE_CHECK_TIME, price_fetcher=malformed)
    assert result["status"] == ("unavailable" if source == "SEC" else "checked")
    assert "private" not in str(result)
    assert not result.get("filings_interrupted") and not result["price"].get("interrupted")


@pytest.mark.parametrize("hold", ["changed venue", "different issuer", "conflicting filing metadata"])
def test_refresh_drops_affected_previous_anchors_after_a_verified_conflict(tmp_path, monkeypatch, hold):
    attempt_day = 10
    annual = _filing()
    calls = []

    def fetch_sec(url, agent):
        calls.append(url)
        if attempt_day == 10:
            return response([annual])(url, agent)
        if hold == "changed venue":
            return response([annual], exchanges=("NYSE",))(url, agent)
        if attempt_day == 12:
            raise _temporary_provider_failure(url, 503)
        if hold == "different issuer":
            return response([annual], issuer=OTHER)(url, agent)
        conflicting = {**annual, "accessionNumber": "0000001234-26-000004", "primaryDocument": "alternate.htm"}
        return response([annual, conflicting])(url, agent)

    def fetch_price(url):
        calls.append(url)
        if attempt_day > 10 and hold == "changed venue":
            raise _temporary_provider_failure(url, "timeout")
        return _price_response(close_day=attempt_day)(url)

    app = _run_with_filing_sources(tmp_path, monkeypatch, fetch_sec, fetch_price,
                                   lambda: CLOSE_CHECK_TIME.replace(day=attempt_day))
    key = "personal-sec-filings:local:check"
    app.button(key=key).click().run()
    assert not app.exception and app.table[0].value.iloc[0]["Yahoo close"] == "USD 11.00 · 2026-11-10"

    attempt_day = 11
    app.button(key=key).click().run()
    assert not app.exception
    row = app.table[0].value.iloc[0]
    if hold == "changed venue":
        assert row["Yahoo close"] == "Unavailable" and row["Annual filed"] == annual["filingDate"]
    elif hold == "different issuer":
        assert row["Yahoo close"] == row["Annual filed"] == "Unavailable"
    else:
        assert row["Yahoo close"] == "USD 11.00 · 2026-11-11" and row["Annual filed"] == "Held"
    assert not any("Last verified" in value for value in row)

    attempt_day = 12
    app.button(key=key).click().run()
    assert not app.exception
    row = app.table[0].value.iloc[0]
    assert row["Yahoo close"] == "Unavailable"
    assert row["Annual filed"] == (annual["filingDate"] if hold == "changed venue" else "Unavailable")
    assert not any("Last verified" in value for value in row)
    assert calls.count(price_source_url(FICT.ticker)) == {
        "changed venue": 3, "different issuer": 1, "conflicting filing metadata": 2,
    }[hold]
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("failure, phrase", [
    (URLError(TimeoutError("private timeout diagnostic")), "timed out"),
    (HTTPError(PROFILE, 429, "private rate diagnostic", None, None), "rate limiting"),
    (HTTPError(PROFILE, 401, "private authentication diagnostic", None, None), "denied access"),
    (HTTPError(PROFILE, 403, "private access diagnostic", None, None), "denied access"),
])
def test_outage_pauses_remaining_requests_and_allows_an_explicit_retry(tmp_path, failure, phrase):
    calls = []

    def fail(url, agent):
        calls.append(url)
        raise failure

    failed, skipped = check(tmp_path, fail, FICT, OTHER)
    assert calls == [PROFILE]
    assert failed["status"] == "unavailable" and phrase in failed["message"]
    assert skipped["status"] == "not_attempted" and not failed["filings"] and not skipped["filings"]
    assert "private" not in str((failed, skipped))
    recovered, = check(tmp_path, response([_filing()]), FICT)
    assert [row["status"] for row in recovered["filings"]] == ["baseline_missing", "not_found"]
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("failure", [404, 410])
def test_missing_issuer_resource_does_not_defer_a_separate_issuer(tmp_path, failure):
    unavailable_url = f"https://data.sec.gov/submissions/CIK{OTHER.sec_cik}.json"
    calls = []

    def fetch(url, agent):
        calls.append(url)
        if url == unavailable_url:
            raise HTTPError(url, failure, "private issuer diagnostic", None, None)
        return response([_filing()])(url, agent)

    missing, checked = check(tmp_path, fetch, OTHER, FICT)
    assert calls == [unavailable_url, PROFILE]
    assert missing["status"] == "unavailable" and "resource for this issuer" in missing["message"]
    assert "private" not in missing["message"]
    assert checked["status"] == "checked"
    assert not list(tmp_path.iterdir())


def test_filing_check_rejects_wrong_issuer_and_commercial_mode(tmp_path, monkeypatch):
    wrong_issuer, = check(tmp_path, response([_filing()]), OTHER)
    assert wrong_issuer["status"] == "unavailable" and not wrong_issuer["filings"]
    assert "did not match this issuer’s CIK" in wrong_issuer["message"]
    monkeypatch.setenv("COMMERCIAL_RESEARCH_MODE", "true")
    with pytest.raises(ValueError, match="local personal"):
        check(tmp_path, lambda *_args: pytest.fail("must not fetch"), FICT)


def test_current_report_cannot_reuse_a_saved_periodic_accession(tmp_path):
    from test_online_filing_context import _inventory

    inventory = _inventory()
    save(context(**SCOPE, observed_at=inventory["observed_at"], filing_inventory=inventory), tmp_path, **SCOPE)
    conflict = _current_filing(1, "2026-11-09")
    checked, = check(tmp_path, response([conflict]), FICT)
    assert checked["current_reports"] == []
    assert checked["current_reports_withheld"] == 1


def test_same_current_report_in_two_utc_formats_counts_once(tmp_path):
    from test_online_filing_context import _inventory

    report = _current_filing(10, "2026-11-07")
    alternate = {**report, "acceptanceDateTime": "2026-11-07T12:00:00+00:00"}
    inventory = _inventory([report, alternate])
    save(context(**SCOPE, observed_at=inventory["observed_at"], filing_inventory=inventory), tmp_path, **SCOPE)
    checked, = check(tmp_path, response([report, alternate]), FICT)
    assert checked["current_reports_withheld"] == 0
    assert [r["status"] for r in checked["current_reports"]] == ["previously_saved"]


def test_monitor_rechecks_annual_review_after_a_cached_source_check(tmp_path, monkeypatch):
    from src import personal_filing_check, personal_research_list
    from src.sec_research_review import capture_review, save_review
    from test_multi_company_sec_review import issuer_view
    from test_personal_research_list import _inbox_app

    ticker, cik = "AMD", "0000002488"
    issuer, = personal_research_list.add_research_issuer("local", ticker, cik, {}, project_root=tmp_path)
    receipt = capture_review(issuer_view(ticker, cik), profile_key="local", saved_at="2026-11-02T22:00:00Z")
    annual = _filing(receipt["period_end"], receipt["filing_date"], receipt["accession"], receipt["form"])
    calls = []

    def fetch(url, agent):
        calls.append(url)
        return response([annual], issuer=issuer, exchanges=())(url, agent)

    def check_at(tracked, **kwargs):
        return check_latest_sec_filings(tracked, **kwargs, observed_at=CHECK_TIME, fetcher=fetch,
            price_fetcher=lambda *args: pytest.fail("No verified listing"))

    monkeypatch.setattr(personal_filing_check, "check_latest_sec_filings", check_at)
    monkeypatch.setenv("SEC_USER_AGENT", AGENT)
    app = AppTest.from_function(_inbox_app)
    app.session_state["test_root"] = str(tmp_path)
    app.run()
    app.button(key="personal-sec-filings:local:check").click().run()

    def is_match():
        assert not app.exception and calls == [f"https://data.sec.gov/submissions/CIK{cik}.json"]
        return any("Matches the filing in a saved annual review" in node.value for node in app.markdown)

    assert not is_match()
    path = save_review(receipt, tmp_path)
    original = path.read_bytes()
    app.run()
    assert is_match()
    with monkeypatch.context() as patch:
        patch.setattr(personal_filing_check, "compare_reviews", lambda *args: {"status": "withheld"})
        app.run()
        assert not is_match()
    path.write_bytes(b"{}")
    app.run()
    assert not is_match()
    assert any("Saved annual filing reviews could not be verified" in node.value for node in app.caption)
    path.write_bytes(original)
    app.run()
    assert is_match()
    assert path.read_bytes() == original
