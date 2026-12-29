"""Distinct expectation windows and two private range decisions on synthetic filings."""
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

from src import holdings_expectations as forecasts
from src.holdings_range_pairs import _summary, distinct, paired
from test_holdings_business_review import _table, _widget
from test_holdings_expectations import ENTRY
from test_holdings_review_ui import _open, _section, portfolio as portfolio
from test_holdings_shared_confidence import _shared


def test_joint_misses_keep_denominators_separate_and_do_not_cherry_pick_overlapping_reports():
    periods = {}

    def add(name, start, end, amount, *, timing="Before", rule="Below"):
        cik = {"AAA": "0000001234", "BBB": "0000005678"}[name]
        e = replace(ENTRY, ticker=name, sec_cik=cik, start=start, end=end, low_usd="5", high_usd="15",
                    review_when=rule, review_usd="0" if rule else "", range_confidence="60")
        q = forecasts.ReportedQuarter((name, cik), SimpleNamespace(start=start, end=end),
                                     datetime(2026, 6, 1, tzinfo=timezone.utc),
                                     {e.basis: Decimal(amount)}) if amount is not None else None
        periods.setdefault((name, cik, e.basis, timing), []).append((e, q))

    for start, end, a, b in (("2025-07-01", "2025-09-30", None, 0),
                             ("2025-08-01", "2025-10-31", 0, 0),
                             ("2025-10-01", "2025-12-31", 0, 1),
                             ("2026-01-01", "2026-03-31", 19, 2)):
        add("AAA", start, end, a)
        add("BBB", start, end, b, rule="" if a == 19 else "Below")
    add("AAA", "2026-04-01", "2026-06-30", None, timing="During")
    add("BBB", "2026-04-01", "2026-06-30", None)
    all_cases, = paired(periods, lambda key: True).values()
    cases = distinct(all_cases[::-1])
    assert len(all_cases) == 4 and _summary(cases) == ("2 of 3", 1, 0, 1, 0, 0, 1)
    assert [c.expected for c in cases] == [None, (0, 40), (0, 40)]
    stale, = paired(periods, lambda key: key[0] != "AAA").values()
    assert _summary(distinct(stale)) == ("0 of 3", 0, 0, 0, 0, 0, 0)


def test_from_financials_recheck_both_filings_and_open_a_single_original_forecast(tmp_path, portfolio, monkeypatch):
    _, ids = _shared(tmp_path, portfolio, monkeypatch)
    before = forecasts.expectations(tmp_path)
    app = _open(tmp_path)
    _section(app, "Financials")

    def run():
        app.session_state["hp-expectations"] = True
        app.run()
        assert not app.exception

    run()
    _widget(app.checkbox, "Which companies did I misjudge together?").check()
    run()
    title = "Forecast errors in the same reporting period"
    assert _table(app, title)[0][1:] == ["1 of 1", "0", "0", "0", "1", "0", "0"]
    assert _table(app, "Paired forecast record")[0][2:5] == ["Inside", "Above", "One miss"]
    assert any("0.00 to 0.10 · Observed · 0" in x.value for x in app.text)
    portfolio[1][ids[1]]["filing_comparison_incomplete"] = True
    run()
    assert _table(app, title)[0][1] == "0 of 1"
    assert not any("Expected number with two misses" in x.value for x in app.text)
    _widget(app.button, "Open FICT expectation · 2025-09-30").click()
    run()
    assert _widget(app.selectbox, "Saved expectations").value == "FICT · 2025-09-30"
    assert forecasts.expectations(tmp_path) == before
