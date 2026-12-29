"""Paired original quarters, incomplete stock coverage and conditional sales hurdles."""
from dataclasses import replace
from datetime import date
from decimal import Decimal

from streamlit.testing.v1 import AppTest

from src import holdings_dcf_progress as progress, holdings_sales_pace as pace
from src.holdings_expectations import Expectation, _direct_quarter
from src.holdings_fundamentals import quarter_sources
from src.holdings_guidance import Guidance
from src.holdings_remaining_sales import PartialYear
from test_holdings_business_review import _table, _widget
from test_holdings_candidate_history import _history, _record, _NOW, FICT, KEY


def _example(count=3, target="460", record=None):
    record = record or _record(_history)
    source = quarter_sources({KEY: record.saves[0]}, {KEY: record.saves})[KEY]
    reports = tuple(_direct_quarter(FICT, source, record.inventory, _NOW, end)[0]
                    for end in ("2025-03-31", "2025-06-30", "2025-09-30")[:count])
    year = PartialYear(reports, sum(r.figures["Revenues"] for r in reports), date(2025, 12, 31))
    filing = dict(accepted_at="2025-02-02T12:00:00Z", period_end="2024-12-31", source_url="https://example.org/base")
    case = progress.Progress("2025-05-02T00:00:00Z", filing, "2024-01-01", Decimal(400), year,
                             Decimal(target), (.15,), .1, .08, .03, 1000.)
    return case, FICT, source, record.inventory, _NOW


def test_pace_distinguishes_catching_up_from_ahead_and_holds_a_repeating_fraction_tie():
    args = _example()
    result = pace.compare(*args)
    assert [p.gap for p in result.pairs] == [-15, -10, 5]
    assert (result.previous, result.status, result.trend) == (300, "Ahead", "Gained ground")
    assert result.prior_progress == 75 and round(result.growth, 2) == Decimal("16.67")
    case, *rest = _example(2)
    assert pace.compare(case, *rest).status == "Behind"
    assert pace.compare(replace(case, base=Decimal(300), target=Decimal(330)), *rest).status == "On pace"
    assert pace.compare(replace(case, base_start="2024-01-02"), *rest) is None
    assert pace.compare(replace(case, base=Decimal(190)), *rest) is None
    assert pace.compare(replace(case, filing=dict(case.filing, accepted_at="2024-06-10T00:00:00Z")), *rest) is None


def test_incomplete_or_conflicting_prior_sales_are_unknown_even_when_recent_quarters_match():
    missing = _record(lambda facts, filings: _history(facts, filings, skip=True))
    assert pace.compare(*_example(record=missing)) is None

    def correction(facts, filings):
        _history(facts, filings)
        next(r for r in facts["Revenues"]["units"]["USD"] if r["end"] == "2024-03-31")["val"] = 102

    full = _record(_history)
    disputed = replace(full, saves=full.saves + _record(correction).saves)
    assert pace.compare(*_example(record=disputed)) is None


def _panel():
    import streamlit as st
    from src.holdings_dcf_progress import render_progress

    case, issuer, source, checked, now = st.session_state.data
    key = issuer.ticker, issuer.sec_cik
    context = dict(issuers={key: issuer}, inventories={key: checked}, now=now, checks={})
    render_progress(st, {key: case}, key, {key: (source,)}, st.session_state.root, "rev", context, profile=True)


def test_next_range_carries_prior_shortfall_and_weight_denominator_includes_untested_names(tmp_path, monkeypatch):
    monkeypatch.setattr(progress, "progress", lambda case, *_: (case, ""))
    values = {KEY[0]: Decimal(3), "UNTESTED": Decimal(1)}
    monkeypatch.setattr(pace, "_prices", lambda *_: (values, "2025-08-04"))
    args = (*KEY, "2025-07-01", "2025-09-30", "Revenues")
    lock = Expectation(*args, "125", "2025-08-03T00:00:00Z", low_usd="119", high_usd="127",
                       review_when="Below", review_usd="120")
    guide = Guidance(*args, "2025-08-01", "118", "120", False, "Synthetic range.",
                     "https://example.org/guidance", "2025-08-02T12:00:00Z")
    monkeypatch.setattr(pace.forecasts, "expectations", lambda _: ((lock,), None))
    monkeypatch.setattr(pace.guidance, "saved_guidance", lambda _: ((guide,), None))
    app = AppTest.from_function(_panel, default_timeout=12)
    app.session_state.data = _example(2)
    app.session_state.root = tmp_path
    app.run()
    _widget(app.checkbox, "Compare sales pace with the same point last year").check().run()
    assert _table(app, "Sales against last year’s timing")[0][-3:] == ["−$10.00", "Behind", "Gained ground"]
    assert _table(app, "Which quarters changed the gap?")[1][-2:] == ["+$5.00", "−$10.00"]
    weights = _table(app, "Stock exposure by sales pace")
    assert weights[0][-1] == "75.00%" and weights[-1][1:] == ["UNTESTED", "25.00%"]
    rows = _table(app, "Next-quarter sales pace test")
    assert [row[-2:] for row in rows] == [["Meets", "No"], ["Part", "Yes"], ["None", "Yes"]]
    assert any("$125.00" in text.value and "Sales needed" in text.value for text in app.text)
    values.clear()
    app.session_state.data = _example()
    app.run()
    assert _table(app, "Sales against last year’s timing")[0][-2] == "Ahead"
    assert not _table(app, "Stock exposure by sales pace") and not _table(app, "Next-quarter sales pace test")
    assert any("No fourth-quarter" in note.value for note in app.caption)
