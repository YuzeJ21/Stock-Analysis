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
RANGES = "Income across my sales range at earlier margins"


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


def test_income_scenarios_use_the_exact_reported_margin_before_rounding_and_include_offsets():
    def scenarios(sales, income, actual_sales, actual_income):
        a, b = _pair(ENTRY, sales, income)
        b = replace(b, low_usd="9.50", high_usd="10.50", review_when="Above", review_usd="10.50")
        figures = review.MatchedEstimate(a, Decimal(actual_sales)), review.MatchedEstimate(b, Decimal(actual_income))
        bridge = review.ExpectationReview(ENTRY.end, figures=figures).income_bridge()
        return bridge.income_cases()

    # Either change alone would leave the range, in opposite directions. The filing hits the point.
    assert scenarios("100", "10", "125", "10") == (
        "$12.50 · Above · Met", "$8.00 · Below · Not met", "$10.00 · Inside · Not met")
    # A display tie is still a miss. An exact endpoint is inside and does not satisfy a strict rule.
    assert scenarios("100", "10", "105.01", "12")[0] == "≈$10.50 · Above · Met"
    assert scenarios("100", "10", "105", "12")[0] == "$10.50 · Inside · Not met"
    assert scenarios("100", "10", "100", "-5")[-2:] == ("−$5.00 · Below · Not met",) * 2


def test_income_scenarios_never_join_different_issuers_or_periods():
    sales, income = _pair(ENTRY, "100", "10")
    for change in (dict(ticker="OTHER"), dict(sec_cik="0000001111"), dict(start="2025-07-02")):
        pair = (review.MatchedEstimate(replace(sales, **change), Decimal(125)),
                review.MatchedEstimate(income, Decimal(10)))
        assert review.ExpectationReview(ENTRY.end, figures=pair).income_bridge() is None


def test_recent_income_scenarios_keep_unpaired_quarters_out_of_the_draft(tmp_path, monkeypatch):
    sales, income = _pair(ENTRY, "140", "10")
    income = replace(income, low_usd="8", high_usd="11")
    app, _ = _draft(tmp_path, monkeypatch, [replace(SECOND, low_usd="-1", high_usd="1"), sales, income])
    rows = _summary(app, "Income tests at reported sales or margin")
    assert len(rows) == 1 and ENTRY.end in rows[0][0]
    assert rows[0][-3:] == ["≈$9.29 · Inside · No rule", "$14.00 · Above · No rule", "$13.00 · Above · No rule"]
    assert not app.text_input[0].value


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


def test_income_range_overlap_uses_both_endpoints_and_tests_unflagged_misses_between_them():
    from types import SimpleNamespace

    revenue, income = _pair(FUTURE, "150", "15")
    revenue = replace(revenue, low_usd="100", high_usd="200")
    income = replace(income, low_usd="12", high_usd="20", review_when="Below", review_usd="11")

    def case(profit, sales="100", target=income, source=revenue):
        period = SimpleNamespace(end=ENTRY.end, sales=Decimal(sales), income=Decimal(profit))
        return review._margin_range_cases(source, target, (period,))

    # The lower endpoint triggers review, but 11 is a miss and does not trigger it.
    assert case("10") == [(ENTRY.end, "$10.00", "$20.00", "Some", "Below")]
    assert case("10", target=replace(income, review_usd="12"))[0][-1] == "None"
    assert case("20")[0][-2:] == ("One endpoint", "Above")
    assert case("20.00001")[0][-2:] == ("None", "Above")
    assert case("0")[0][-2:] == ("None", "None")
    assert case("-0.001")[0][1:3] == ("Loss under $0.01", "Loss under $0.01")
    loss = replace(income, usd="-15", low_usd="-18", high_usd="-12", review_when="Above", review_usd="-11")
    assert case("-10", target=loss) == [(ENTRY.end, "−$10.00", "−$20.00", "Some", "Both sides")]
    assert case("-10", target=replace(loss, review_usd="-12"))[0][-1] == "Below"
    wide = replace(income, low_usd="0", high_usd="100", review_when="", review_usd="")
    assert case("0", target=wide) == [(ENTRY.end, "$0.00", "$0.00", "All")]
    assert not case("10", source=replace(revenue, low_usd="0"))
    assert not case("10", target=replace(income, low_usd="", high_usd=""))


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
    assert not _summary(app, RANGES)


def test_draft_sales_range_compares_locked_income_and_rechecks_the_range_before_saving(tmp_path, monkeypatch):
    from datetime import datetime
    from test_holdings_expectations import _held

    income = replace(FUTURE, usd="15", low_usd="12", high_usd="20", review_when="Below", review_usd="11",
                     saved_at="2026-10-29T20:00:00+00:00")
    _held(tmp_path)
    monkeypatch.setattr(review, "_now", lambda: datetime.fromisoformat(income.saved_at))
    review._save(tmp_path, (KEY,), None, KEY, income.start, income.end, income.basis, income.usd,
                 low_usd=income.low_usd, high_usd=income.high_usd, review_when=income.review_when,
                 review_usd=income.review_usd)
    monkeypatch.setattr(review, "_now", lambda: NOW)
    assert review.expectations(tmp_path)[0][0] == income
    original = _path(tmp_path).read_bytes()
    context = _context()
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(context)})
    app.session_state["inventories"] = {KEY: context["filing_inventory"]}
    dates = next(w for w in app.selectbox if w.label == "Fiscal dates")
    dates.select(dates.options[1]).run()
    next(w for w in app.selectbox if w.label == "US GAAP figure").select("Revenues").run()
    app.text_input[0].set_value("150")
    next(w for w in app.text_input if w.label == "Lowest expected USD").set_value("100")
    next(w for w in app.text_input if w.label == "Highest expected USD").set_value("200")

    def preview():
        next(b for b in app.button if b.label == "Preview before locking").click().run()
        assert not app.exception and _path(tmp_path).read_bytes() == original
        return _summary(app, RANGES)

    assert preview() == [
        [ENTRY.end, "$10.00", "$20.00", "Some", "Below"],
        [SECOND.end, "$0.00", "$0.00", "None", "None"],
        [FIRST.end, "−$12.00", "−$24.00", "None", "None"]]
    next(w for w in app.text_input if w.label == "Lowest expected USD").set_value("120")
    app.button[0].click().run()
    assert not app.exception and _path(tmp_path).read_bytes() == original
    assert "preview no longer matches" in _text(app)
    assert preview()[0][1:] == ["$12.00", "$20.00", "All", "None"]
    app.session_state["incomplete"] = {KEY}
    assert not preview()
