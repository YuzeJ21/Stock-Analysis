"""Network-free refresh through the production source parsers, immutable store and Workbench."""

from datetime import timedelta
import json
from urllib.error import HTTPError

import pytest
from streamlit.testing.v1 import AppTest

from src import holdings_refresh as refresh
from src import online_company_prices, online_sec_receipt
from src.online_research_context_store import list_research_contexts, load_research_context
from src.personal_research_list import load_research_list, remove_research_issuer
from src.verified_workbench_evidence import _verified_periods
from test_online_filing_context import _filing, _profile
from test_personal_filing_check import AGENT, CLOSE_CHECK_TIME, FICT, OTHER, SCOPE, _price_response
from test_personal_refresh_store import _track
from test_sec_annual_history import _payload
from test_sec_quarterly_history import _quarter_payload


@pytest.fixture
def sources(tmp_path, monkeypatch):
    _track(tmp_path)
    _track(tmp_path, OTHER)
    state = dict(calls=[], now=CLOSE_CHECK_TIME, fails={}, issuers=(FICT, OTHER), directory={
        str(i): dict(ticker=item.ticker, cik_str=int(item.sec_cik), title=item.title)
        for i, item in enumerate((FICT, OTHER))
    })
    facts = _payload()
    for concept, series in _quarter_payload()["facts"]["us-gaap"].items():
        facts["facts"]["us-gaap"][concept]["units"]["USD"].extend(series["units"]["USD"])
    filings = [_filing(), _filing("2025-09-30", "2025-11-01", "0000001234-25-000003", "10-Q")]
    state["facts"] = facts
    state["profile"] = dict(_profile(filings), exchanges=["Nasdaq"])

    def sec(url, user_agent):
        assert user_agent == AGENT
        state["calls"].append(url)
        if url.endswith("company_tickers.json"):
            body = state["directory"]
        else:
            issuer = next(i for i in state["issuers"] if i.sec_cik in url)
            if issuer.ticker in state["fails"]:
                raise HTTPError(url, state["fails"][issuer.ticker], "secret error", None, None)
            raw = state["facts"] if "companyfacts" in url else state["profile"]
            body = json.loads(json.dumps(raw).replace(FICT.sec_cik, issuer.sec_cik).replace(FICT.ticker, issuer.ticker))
            body["cik"] = int(issuer.sec_cik)
        return json.dumps(body).encode(), {}, url

    def quote(url):
        state["calls"].append(url)
        if state.get("price_failure"):
            raise HTTPError(url, state["price_failure"], "secret error", None, None)
        ticker = next(i.ticker for i in state["issuers"] if f"/{i.ticker}?" in url)
        return _price_response(symbol=state.get("symbol", ticker))(url)

    monkeypatch.setattr(online_sec_receipt, "_fetch_raw", sec)
    monkeypatch.setattr(online_company_prices, "_raw_fetch", quote)
    def at_fixture_time(fetch):
        return lambda *args, **kwargs: fetch(*args, **kwargs, observed_at=state["now"])
    for name in ("fetch_sec_json_receipt", "fetch_sec_online_research_view", "fetch_online_company_prices"):
        monkeypatch.setattr(refresh, name, at_fixture_time(getattr(refresh, name)))
    monkeypatch.setattr(refresh, "_now", lambda: state["now"])
    monkeypatch.setenv("SEC_USER_AGENT", AGENT)
    return state


def _run(root, **kwargs):
    issuers = load_research_list("local", project_root=root)
    return refresh.refresh_holdings(issuers, profile_key="local", user_agent=AGENT, project_root=root, **kwargs)


