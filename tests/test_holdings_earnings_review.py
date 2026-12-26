"""Quarterly portfolio comparisons use only verified, dated local evidence."""

from copy import deepcopy

import pytest
from streamlit.testing.v1 import AppTest

from src.holdings_earnings_review import _cells, render_earnings_review
from src.online_research_context_store import _snapshot
from test_holdings_fundamentals import FICT, KEY, NOW, OTHER, _context
from test_online_filing_context import _filing


def _prior_year(facts, filings):
    for concept, value in (("Revenues", 100), ("NetIncomeLoss", 17)):
        rows = facts[concept]["units"]["USD"]
        rows.append(dict(rows[2], start="2024-07-01", end="2024-09-30", val=value,
                         filed="2024-11-01", fy=2024, accn="0000001234-24-000003"))
    filings.append(_filing("2024-09-30", "2024-11-01", "0000001234-24-000003", "10-Q"))


def _review(context, inventory=None):
    return _cells(FICT, _snapshot(context), inventory, NOW.date())


def _retained(saved, original, stamp=None):
    from src.holdings_fundamentals import quarter_sources
    from src.online_research_context_store import _digest, _validate_snapshot

    copy = _snapshot(deepcopy(original))
    copy["saved_at"] = stamp or copy["observed_at"]
    copy.pop("snapshot_sha256")
    copy["snapshot_sha256"] = _digest(copy)
    _validate_snapshot(copy)
    return quarter_sources({KEY: saved}, {KEY: [saved, copy]})[KEY]


def test_disputes_are_period_specific_when_a_filing_also_supplies_last_year():
    def comparative(facts, filings):
        _prior_year(facts, filings)
        for concept in ("Revenues", "NetIncomeLoss"):
            rows = facts[concept]["units"]["USD"]
            rows[-1].update(accn=rows[2]["accn"], filed=rows[2]["filed"], fy=2025)

    ctx = _context(comparative)
    saved, earlier = _snapshot(ctx), deepcopy(ctx)
    income = earlier["business_trend"]["reported_earnings"]
    income["quarterly:2024-09-30"]["fields"]["net_income"]["value"] = 10
    cells = _cells(FICT, _retained(saved, earlier), ctx["filing_inventory"], NOW.date())
    assert "Net income 13.00" in cells and "Net income +13.00" in cells
    assert "Net income —" in cells.split("<td>")[-1] and "Revenue +30.00%" in cells
    income["quarterly:2025-09-30"]["fields"]["diluted_eps"]["value"] = 1
    cells = _cells(FICT, _retained(saved, earlier), ctx["filing_inventory"], NOW.date())
    assert "Diluted EPS —" in cells and "Net income 13.00" in cells
    assert "Net income —" in cells.split("<td>")[-1]


def test_conflicting_copies_of_a_verified_amendment_hold_the_disputed_figure():
    from src.holdings_expectations import _direct_quarter

    def amended(facts, filings):
        accession = "0000001234-26-000038"
        filings.append(_filing("2025-09-30", "2026-05-01", accession, "10-Q/A"))
        for concept in facts.values():
            for rows in concept["units"].values():
                for row in rows:
                    if row["end"] == "2025-09-30":
                        row.update(form="10-Q/A", accn=accession, filed="2026-05-01")

    ctx = _context(amended)
    saved, earlier = _snapshot(ctx), deepcopy(ctx)
    assert "Net income 13.00" in _review(ctx)
    earlier["business_trend"]["reported_earnings"]["quarterly:2025-09-30"]["fields"]["net_income"]["value"] = 2
    source = _retained(saved, earlier)
    cells = _cells(FICT, source, ctx["filing_inventory"], NOW.date())
    assert "10-Q/A" in cells and "Revenue 130.00" in cells and "Diluted EPS 0.89" in cells
    assert "Net income 13.00" not in cells and "Net margin 10.00%" not in cells
    assert _direct_quarter(FICT, source, ctx["filing_inventory"], NOW, "2025-09-30")[0] is None


