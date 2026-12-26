"""Private unified refresh, with verified fixtures and no external calls."""

from collections import Counter
from datetime import date
import gzip
import socket
from urllib.error import HTTPError

import pytest
from streamlit.testing.v1 import AppTest

from src import holdings_refresh, online_sec_receipt, personal_filing_check
from src.holdings_profile import Position, load_position_profile, save_positions
from src.online_company_prices import price_source_url
from src.online_research_context_store import list_research_contexts
from src.personal_refresh_store import load_refresh
from src.personal_research_list import load_research_list
from test_holdings_price_refresh import fund_sources as fund_sources
from test_holdings_refresh import sources as sources
from test_personal_filing_check import AGENT, FICT, OTHER, PROFILE, SCOPE


def _panel():
    from pathlib import Path

    import streamlit as st

    from src.holdings_price_refresh import render_price_refresh
    from src.holdings_profile import load_position_profile
    from src.personal_research_list import load_research_list

    scope = dict(profile_key="local", project_root=Path(st.session_state["root"]))
    tracked = load_research_list(**scope)
    profile = load_position_profile(tracked=tracked, **scope)
    index = {(i.ticker, i.sec_cik): i for i in tracked}
    issuers = tuple(index[p.identity] for p in profile.positions)
    render_price_refresh(st, tracked, issuers=issuers, position_revision=profile.revision,
                         today=st.session_state["today"], **scope)


def _save(root, *, both=False):
    tracked = load_research_list("local", project_root=root)
    selected = tracked if both else tracked[:1]
    return save_positions("local", tracked, [Position(i.ticker, i.sec_cik, 17, 7) for i in selected],
                          project_root=root, as_of="2026-11-01", confirmed=False)


@pytest.fixture
def panel(tmp_path, sources, fund_sources, monkeypatch):
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: pytest.fail("Unexpected network access"))
    sources["now"] = sources["now"].replace(day=13)
    original = personal_filing_check.check_latest_sec_filings
    monkeypatch.setattr(personal_filing_check, "check_latest_sec_filings",
                        lambda *a, **kw: original(*a, **kw, observed_at=sources["now"]))
    _save(tmp_path)
    app = AppTest.from_function(_panel, default_timeout=15)
    app.session_state["root"] = str(tmp_path)
    app.session_state["today"] = sources["now"].date()
    app.run()
    assert not app.exception and not sources["calls"]
    return app


def _click(panel, label="Refresh my portfolio"):
    next(b for b in panel.button if b.label == label).click().run()
    assert not panel.exception
    return " ".join(c.value for c in panel.caption)


def test_one_click_covers_held_research_and_tracked_prices_once(tmp_path, sources, panel):
    tracked = load_research_list("local", project_root=tmp_path)
    original = load_position_profile("local", tracked, project_root=tmp_path)
    messages = _click(panel)
    assert "FICT financials · Saved" in messages and "OTHER financials" not in messages
    assert "SPY · Yahoo history saved" in messages and "QQQ · Yahoo history saved" in messages
    assert Counter(sources["calls"]) == Counter([
        PROFILE, PROFILE.replace(FICT.sec_cik, OTHER.sec_cik), holdings_refresh._DIRECTORY,
        f"https://data.sec.gov/api/xbrl/companyfacts/CIK{FICT.sec_cik}.json",
        *(price_source_url(s) for s in ("FICT", "OTHER", "SPY", "QQQ")),
    ])
    saved, = list_research_contexts(**SCOPE, project_root=tmp_path)
    assert saved["context"]["price_context"]["close"] == 11
    assert "payload_raw_base64" not in repr(saved) and AGENT not in repr(saved)
    assert b"payload_raw_base64" not in gzip.decompress(next(tmp_path.rglob("*.monitor.json.gz")).read_bytes())
    sources["calls"].clear()
    panel.run()
    assert not sources["calls"] and not panel.exception
    assert "financials · Saved" not in " ".join(c.value for c in panel.caption)
    assert load_position_profile("local", tracked, project_root=tmp_path) == original