def test_checked_sources_build_real_replayable_baselines_and_skip_repeat(tmp_path, sources):
    first = _run(tmp_path)
    assert [r.status for r in first] == ["saved", "saved"]
    assert sum(url.endswith("company_tickers.json") for url in sources["calls"]) == 1
    assert len(sources["calls"]) == 7
    saved = load_research_context(first[0].snapshot_id, **SCOPE, project_root=tmp_path)
    assert saved["historical"] and not saved["current"]
    context = saved["context"]
    assert not context["saved_readiness_promoted"] and context["scenario"] is None
    assert context["price_context"]["close"] == 11
    assert AGENT not in json.dumps(context)
    periods = _verified_periods(context, as_of=sources["now"], current_only=True)
    assert {p.kind: p.facts["revenue"].value for p in periods} == {"annual": 150, "quarterly": 130}
    sources["now"] += timedelta(minutes=1)
    repeat = _run(tmp_path)
    assert all(row.status == "unchanged" for row in repeat)
    assert repeat[0].snapshot_id == first[0].snapshot_id
    assert len(list_research_contexts(**SCOPE, project_root=tmp_path)) == 1


def test_missing_issuer_isolated_and_fresh_issuer_continues(tmp_path, sources):
    first = _run(tmp_path)[0]
    sources["fails"]["FICT"] = 404
    held, other = _run(tmp_path)
    assert held.status == "held" and "secret" not in held.detail
    assert other.status == "unchanged"
    assert [row["snapshot_id"] for row in list_research_contexts(**SCOPE, project_root=tmp_path)] == [first.snapshot_id]


def test_conflicting_directory_cik_blocks_before_company_requests(tmp_path, sources):
    sources["directory"]["0"]["cik_str"] = 9999
    held, other = _run(tmp_path)
    assert held.status == "held" and "identity" in held.detail.lower()
    assert other.status == "saved"
    assert not any("9999" in url or FICT.sec_cik in url for url in sources["calls"])
    assert not list_research_contexts(**SCOPE, project_root=tmp_path)


@pytest.mark.parametrize("gap", ["price_failure", "symbol"])
def test_retain_verified_filings_but_no_wrong_or_unavailable_price(tmp_path, sources, gap):
    sources[gap] = 404 if gap == "price_failure" else "WRONG"
    result = _run(tmp_path)[0]
    assert result.status == "partial" and "close" in result.detail
    context = load_research_context(result.snapshot_id, **SCOPE, project_root=tmp_path)["context"]
    assert context["price_context"]["status"] == "withheld"
    assert "close" not in context["price_context"]


def test_missing_facts_hold_without_publishing_empty_context(tmp_path, sources):
    sources["facts"]["facts"] = {}
    results = _run(tmp_path)
    assert all(r.status == "held" for r in results)
    assert not list_research_contexts(**SCOPE, project_root=tmp_path)


def test_same_filing_with_degraded_price_keeps_better_baseline(tmp_path, sources):
    original = _run(tmp_path)[0]
    sources["price_failure"] = 503
    result = _run(tmp_path)[0]
    assert result.status == "held" and "close" in result.detail
    assert [r["snapshot_id"] for r in list_research_contexts(**SCOPE, project_root=tmp_path)] == [original.snapshot_id]


def test_annual_amendment_keeps_quarter_only_and_reopens_qualified_history(tmp_path, sources):
    sources["profile"] = dict(_profile([
        _filing(form="10-K/A", filed="2026-03-05", accession="0000001234-26-000002"),
        _filing(),
        _filing("2025-09-30", "2025-11-01", "0000001234-25-000003", "10-Q"),
    ]), exchanges=["Nasdaq"])
    result = _run(tmp_path)[0]
    assert result.status == "partial" and "Annual held" in result.detail
    saved = load_research_context(result.snapshot_id, **SCOPE, project_root=tmp_path)
    periods = _verified_periods(saved["context"], as_of=sources["now"], current_only=True)
    assert [p.kind for p in periods] == ["quarterly"]
    assert saved["context"]["scenario_base"]["status"] == "withheld"


