"""Financial rows for held issuers use only exact, authorized saved observations."""

from datetime import timedelta
import json

import pytest
from streamlit.testing.v1 import AppTest

from src.holdings_fundamentals import financial_periods, render_holdings_fundamentals
from src.online_research_context_store import _snapshot, save_research_context
from src.personal_research_list import TrackedIssuer
from test_online_filing_context import _filing
from test_online_research_tools import CIK, NOW, context
from test_reported_earnings import _fetch
from test_verified_workbench_evidence import _other_issuer


FICT = TrackedIssuer("FICT", CIK, "Fictional Company", "sec_directory")
OTHER = TrackedIssuer("MOCK", "0000005678", "Other issuer", "sec_directory")
KEY = (FICT.ticker, FICT.sec_cik)


def _context(change=None):
    return dict(context(_fetch(change)), profile_key="local")


def _amended(facts, filings):
    filings.append(_filing("2025-12-31", "2026-05-01", "0000001234-26-000038", "10-K/A"))


def _periods(saved, **kw):
    return {p.kind: p for p in financial_periods(FICT, saved, today=NOW.date(), **kw)}


def _app():
    from pathlib import Path
    import streamlit as st
    from src.holdings_fundamentals import render_holdings_fundamentals
    render_holdings_fundamentals(st, st.session_state.issuers, st.session_state.snapshots,
                                 today=st.session_state.today, project_root=Path(st.session_state.root),
                                 inventories=st.session_state.inventories)


def _render(tmp_path, *, issuers=(FICT,), snapshots=None, inventories=None):
    app = AppTest.from_function(_app, default_timeout=20)
    app.session_state["issuers"] = issuers
    app.session_state["snapshots"] = snapshots or {}
    app.session_state["inventories"] = inventories or {}
    app.session_state["today"] = NOW.date()
    app.session_state["root"] = str(tmp_path)
    app.run()
    assert not app.exception
    return app


def _text(app):
    return " ".join(x.value for x in [*app.markdown, *app.caption, *app.info])


def test_cash_comparison_excludes_cumulative_quarters_and_keeps_valid_profit_changes():
    context = _context()
    rows = _periods(_snapshot(context))
    assert rows["quarterly"].cash_bridge is None
    annual = rows["annual"].cash_bridge
    assert annual.current.operations == 20
    assert round(annual.current.remaining - annual.prior.remaining, 2) == 12
    prior = next(r for r in context["business_trend"]["periods"] if r["period_end"] == "2024-12-31")
    del prior["fields"]["capital_expenditures"]
    changed = _periods(_snapshot(context))["annual"]
    assert changed.cash_bridge is None
    assert changed.prior_operating_margin_pct == rows["annual"].prior_operating_margin_pct
    assert changed.revenue_yoy_pct == 25


def test_exact_direct_periods_include_qualified_earnings_yoy_and_cash(tmp_path):
    saved = save_research_context(_context(), profile_key="local", ticker="FICT", sec_cik=CIK,
                                  project_root=tmp_path)
    rows = _periods(saved)
    q, year = rows["quarterly"], rows["annual"]
    assert (q.start, q.end, q.currency) == ("2025-07-01", "2025-09-30", "USD")
    assert (q.revenue, q.operating_income, q.operating_margin_pct, q.net_income, q.diluted_eps) == (130, 13, 10, 13, .89)
    assert q.cash_after_ppe is None and q.revenue_yoy_pct is None
    assert (year.revenue, year.revenue_yoy_pct, year.net_income, year.diluted_eps) == (150, 25, 24, .66)
    assert year.operating_margin_pct == pytest.approx(100 * 20 / 150)
    assert (year.cash_from_operations, year.capital_expenditures, year.cash_after_ppe) == (30, 7, 23)
    assert q.source_url.endswith("/000000123425000003/report.htm")
    assert year.source_url.endswith("/000000123426000001/report.htm")
    app = _render(tmp_path, issuers=(FICT, OTHER), snapshots={KEY: saved})
    markup = _text(app)
    assert q.source_url in markup and "2025-09-30" in markup and "10.00%" in markup
    assert "0.89" in markup and "MOCK" in markup and "No saved" in markup
    app.radio[0].set_value("Fiscal year").run()
    assert not app.exception
    markup = _text(app)
    assert year.source_url in markup and "+25.00%" in markup and "2024-12-31" in markup
    assert "13.33%" in markup and "23" in markup
    assert "0.89" not in markup