def test_retained_conflicts_hold_only_the_disputed_inputs_and_their_ratios():
    from src.holdings_expectations import _direct_quarter
    from src.holdings_fundamentals import financial_periods
    from src.holdings_kpi_review import threshold_evidence

    ctx = _context(_prior_year)
    saved = _snapshot(ctx)
    inventory = ctx["filing_inventory"]
    original = deepcopy(ctx)

    def source(stamp=None):
        return _retained(saved, original, stamp)

    def signal(s, metric):
        return threshold_evidence(FICT, metric, ("Quarter above", "0"), s, inventory, NOW.date())[0][0]

    def quarter(s):
        rows = financial_periods(FICT, s, today=NOW.date(), inventory=inventory)
        return next(r for r in rows if r.kind == "quarterly")

    periods = original["business_trend"]["periods"]
    revenue = next(p for p in periods if p["period_end"] == "2025-09-30")["fields"]["revenue"]
    earnings = original["business_trend"]["reported_earnings"]
    revenue["value"] = 900
    assert signal(source("2028-01-01T12:00:00Z"), "revenue") is True
    s = source()
    assert signal(s, "revenue") is None and signal(s, "operating_income_ratio") is None
    assert signal(s, "net_income") is True
    assert quarter(s).revenue is None and quarter(s).net_income == 13
    assert quarter(s).cash_bridge is None and "30.00%" not in _cells(FICT, s, inventory, NOW.date())
    report, _ = _direct_quarter(FICT, s, inventory, NOW, "2025-09-30")
    assert "revenue" not in report.period.facts and "NetIncomeLoss" in report.figures
    revenue["value"] = 130
    earnings["quarterly:2025-09-30"]["fields"]["net_income"]["value"] = -5
    s = source()
    assert signal(s, "revenue") is True and signal(s, "net_income") is None
    assert quarter(s).net_income is None and quarter(s).diluted_eps == .89
    table = _cells(FICT, s, inventory, NOW.date())
    assert "Revenue +30.00%" in table and "Net margin 10.00%" not in table and "Net income 13.00" not in table
    earnings["quarterly:2025-09-30"]["fields"]["net_income"]["value"] = 13
    earnings["quarterly:2024-09-30"]["fields"]["net_income"]["value"] = 7
    s = source()
    assert quarter(s).net_income == 13
    last = _cells(FICT, s, inventory, NOW.date()).split("<td>")[-1]
    assert "Revenue +30.00%" in last and "Net income —" in last and "Net margin —" in last
    earnings["quarterly:2024-09-30"]["fields"]["net_income"]["value"] = 17
    earnings["quarterly:2025-09-30"]["fields"]["diluted_eps"]["value"] = 1.75
    s = source()
    assert quarter(s).diluted_eps is None and quarter(s).net_income == 13
    assert "Net income -4.00" in _cells(FICT, s, inventory, NOW.date())
    assert ctx == _context(_prior_year)


def test_revenue_profit_and_margin_changes_compare_exact_dates_and_zero_prior_income():
    context = _context(_prior_year)
    before = deepcopy(context)
    html = _review(context)
    assert context == before
    assert "2025-07-01 to 2025-09-30" in html and "000000123425000003/report.htm" in html
    assert "2025-06-30" in html and "000000123425000002/report.htm" in html
    assert "2024-09-30" in html and "000000123424000003/report.htm" in html
    assert "Revenue +8.33%" in html and "Revenue +30.00%" in html
    assert "Net income +13.00" in html and "Net income -4.00" in html
    assert "Net margin +10.00 pp" in html and "Net margin -7.00 pp" in html
    assert "2025-12-31" not in html and "EPS +" not in html


@pytest.mark.parametrize("fault", ("missing", "receipt"))
def test_current_income_gap_retains_corroborated_revenue_and_operating_margin(fault):
    def prior_loss(facts, filings):
        _prior_year(facts, filings)
        facts["OperatingIncomeLoss"]["units"]["USD"][1]["val"] = -6

    context = _context(prior_loss)
    latest = context["business_trend"]["reported_earnings"]["quarterly:2025-09-30"]
    if fault == "missing":
        del latest["fields"]["net_income"]
    else:
        latest["payload_sha256"] = "f" * 64
    original = deepcopy(context)
    html = _review(context)
    assert "Revenue 130.00" in html and "Revenue +8.33%" in html and "Revenue +30.00%" in html
    assert "Operating margin 10.00%" in html and "Operating margin +15.00 pp" in html
    assert html.count("Net income —") == html.count("Net margin —") == 3
    assert ("Diluted EPS 0.89" in html) == (fault == "missing")
    assert "No verified direct-quarter net income" in html
    assert "000000123425000003/report.htm" in html and context == original


def test_zero_operating_margin_and_income_are_reported_not_missing():
    def zero(facts, filings):
        for name in ("OperatingIncomeLoss", "NetIncomeLoss"):
            facts[name]["units"]["USD"][2]["val"] = 0

    html = _review(_context(zero))
    assert "Operating margin 0.00%" in html and "Operating margin -10.00 pp" in html
    assert "Net margin 0.00%" in html and "Net income 0.00" in html
    assert "No verified direct-quarter net income" not in html


@pytest.mark.parametrize("fault", ("receipt", "concept", "missing"))
def test_incompatible_prior_income_leaves_only_independent_revenue_change(fault):
    context = _context(_prior_year)
    prior = context["business_trend"]["reported_earnings"]["quarterly:2025-06-30"]
    if fault == "receipt":
        prior["payload_sha256"] = "f" * 64
    elif fault == "concept":
        prior["fields"]["net_income"]["concept"] = "ProfitLoss"
    else:
        del prior["fields"]["net_income"]
    html = _review(context)
    assert "Revenue +8.33%" in html and "Net income +13.00" not in html
    assert "Net margin +10.00 pp" not in html and "Net margin -7.00 pp" in html


