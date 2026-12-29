"""Separate an annual assumption change from an interim sales surprise in a fictional fiscal year."""
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal

import pytest
from streamlit.testing.v1 import AppTest

from src import holdings_dcf_surprises as bridge
from src.holdings_dcf_progress import verified_dcf
from src.holdings_expectations import Expectation
from test_holdings_business_review import _table, _widget
from test_holdings_dcf_progress import _sample
from test_holdings_sales_progress import pair as pair, sales_pair as sales_pair


def _example(sales_pair):
    company, saves, context = _sample(sales_pair)
    latest, reason = verified_dcf(company.key, saves, context, {}, "version")
    assert not reason
    model = deepcopy(latest.model)
    model["assumptions"]["growth_path"][0] = 0
    old = replace(latest, model=model, saved="2026-05-15T12:00:00Z")
    estimates = tuple(Expectation(*company.key, report.period.start, end, "Revenues", value, "2026-05-02T10:00:00Z")
                      for (end, report, _), value in zip(company.reports[1:], ("40", "42"), strict=True))
    return company, old, latest, estimates, context, saves


def test_cutoffs_require_each_exact_earlier_estimate_and_exclude_later_facts(sales_pair):
    company, old, latest, estimates, *_ = _example(sales_pair)
    case = bridge.reconcile(company, old, latest, estimates)
    assert case.known == 45 and case.expected == 82 and case.reported == 90
    assert case.opening == 150 and case.closing == Decimal("163.20") and case.implied == Decimal("76.80")
    summer = replace(latest, saved="2026-08-01T12:00:00Z")
    case = bridge.reconcile(company, old, summer, estimates)
    assert case.reported == 45 and case.expected == 40 and len(case.observations) == 1
    for mismatch in (replace(estimates[0], usd="-5"), replace(estimates[0], saved_at=old.saved),
                     replace(estimates[0], basis="SalesRevenueNet"),
                     replace(estimates[0], ticker="OTHER")):
        assert bridge.reconcile(company, old, latest, (mismatch, estimates[1])).expected is None
    equal = replace(old, saved=company.reports[1][1].accepted_at.isoformat())
    with pytest.raises(ValueError, match="share a timestamp"):
        bridge.reconcile(company, equal, latest, estimates)
    with pytest.raises(ValueError, match="consecutive"):
        bridge.reconcile(replace(company, reports=company.reports[1:]), old, latest, estimates)


def _panel():
    import streamlit as st
    from src.holdings_dcf_surprises import render
    render(st, *st.session_state.args)


def test_sales_bridge_withdraws_combined_surprise_without_replacing_a_missing_forecast(
        sales_pair, tmp_path, monkeypatch):
    company, before, after, entries, context, saves = _example(sales_pair)
    monkeypatch.setattr(bridge, "_company", lambda *args: company)
    monkeypatch.setattr(bridge.forecasts, "expectations", lambda root: (entries, None))
    app = AppTest.from_function(_panel, default_timeout=12)
    app.session_state.args = (tmp_path, context, company.key, saves, before, after, "test")
    app.run()
    _widget(app.checkbox, "Did my revised annual sales target absorb the quarterly surprise?").check().run()
    title = "Sales left after the same quarters"
    assert _table(app, title) == [
        ["Earlier DCF with my prior estimates", "$150.00", "$82.00", "+$23.00"],
        ["Later DCF with filed sales", "$163.20", "$90.00", "+$28.20"]]
    assert "More sales needed · +$5.20" in app.text[1].value and "$158.00" in app.text[1].value
    assert len(app.get("link_button")) == 2
    entries = entries[:1]
    app.run()
    assert not _table(app, title)
    assert any("hypothetical" in w.value and "$76.80" in w.value for w in app.text)
    company = replace(company, reports=company.reports[1:])
    app.run()
    assert not app.exception and not app.get("link_button") and not app.text


def _portfolio_panel():
    import streamlit as st
    from types import SimpleNamespace
    from src.holdings_dcf_progress import render_progress
    companies, key, root, context = st.session_state.inputs
    render_progress(st, companies, key, {}, root, "v1", context, profile=SimpleNamespace(revision="v1"))


def test_portfolio_separates_real_revisions_from_fixed_targets_and_keeps_unverified_weight(
        sales_pair, tmp_path, monkeypatch):
    company, old, after, entries, context, _ = _example(sales_pair)
    old = replace(old, saved="2026-09-15T12:00:00Z")
    key = company.key
    other = ("OTHER", "0000001002")
    missing = ("NONE", "0000001003")
    reports = tuple((day, replace(report, identity=other), issue) for day, report, issue in company.reports)
    companies = {key: company, other: replace(company, key=other, reports=reports),
                 missing: replace(company, key=missing, reports=())}
    amounts = {key[0]: Decimal(20), other[0]: Decimal(30), missing[0]: Decimal(50)}
    stamps = []

    def version(identity, *args, saved_through=None):
        if saved_through:
            stamps.append(saved_through)
        return (old if identity == other or saved_through else after), ""

    locks = (replace(entries[1], usd="50"), replace(entries[1], ticker=other[0], sec_cik=other[1], usd="55"))
    monkeypatch.setattr(bridge, "verified_dcf", version)
    monkeypatch.setattr(bridge, "_prices", lambda *args: (amounts, "2026-10-30"))
    monkeypatch.setattr(bridge.forecasts, "expectations", lambda root: (locks, None))
    app = AppTest.from_function(_portfolio_panel, default_timeout=12)
    app.session_state.inputs = (companies, other, tmp_path, context)
    app.session_state[bridge._scope("sales-revisions", "v1")] = True
    app.run()
    title = "Sales still needed after new filings"
    first, fixed, unknown = _table(app, title)
    assert stamps == [company.latest.accepted_at - bridge.timedelta(microseconds=1)]
    assert first[2:] == ["Later save", "−$5.00", "+$13.20", "+$18.20", "More needed"]
    assert fixed[2:] == ["Fixed target test", "−$10.00", "$0.00", "+$10.00", "More needed"]
    assert unknown[-1] == "Unmeasured"
    assert "Later save 20.00% · Fixed target test 30.00%" in app.text[0].value and "50.00%" in app.text[0].value
    assert "No later save" in app.text[1].value and len(app.get("link_button")) == 2
    assert _table(app, "Sales left after the same quarters")[1][0] == "Unchanged DCF with filed sales"
    amounts = {}
    app.run()
    assert _table(app, title)[0] == first and not any("20.00%" in w.value for w in app.text)


def test_exceeded_target_never_reports_negative_remaining_sales_as_a_reduction():
    case = bridge.Revision(Decimal(110), Decimal(120), Decimal(90), (), Decimal(45), Decimal(25))
    assert bridge._impact(case) == ("Target exceeded", "+$20.00", "—")