@pytest.mark.parametrize("form,document", [("10-K/A", "change.htm"), ("10-K", "other.htm"),
                                           ("10-K/A", "")])
def test_new_prior_year_evidence_holds_only_growth_across_financials_and_kpis(tmp_path, form, document):
    from src import holdings_kpi_review

    def prior_change(facts, filings):
        filings.append(dict(_filing("2024-12-31", "2026-05-01", "0000001234-26-000038", form),
                            primaryDocument=document))

    saved = _snapshot(_context())
    inventory = _context(prior_change)["filing_inventory"]
    rows = _periods(saved, inventory=inventory)
    annual = rows["annual"]
    assert annual.revenue == 150 and rows["quarterly"].revenue == 130
    assert annual.revenue_yoy_pct is None and annual.prior_source is None
    assert annual.prior_operating_margin_pct is None and annual.prior_operations is None
    assert "Prior filing" in annual.prior_issue
    cells = holdings_kpi_review._cells(FICT, "revenue", saved, inventory, NOW.date())
    assert "USD 150.00" in cells and annual.prior_issue in cells and "+25.00%" not in cells
    app = _render(tmp_path, snapshots={KEY: saved}, inventories={KEY: inventory})
    app.radio[0].set_value("Fiscal year").run()
    assert not app.exception and annual.prior_issue in _text(app) and "+25.00%" not in _text(app)


@pytest.mark.parametrize("issue", ["profile", "issuer", "checksum", "receipt", "future", "empty"])
def test_no_financial_substitution_on_failed_checks(issue):
    data = _context()
    if issue == "profile":
        data["profile_key"] = "default"
    elif issue == "issuer":
        data = _other_issuer(data)
    elif issue == "receipt":
        data["source_receipts"] = []
    elif issue == "future":
        data["observed_at"] = (NOW + timedelta(days=1)).isoformat()
    saved = _snapshot(data)
    if issue == "checksum":
        saved["context"]["business_trend"]["periods"][-1]["fields"]["revenue"]["value"] = 99999
    assert not _periods(None if issue == "empty" else saved)


@pytest.mark.parametrize("fault", ["damaged", "other issuer", "empty", "future"])
def test_supplied_invalid_inventory_cannot_reinstate_saved_financials_or_kpi(fault):
    from src.holdings_kpi_review import threshold_reading

    context = _context()
    saved = _snapshot(context)
    inventory = context["filing_inventory"]
    if fault == "damaged":
        inventory = dict(inventory, packet_digest="0" * 64)
    elif fault == "other issuer":
        inventory = _other_issuer(context)["filing_inventory"]
    elif fault == "empty":
        inventory = {}
    else:
        from test_holdings_valuation import reseal_inventory
        inventory = reseal_inventory(dict(inventory, observed_at=(NOW + timedelta(days=1)).isoformat()))
    assert not _periods(saved, inventory=inventory)
    hit, detail, url = threshold_reading(FICT, "revenue", ("Quarter above", "120"), saved, inventory, NOW.date())
    assert hit is None and not url and "could not be verified" in detail
    assert _periods(saved)["quarterly"].revenue == 130


def test_bad_filing_inventory_holds_only_that_company_until_rechecked(tmp_path):
    context = _context()
    saved = {KEY: _snapshot(context), (OTHER.ticker, OTHER.sec_cik): _snapshot(_other_issuer(context))}
    bad = dict(context["filing_inventory"], packet_digest="f" * 64)
    app = _render(tmp_path, issuers=(FICT, OTHER), snapshots=saved, inventories={KEY: bad})
    html = _text(app)
    assert "could not be verified" in html and "000000123425000003" not in html
    assert "MOCK" in html and "0.89" in html
    app.session_state.inventories = {KEY: context["filing_inventory"]}
    app.run()
    assert not app.exception and "000000123425000003" in _text(app)


def test_another_filing_for_the_current_quarter_holds_that_period_even_when_the_latest_anchor_is_identical():
    from test_online_filing_context import _filing

    def additional_version(facts, filings):
        filings.append(_filing("2025-09-30", "2025-10-31", "0000001234-25-000057", "10-Q"))

    saved = _snapshot(_context())
    inventory = _context(additional_version)["filing_inventory"]
    assert inventory["latest"]["quarterly"] == saved["context"]["filing_inventory"]["latest"]["quarterly"]
    periods = _periods(saved, inventory=inventory)
    assert "quarterly" not in periods and periods["annual"].net_income == 24


