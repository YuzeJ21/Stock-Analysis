"""Workbench refresh failures keep dated evidence outside the current result."""

from src.company_refresh_outcomes import refresh_outcomes_html
from src.online_research_context_store import save_research_context
from test_online_research_tools import CIK, context


def _bundle(*, financial, period_end=None, prices=None, conflict=False):
    return {
        'financial': financial,
        'prices': prices or {'status': 'not_requested'},
        'projection': {'period_end': period_end, 'identity_conflict': conflict},
        'association': {},
    }


def _render(state, current, bundle, tmp_path, *, cik=CIK, requested=()):
    return refresh_outcomes_html(
        state, current, bundle, {'status': 'not_requested'}, expected_cik=cik,
        requested=requested, project_root=tmp_path,
    )


def test_refresh_failure_preserves_a_dated_observation_in_only_its_original_scope(tmp_path):
    state = {}
    current = context()
    successful = _bundle(financial={'status': 'inspection_only'}, period_end='2025-12-31')
    _render(state, current, successful, tmp_path, requested={'financial'})
    failed = _bundle(financial={
        'status': 'unavailable', 'reason': 'sec_fetch_unavailable', 'transport_status': 'timed_out',
    })
    html = _render(state, current, failed, tmp_path, requested={'financial'})
    assert 'timed out' in html and 'period ended 2025-12-31' in html
    assert 'Previous verified observation' in html and 'observed 2026-10-30T12:00:00Z' in html
    assert 'Not requested. Check Valuation &amp; Peers' in html
    assert 'Previous verified observation' not in _render(state, current, failed, tmp_path, cik='0000009876')
    assert 'Previous verified observation' not in _render(
        state, {**current, 'profile_key': 'other-profile'}, failed, tmp_path,
    )
    assert 'Previous verified observation' not in _render(
        state, current, _bundle(financial={'status': 'unavailable', 'reason': 'sec_identity_mismatch'},
                                conflict=True), tmp_path,
    )
    assert 'Previous verified observation' not in _render(state, current, failed, tmp_path)


def test_saved_fallback_links_to_the_exact_historical_snapshot(tmp_path):
    archived = context()
    snapshot = save_research_context(archived, profile_key=archived['profile_key'],
                                     ticker=archived['ticker'], sec_cik=CIK, project_root=tmp_path)
    failed = _bundle(financial={'status': 'unavailable', 'reason': 'sec_fetch_unavailable'})
    html = _render({}, archived, failed, tmp_path)
    assert 'Previous verified observation' in html
    assert 'Open saved snapshot' in html
    assert 'research_snapshot=' + snapshot['snapshot_id'] in html
    assert 'research_cik=' + CIK in html
    assert 'Previous verified observation' not in _render({}, archived, failed, tmp_path, cik='0000009876')


def test_sec_and_yahoo_failures_are_reported_independently(tmp_path):
    failed = _bundle(
        financial={'status': 'configuration_required', 'reason': 'sec_user_agent_required'},
        prices={'status': 'unavailable', 'reason': 'price_source_unavailable',
                'transport_status': 'rate_limited'},
    )
    html = _render({}, context(), failed, tmp_path, requested={'financial', 'prices'})
    assert 'Enter your name and contact' in html
    assert 'rate limiting requests' in html
    assert 'Not requested. Check Valuation &amp; Peers' in html


def _app():
    import streamlit as st
    from src.company_workbench_ui import render_integrated_company

    render_integrated_company(
        st, 'FICT', profile_scope='test', saved_available=False,
        online_candidate={'cik': '0000001234', 'title': 'Fictional Company'},
        render_saved=lambda section: None, render_sources=lambda bundle: None, enable_online_tools=True,
    )


def test_workbench_refresh_then_sec_timeout_keeps_dated_evidence_without_peer_requests(tmp_path, monkeypatch):
    from urllib.error import HTTPError

    from streamlit.testing.v1 import AppTest

    from src import company_workbench_ui, online_company_prices, online_research_tools_ui, sec_annual_history
    from tests.test_self_service_financial_refresh import _fetcher

    _, sample = _fetcher()
    original = sec_annual_history.fetch_sec_online_research_view
    fail = False

    def fetch(url, agent):
        if fail and 'companyfacts/' in url:
            raise TimeoutError('Private SEC transport detail')
        return sample(url, agent)

    def fetch_prices(url):
        raise HTTPError(url, 429, 'Private Yahoo transport detail', {}, None)

    def peers(ticker, state, *, refresh_requested, **_):
        assert not refresh_requested
        return {'status': 'not_requested', 'ticker': ticker}

    monkeypatch.setenv('SEC_USER_AGENT', 'Fictional researcher contact')
    monkeypatch.setattr(online_research_tools_ui, 'PROJECT_ROOT', tmp_path)
    monkeypatch.setattr(sec_annual_history, 'fetch_sec_online_research_view',
                        lambda ticker, **kwargs: original(ticker, source_fetcher=fetch, **kwargs))
    monkeypatch.setattr(online_company_prices, '_raw_fetch', fetch_prices)
    monkeypatch.setattr(company_workbench_ui, 'get_online_peer_valuation', peers)

    app = AppTest.from_function(_app).run()
    app.button(key='company-refresh-all').click().run()
    assert not app.exception
    fail = True
    app.button(key='company-refresh-all').click().run()
    assert not app.exception
    brief = next(row.value for row in app.markdown if 'aria-label="Company Brief"' in row.value)
    assert 'The SEC timed out' in brief and 'Yahoo Finance is rate limiting' in brief
    assert 'Previous verified observation' in brief and 'period ended 2025-12-31' in brief
    assert 'Private SEC transport detail' not in brief and 'Private Yahoo transport detail' not in brief
    assert 'Financial changes need verification' in brief
    app.radio[0].set_value('sources').run()
    assert not app.exception
    assert any('Previous verified observation' in row.value for row in app.markdown)