def test_sec_pause_even_on_last_tracked_name_halts_company_research(tmp_path, sources, panel):
    sources["fails"][OTHER.ticker] = 429
    messages = _click(panel)
    assert "financials · Deferred" in messages and "secret" not in messages
    assert "QQQ · Yahoo history saved" in messages
    assert holdings_refresh._DIRECTORY not in sources["calls"]
    assert not list_research_contexts(**SCOPE, project_root=tmp_path)


def test_quote_outage_saves_partial_statements_without_retrying_yahoo(tmp_path, sources, panel):
    sources["price_failure"] = 503
    messages = _click(panel)
    assert "FICT financials · Partial" in messages and "SPY · Deferred" in messages
    assert [url for url in sources["calls"] if "yahoo" in url] == [price_source_url(FICT.ticker)]
    saved, = list_research_contexts(**SCOPE, project_root=tmp_path)
    assert saved["context"]["price_context"]["status"] == "withheld"
    assert "financials · Unchanged" in _click(panel, "Retry financials only · FICT")
    sources.pop("price_failure")
    assert "financials · Saved" in _click(panel, "Retry financials only · FICT")
    assert not any(b.label.startswith("Retry financials") for b in panel.button)


def test_never_substitute_a_different_issuer_receipt(tmp_path, sources):
    tracked = load_research_list("local", project_root=tmp_path)
    wrong = holdings_refresh.fetch_sec_json_receipt(PROFILE.replace(FICT.sec_cik, OTHER.sec_cik), user_agent=AGENT)
    result, = holdings_refresh.refresh_holdings(
        tracked[:1], profile_key="local", project_root=tmp_path, user_agent=AGENT,
        research_sources={(FICT.ticker, FICT.sec_cik): {"submissions": wrong}},
    )
    assert result.status == "held" and not list_research_contexts(**SCOPE, project_root=tmp_path)
    assert PROFILE not in sources["calls"]


def test_only_failed_held_research_is_retried_without_rewriting_monitor(tmp_path, sources, panel, monkeypatch):
    _save(tmp_path, both=True)
    panel.run()
    original = online_sec_receipt._fetch_raw

    def fail_facts(url, contact):
        if OTHER.sec_cik in url and "companyfacts" in url:
            raise HTTPError(url, 404, "private diagnostic", None, None)
        return original(url, contact)

    monkeypatch.setattr(online_sec_receipt, "_fetch_raw", fail_facts)
    sources["failed_fund"] = "QQQ"
    messages = _click(panel)
    assert "OTHER financials · Held" in messages and "FICT financials · Saved" in messages
    assert "private diagnostic" not in messages
    tracked = load_research_list("local", project_root=tmp_path)
    cache = load_refresh("local", tracked, project_root=tmp_path)
    monkeypatch.setattr(online_sec_receipt, "_fetch_raw", original)
    sources["calls"].clear()
    messages = _click(panel, "Retry financials only · OTHER")
    assert "OTHER financials · Saved" in messages
    assert len(sources["calls"]) == 4 and all(FICT.sec_cik not in url for url in sources["calls"])
    assert load_refresh("local", tracked, project_root=tmp_path) == cache
    assert [b.label for b in panel.button if b.label.startswith("Retry")] == ["Retry QQQ only"]


@pytest.mark.parametrize("change", ["positions", "retry_positions", "next_day", "missing_identification"])
def test_old_click_or_missing_identification_is_inert(tmp_path, sources, panel, monkeypatch, change):
    if change == "retry_positions":
        sources["fails"][FICT.ticker] = 404
        _click(panel)
        sources["calls"].clear()
    if change == "missing_identification":
        monkeypatch.delenv("SEC_USER_AGENT")
    elif change == "next_day":
        panel.session_state["today"] = date(2026, 11, 14)
    else:
        _save(tmp_path, both=True)
    _click(panel, "Retry financials only · FICT" if change == "retry_positions" else "Refresh my portfolio")
    assert not sources["calls"]


def test_position_change_during_facts_does_not_publish_old_selection(tmp_path, sources, panel, monkeypatch):
    original = online_sec_receipt._fetch_raw

    def change_sheet(url, contact):
        if "companyfacts" in url:
            _save(tmp_path, both=True)
        return original(url, contact)

    monkeypatch.setattr(online_sec_receipt, "_fetch_raw", change_sheet)
    _click(panel)
    assert not list_research_contexts(**SCOPE, project_root=tmp_path)