def test_earnings_use_their_own_proof_and_yoy_requires_matching_definition():
    data = _context()
    trend = data["business_trend"]
    trend["reported_earnings"]["quarterly:2025-09-30"]["sec_cik"] = OTHER.sec_cik
    old = next(p for p in trend["periods"] if p["period_end"] == "2024-12-31")
    old["fields"]["revenue"]["concept"] = "RevenueFromContractWithCustomerExcludingAssessedTax"
    rows = _periods(_snapshot(data))
    assert rows["annual"].revenue_yoy_pct is None and rows["annual"].net_income == 24
    assert rows["annual"].prior_operating_margin_pct is None and rows["annual"].prior_operations is None
    assert rows["quarterly"].revenue == 130
    assert rows["quarterly"].diluted_eps is None and rows["quarterly"].net_income is None


def test_zero_income_and_eps_are_evidence():
    def zero(facts, filings):
        facts["EarningsPerShareDiluted"]["units"]["USD/shares"][2]["val"] = 0
        facts["NetIncomeLoss"]["units"]["USD"][2]["val"] = 0
    q = _periods(_snapshot(_context(zero)))["quarterly"]
    assert q.net_income == q.diluted_eps == 0


def test_annual_disagreement_holds_only_conflicting_earnings_and_keeps_historical_date():
    data = _context()
    data["earnings_components"]["fields"]["diluted_eps"]["value"] = 22
    saved = _snapshot(data)
    rows = {p.kind: p for p in financial_periods(FICT, saved, today=NOW.date() + timedelta(days=35))}
    assert rows["annual"].net_income == 24 and rows["annual"].diluted_eps is None
    assert rows["quarterly"].diluted_eps == .89
    assert all(p.observed_at.startswith("2026-10-30") for p in rows.values())
    assert saved["context"] == data


def test_one_failed_issuer_does_not_hide_the_other_companies_or_render_bad_urls(tmp_path):
    other = _snapshot(_other_issuer(_context()))
    other["context"]["filing_inventory"]["latest"]["annual"]["source_url"] = "https://example.test/bad"
    app = _render(tmp_path, issuers=(FICT, OTHER),
                  snapshots={KEY: _snapshot(_context()), (OTHER.ticker, OTHER.sec_cik): other})
    markup = _text(app)
    assert "0.89" in markup and "could not be verified" in markup
    assert "example.test" not in markup


def test_newer_amendment_withholds_the_affected_year_only(tmp_path):
    before = _snapshot(_context())
    amended = _snapshot(_context(_amended))
    current = amended["context"]["filing_inventory"]
    assert _periods(amended).keys() == {"quarterly"}
    assert _periods(before, inventory=current).keys() == {"quarterly"}
    app = _render(tmp_path, snapshots={KEY: before}, inventories={KEY: current})
    assert "10-K/A" in _text(app) and "amendment" in _text(app).lower()
    assert "0.66" not in _text(app)


def test_metadata_without_a_snapshot_shows_only_scoped_links_and_private_prompts(tmp_path):
    path = tmp_path / "data/local/operating_metrics.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({CIK: ["Growth by region", "<img src=x>"], OTHER.sec_cik: ["Other issuer prompt"]}))
    path.chmod(0o600)
    inventory = _context()["filing_inventory"]
    app = _render(tmp_path, inventories={KEY: inventory})
    markup = _text(app)
    assert "Growth by region" in markup and "&lt;img src=x&gt;" in markup and "<img src=x>" not in markup
    assert "Other issuer prompt" not in markup and "0.89" not in markup
    assert inventory["latest"]["quarterly"]["source_url"] in markup
    assert "8-K" in markup and "2025-10-28" in markup and "2025-11-28" not in markup
    assert "Workbench" in markup and not app.radio
    other = _text(_render(tmp_path, issuers=(OTHER,), inventories={(OTHER.ticker, OTHER.sec_cik): inventory}))
    assert "Growth by region" not in other and "0000001234" not in other


def test_hosted_and_commercial_disable_private_view_before_preferences(monkeypatch):
    saved = _snapshot(_context())
    for flag, value in (("STOCK_RESEARCH_WORKSPACE_ID", "hosted"), ("COMMERCIAL_RESEARCH_MODE", "true")):
        with monkeypatch.context() as m:
            m.setenv(flag, value)
            assert not _periods(saved)
            render_holdings_fundamentals(None, (FICT,), {KEY: saved}, today=NOW.date())