def test_removed_during_fetch_or_changed_directory_never_creates_snapshot(tmp_path, sources, monkeypatch):
    original = refresh.fetch_online_company_prices

    def after_removal(ticker, **kwargs):
        if ticker == FICT.ticker:
            remove_research_issuer("local", FICT.sec_cik, project_root=tmp_path)
        return original(ticker, **kwargs)

    monkeypatch.setattr(refresh, "fetch_online_company_prices", after_removal)
    one, two = _run(tmp_path)
    assert one.status == "held" and two.status == "saved"
    assert not list_research_contexts(**SCOPE, project_root=tmp_path)


def test_older_filing_never_supersedes_verified_period(tmp_path, sources):
    original = _run(tmp_path)[0]
    sources["profile"] = dict(_profile([
        _filing(),
        _filing("2025-06-30", "2025-08-01", "0000001234-25-000002", "10-Q"),
    ]), exchanges=["Nasdaq"])
    result = _run(tmp_path)[0]
    assert result.status == "held"
    assert [r["snapshot_id"] for r in list_research_contexts(**SCOPE, project_root=tmp_path)] == [original.snapshot_id]


def test_rate_limit_defers_next_issuer(tmp_path, sources):
    sources["fails"]["FICT"] = 429
    one, two = _run(tmp_path)
    assert one.status == "held" and two.status == "deferred"
    assert not any(OTHER.sec_cik in url for url in sources["calls"])


def test_peer_check_explicit_and_isolated(tmp_path, sources, monkeypatch):
    calls = []

    def fail(ticker, state, *, expected_cik, refresh_requested, user_agent):
        assert refresh_requested and user_agent == AGENT and not state
        calls.append((ticker, expected_cik))
        raise OSError("secret error")

    monkeypatch.setattr(refresh, "get_online_peer_valuation", fail)
    results = _run(tmp_path, include_peers=True)
    assert calls == [(FICT.ticker, FICT.sec_cik), (OTHER.ticker, OTHER.sec_cik)]
    assert all(r.status == "partial" and "peer" in r.detail.lower() and "secret" not in r.detail for r in results)
    assert list_research_contexts(**SCOPE, project_root=tmp_path)


@pytest.mark.parametrize("mode", ["hosted", "commercial", "default", "removed", "missing_contact"])
def test_no_provider_access_for_invalid_scope_or_missing_contact(tmp_path, sources, monkeypatch, mode):
    issuers = load_research_list("local", project_root=tmp_path)[:1]
    if mode == "hosted":
        monkeypatch.setenv("STOCK_RESEARCH_ACCESS_MODE", "workspace")
    if mode == "commercial":
        monkeypatch.setenv("COMMERCIAL_RESEARCH_MODE", "true")
    if mode == "removed":
        remove_research_issuer("local", FICT.sec_cik, project_root=tmp_path)
    with pytest.raises(ValueError):
        refresh.refresh_holdings(issuers, profile_key="default" if mode == "default" else "local",
                                 project_root=tmp_path, user_agent="" if mode == "missing_contact" else AGENT)
    assert not sources["calls"]


def _refresh_app():
    from pathlib import Path
    import streamlit as st
    from src.holdings_refresh import render_holdings_refresh
    from src.personal_research_list import load_research_list

    root = Path(st.session_state["root"])
    tracked = load_research_list("local", project_root=root)
    render_holdings_refresh(st, tracked, profile_key="local", project_root=root)


def test_explicit_one_issuer_then_rerun_never_refetches(tmp_path, sources):
    app = AppTest.from_function(_refresh_app, default_timeout=15)
    app.session_state["root"] = str(tmp_path)
    app.run()
    assert not app.exception and not sources["calls"]
    app.selectbox[0].select_index(1).run()
    assert not sources["calls"]
    app.button[0].click().run()
    assert not app.exception and len(sources["calls"]) == 4
    assert len(list_research_contexts(**SCOPE, project_root=tmp_path)) == 1
    app.run()
    assert not app.exception and len(sources["calls"]) == 4
