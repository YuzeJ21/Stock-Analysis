"""Recall locked explanations without assigning a lesson the owner could only have seen later."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

from streamlit.testing.v1 import AppTest

from src import holdings_expectations as estimates
from src.holdings_reason_history import comparisons, matches, topics
from src.online_research_context_store import _snapshot
from test_holdings_business_review import _table, _widget
from test_holdings_expectations import BEFORE, ENTRY, _held, _path
from test_holdings_fundamentals import FICT, KEY, NOW, _context
from test_holdings_profile import _load


def _row(e, accepted, actual):
    period = SimpleNamespace(start=e.start, end=e.end, source_url="https://example.org/quarter")
    q = estimates.ReportedQuarter((e.ticker, e.sec_cik), period, accepted, {e.basis: Decimal(actual)})
    return e, "Before", "", q


def test_same_terms_in_an_alternative_and_a_different_company_cannot_create_a_repeated_miss():
    later = replace(ENTRY, reason="Cloud capacity constrains renewals.")
    earlier = replace(later, start="2025-01-01", end="2025-03-31", saved_at="2024-12-30T09:00:00Z")
    other = replace(later, ticker="MOCK", sec_cik="0000005678")
    flip = replace(earlier, reason="Price cuts", alternative=later.reason)
    cases = [_row(later, NOW, "0"), _row(other, NOW, "-5"), _row(flip, BEFORE, "2")]
    assert "capacity" in topics(cases)
    assert not list(comparisons(matches(cases, "CAPACITY cloud", lambda key: True, NOW)))
    assert not matches(cases, "capacity price", lambda key: True, NOW)
    cases[2] = _row(earlier, BEFORE, "2")
    results = matches(cases, "capacity", lambda key: key == KEY, NOW)
    assert len(results) == 3 and results[-1].outcome == "Unverified"
    assert [p[2] for p in comparisons(results)] == ["Earlier result not public before lock"]
    cases[2] = _row(earlier, BEFORE-timedelta(seconds=1), "2")
    assert [p[2] for p in comparisons(matches(cases, "capacity", lambda key: True, NOW))] == ["Repeated estimate high"]
    cases[2] = _row(earlier, BEFORE-timedelta(seconds=1), "11")
    assert [p[2] for p in comparisons(matches(cases, "capacity", lambda key: True, NOW))] == ["Miss changed sides"]
    cases[2] = (*cases[2][:3], replace(cases[2][3], conflicts={earlier.basis}))
    assert [p[2] for p in comparisons(matches(cases, "capacity", lambda key: True, NOW))] == ["Earlier result unverified"]


def test_find_a_prior_assumption_recheck_the_filing_and_reopen_the_locked_quarter(tmp_path, monkeypatch):
    def panel():
        import streamlit as st
        from src.holdings_expectations import render_expectations
        st.session_state["hp-expectations"] = True
        render_expectations(st, **st.session_state.params)

    tracked = _held(tmp_path)
    monkeypatch.setattr(estimates, "_now", lambda: BEFORE)
    estimates._save(tmp_path, (KEY,), None, KEY, ENTRY.start, ENTRY.end, ENTRY.basis, ENTRY.usd,
                    reason="Member retention supported fees.", alternative="Promotion changed timing.")
    before = _path(tmp_path).read_bytes()
    monkeypatch.setattr(estimates, "_now", lambda: NOW)
    context = _context()
    inventory = context["filing_inventory"]
    params = dict(issuers=(FICT,), profile=_load(tmp_path, tracked), confirmed=True,
                  today=NOW.date(), profile_key="local", project_root=tmp_path,
                  snapshots={KEY: _snapshot(context)}, inventories={KEY: inventory},
                  checks={KEY: dict(filing_status="checked", filing_success_at=inventory["observed_at"])},
                  coverage={KEY: "Checked"})
    app = AppTest.from_function(panel)
    app.session_state.params = params
    app.run()
    _widget(app.checkbox, "Where have I used the same reasoning before?").check().run()
    _widget(app.text_input, "Search my forecast reasoning").set_value("retention").run()
    title = "My forecasts using this wording"
    row, = _table(app, title)
    assert row[-3:] == ["Original", "$10.00", "Estimate low"]
    assert any("Original 10-Q accepted" in b.label for b in app.get("link_button"))
    params["incomplete"] = {KEY}
    app.run()
    assert _table(app, title)[0][-1] == "Unverified"
    assert not any("Original 10-Q accepted" in b.label for b in app.get("link_button"))
    _widget(app.button, "Open this saved quarter").click().run()
    assert not app.exception and _widget(app.selectbox, "Saved expectations").value == "FICT · 2025-09-30"
    assert _path(tmp_path).read_bytes() == before
