"""Synthetic quarterly estimates. Each margin comes from one dated sales and income pair."""
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from src import holdings_expectations as review
from src.online_research_context_store import _snapshot
from test_holdings_earnings_review import _retained
from test_holdings_estimate_accuracy import FIRST, FUTURE, SECOND, _seed, _summary
from test_holdings_expectations import ENTRY, _open, _path, _text
from test_holdings_fundamentals import FICT, KEY, NOW, _context


TITLE = "Revenue and margin effects on past income estimates"


def _pair(entry, sales, income):
    return [replace(entry, basis="Revenues", usd=sales), replace(entry, usd=income)]


def _draft(tmp_path, monkeypatch, rows):
    _seed(tmp_path, monkeypatch, rows)
    context = _context()
    saved = _snapshot(context)
    app = _open(tmp_path, NOW.date(), {KEY: saved})
    app.session_state["inventories"] = {KEY: context["filing_inventory"]}
    app.date_input[0].set_value(date.fromisoformat(FUTURE.start))
    app.date_input[1].set_value(date.fromisoformat(FUTURE.end)).run()
    assert not app.exception
    return app, saved


def test_two_margin_shortfalls_prompt_a_check_and_a_changed_revenue_source_blocks_submission(tmp_path, monkeypatch):
    rows = [*_pair(FIRST, "100", "-10"), *_pair(SECOND, "100", "10"), *_pair(ENTRY, "100", "20")]
    app, saved = _draft(tmp_path, monkeypatch, rows)
    original = _path(tmp_path).read_bytes()
    assert _summary(app, TITLE) == [
        [ENTRY.end, "Revenue", "20.00%", "10.00%", "+$6.00", "−$13.00", "−$7.00"],
        [SECOND.end, "Revenue", "10.00%", "0.00%", "+$2.00", "−$12.00", "−$10.00"],
        [FIRST.end, "Revenue", "−10.00%", "−12.00%", "$0.00", "−$2.00", "−$2.00"],
    ]
    assert "Margin accounted for the larger shortfall in both" in _text(app)
    assert not app.text_input[0].value
    other = _context()
    period = next(p for p in other["business_trend"]["periods"] if p["period_end"] == ENTRY.end)
    period["fields"]["revenue"]["value"] = 140
    app.session_state["snapshots"] = {KEY: _retained(saved, other)}
    app.text_input[0].set_value("19")
    app.button[0].click().run()
    assert not app.exception and _path(tmp_path).read_bytes() == original
    assert "Recent estimate results changed" in _text(app) and app.text_input[0].value == "19"
    assert "too high" in _text(app) and "larger shortfall" not in _text(app)
    assert _summary(app, TITLE)[0][-1] == "—" and "2 of 3" in _text(app)


@pytest.mark.parametrize("change", ["timing", "definition", "missing", "zero", "issuer", "different_start"])
def test_one_bad_pair_interrupts_the_pattern_without_hiding_other_rows(change):
    context = _context()
    sales, income = _pair(ENTRY, "100", "20")
    if change == "timing":
        sales = replace(sales, saved_at="2025-07-03T00:00:00Z")
    if change == "definition":
        sales = replace(sales, basis="RevenueFromContractWithCustomerExcludingAssessedTax")
    if change == "zero":
        sales = replace(sales, usd="0")
    if change == "issuer":
        sales = replace(sales, sec_cik="0000000002")
    if change == "different_start":
        sales = replace(sales, start="2025-07-02")
    quarter, _ = review._direct_quarter(FICT, _snapshot(context), context["filing_inventory"], NOW, ENTRY.end)
    assert review._income_pair(income, [] if change == "missing" else [sales], quarter, NOW) is None


def test_revenue_can_dominate_even_at_a_loss_and_ties_are_neutral():
    def effect(sales, income, actual_sales, actual_income):
        estimates = _pair(ENTRY, sales, income)
        figures = tuple(review.MatchedEstimate(e, Decimal(a))
                        for e, a in zip(estimates, (actual_sales, actual_income), strict=True))
        return review.ExpectationReview(ENTRY.end, figures=figures).income_bridge()

    assert effect("50", "-10", "100", "-21").larger_effect() == "Revenue"
    assert effect("50", "10", "100", "30").larger_effect() is None
    assert effect("50", "10", "100", "10").larger_effect() is None
    assert effect("100", "20", "130", "13").larger_effect() == "Margin"