def test_mismatched_revenue_definition_does_not_hide_independent_net_income():
    context = _context()
    rows = context["business_trend"]["periods"]
    prior = next(row for row in rows if row["period_end"] == "2025-06-30")
    prior["fields"]["revenue"]["concept"] = "RevenueFromContractWithCustomerExcludingAssessedTax"
    html = _review(context)
    assert "Revenue +8.33%" not in html and "Net margin +10.00 pp" not in html
    assert "Operating margin +0.00 pp" not in html
    assert "Net income +13.00" in html


def test_goods_only_subtotal_does_not_become_total_revenue_or_margin():
    context = _context()
    for row in context["business_trend"]["periods"]:
        if row["kind"] == "quarterly":
            row["fields"]["revenue"]["concept"] = "SalesRevenueGoodsNet"
    html = _review(context)
    assert "Revenue —" in html and "Net margin —" in html
    assert "Revenue · goods sales 130.00" in html and "Operating margin 10.00%" not in html
    assert "Net income +13.00" in html


def test_realistic_dollar_amounts_and_a_loss_to_profit_change_use_signed_differences():
    def large_issuer(facts, filings):
        income = facts["NetIncomeLoss"]["units"]["USD"]
        income[2]["val"] = 1_500_000_000
        income[1]["val"] = -650_000_000
        for row in facts["Revenues"]["units"]["USD"][:3]:
            row["val"] *= 1_000_000_000

    html = _review(_context(large_issuer))
    assert "Net income 1.50B" in html and "Net income +2.15B" in html
    assert "Net margin +1.70 pp" in html


def test_no_sequential_change_across_a_missing_period_or_same_year_guess():
    context = _context()
    rows = context["business_trend"]["periods"]
    rows[:] = [row for row in rows if row["period_end"] != "2025-06-30"]
    html = _review(context)
    assert "13.00" in html and "2025-03-31" not in html and html.count("No comparable quarter") == 2


@pytest.mark.parametrize("end", ("2025-09-30", "2025-06-30", "2024-09-30"))
def test_amendment_blocks_only_the_affected_comparison(end):
    def amended(facts, filings):
        _prior_year(facts, filings)
        filings.append(_filing(end, "2026-05-01", "0000001234-26-000038", "10-Q/A"))

    html = _review(_context(_prior_year), _context(amended)["filing_inventory"])
    assert "amend" in html.lower()
    assert ("Net income +13.00" in html) == (end == "2024-09-30")
    assert ("Net income -4.00" in html) == (end == "2025-06-30")


@pytest.mark.parametrize("end", ("2025-09-30", "2025-06-30"))
def test_reused_accession_in_another_form_holds_only_the_affected_period(end):
    def conflicting_report(facts, filings):
        _prior_year(facts, filings)
        source = next(r for r in filings if r["reportDate"] == end)
        filings.append(dict(source, form="8-K", items="2.02", primaryDocument="release.htm"))

    inventory = _context(conflicting_report)["filing_inventory"]
    assert inventory["latest"]["quarterly"]["period_end"] == "2025-09-30"
    html = _review(_context(_prior_year), inventory)
    assert "Net income +13.00" not in html
    assert ("Net income -4.00" in html) == (end == "2025-06-30")
    assert ("ambiguous" in html.lower()) == (end == "2025-09-30")


def _app():
    import streamlit as st

    from src.holdings_earnings_review import render_earnings_review
    state = st.session_state
    state["hp-earnings-review"] = True
    render_earnings_review(st, state.issuers, state.snapshots, today=state.today, profile_key="local", inventories={})


def test_offline_panel_isolates_misbound_snapshot_and_does_not_claim_surprises():
    saved = _snapshot(_context())
    app = AppTest.from_function(_app, default_timeout=15)
    app.session_state["issuers"] = (OTHER, FICT)
    app.session_state["today"] = NOW.date()
    app.session_state["snapshots"] = {KEY: saved, (OTHER.ticker, OTHER.sec_cik): saved}
    app.run()
    assert not app.exception
    text = " ".join(item.value for item in (*app.caption, *app.markdown))
    assert "could not be verified" in text and text.count("Net income +13.00") == 1
    assert "pre-release" in text and "unavailable" in text


@pytest.mark.parametrize("name", ("STOCK_RESEARCH_WORKSPACE_ID", "COMMERCIAL_RESEARCH_MODE"))
def test_earnings_review_remains_private(monkeypatch, name):
    monkeypatch.setenv(name, "true")
    render_earnings_review(None, (FICT,), {}, today=NOW.date(), inventories={}, profile_key="local")