def test_unsaved_income_at_earlier_margins_is_rechecked_when_only_a_historical_result_changes(tmp_path, monkeypatch):
    sales = replace(FUTURE, basis="Revenues", usd="150", saved_at="2026-10-29T20:00:00+00:00")
    _seed(tmp_path, monkeypatch, [sales])
    original = _path(tmp_path).read_bytes()
    context = _context()
    saved = _snapshot(context)
    app = _open(tmp_path, NOW.date(), {KEY: saved})
    app.session_state["inventories"] = {KEY: context["filing_inventory"]}
    choice = next(w for w in app.selectbox if w.label == "Fiscal dates")
    choice.select(choice.options[1]).run()
    app.text_input[0].set_value("30")
    title = "Income at previously reported margins"

    def preview():
        next(b for b in app.button if b.label == "Preview before locking").click().run()
        assert not app.exception and _path(tmp_path).read_bytes() == original
        return _summary(app, title)

    assert preview() == [
        [ENTRY.end, "10.00%", "+10.00 pp", "$15.00", "+$15.00"],
        [SECOND.end, "0.00%", "+20.00 pp", "$0.00", "+$30.00"],
        [FIRST.end, "−12.00%", "+32.00 pp", "−$18.00", "+$48.00"],
    ]
    assert "above all 3" in _text(app) and "000000123425000003/report.htm" in _text(app)
    other = _context()
    other["business_trend"]["reported_earnings"]["quarterly:" + SECOND.end]["fields"]["net_income"]["value"] = 10
    app.session_state["snapshots"] = {KEY: _retained(saved, other)}
    app.button[0].click().run()
    assert not app.exception and "Margin evidence changed" in _text(app)
    assert app.text_input[0].value == "30" and _path(tmp_path).read_bytes() == original
    assert [r[0] for r in preview()] == [ENTRY.end, FIRST.end]
    assert "2 of 3" in _text(app)
    app.session_state["incomplete"] = {KEY}
    assert not preview()
    app.session_state["incomplete"] = set()
    assert len(preview()) == 2
    app.button[0].click().run()
    assert not app.exception and app.success
    entries = review.expectations(tmp_path)[0]
    assert entries[0] == sales and len(entries) == 2 and entries[1].usd == "30"


def test_prior_margins_exclude_later_filings_other_definitions_and_a_different_issuer():
    context = _context()
    sales, income = _pair(FUTURE, "150", "30")
    income = replace(income, saved_at=NOW.isoformat())
    sales = replace(sales, saved_at="2025-11-01T12:00:00Z")  # Exact acceptance of the third report.

    def eligible(revenue, profit):
        return review._margin_history(FICT, [revenue, profit], _snapshot(context), context["filing_inventory"], NOW)[0]

    assert [r.end for r in eligible(sales, income)] == [SECOND.end, FIRST.end]
    assert not eligible(sales, replace(income, basis="ProfitLoss"))
    assert not eligible(replace(sales, sec_cik="0000000002"), income)
    assert not eligible(replace(sales, usd="0"), income)


def test_sales_draft_at_an_exact_prior_margin_has_no_spurious_outside_range_prompt(tmp_path, monkeypatch):
    income = replace(FUTURE, usd="15", saved_at="2026-10-29T20:00:00+00:00")
    _seed(tmp_path, monkeypatch, [income])
    context = _context()
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(context)})
    app.session_state["inventories"] = {KEY: context["filing_inventory"]}
    choice = next(w for w in app.selectbox if w.label == "Fiscal dates")
    choice.select(choice.options[1]).run()
    next(w for w in app.selectbox if w.label == "US GAAP figure").select("Revenues").run()
    app.text_input[0].set_value("150")
    next(b for b in app.button if b.label == "Preview before locking").click().run()
    rows = _summary(app, "Income at previously reported margins")
    assert not app.exception and rows[0] == [ENTRY.end, "10.00%", "0.00 pp", "$15.00", "$0.00"]
    assert "above all" not in _text(app) and "below all" not in _text(app)
