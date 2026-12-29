"""Fictional predictions made before a filing and reviewed independently of the owner's decision."""
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from src import holdings_portfolio_tests as journal
from src.holdings_explanation_ranges import Predictions
from src.holdings_thesis_filings import FiledTest
from test_holdings_business_review import _table, _widget
from test_holdings_expectations import BEFORE, ENTRY
from test_holdings_fundamentals import KEY, _context
from test_holdings_review_ui import _NOW, _open, portfolio as portfolio
from test_holdings_watchlist_fit import _linked_quarters, _research, _shared_filing_setup


def test_precommit_two_ranges_resets_confirmation_and_preserves_unknown(tmp_path, portfolio, monkeypatch):
    profile, _, key, records, _ = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    monkeypatch.setattr(journal, "_now", lambda: _NOW)
    monkeypatch.setattr(journal, "list_research_contexts", lambda **kw: [records[key][0]])
    app = _open(tmp_path)
    app.button(key="hp-daily-business").click().run()
    _widget(app.checkbox, "Investigate a change in performance").check().run()
    _widget(app.checkbox, "Set a test for a future quarter").check().run()
    _widget(app.text_input, "My explanation for the change").input("Volume growth is accelerating.")
    _widget(app.text_input, "Another possible explanation").input("Temporary contract timing.")
    _widget(app.date_input, "Test quarter starts").set_value(date(2027, 1, 1))
    _widget(app.date_input, "Test quarter ends").set_value(date(2027, 3, 31)).run()
    _widget(app.selectbox, "What would challenge my explanation for FICT?").select("Revenue falls YoY.").run()
    _widget(app.checkbox, "Give each explanation a predicted range").check().run()
    assert not any(w.label == "Save investigation" for w in app.button)
    for field, v in (("Original low", "120"), ("Original high", "150"),
                     ("Alternative low", "105"), ("Alternative high", "120")):
        _widget(app.text_input, "FICT · "+field).input(v)
    app.run()
    assert any("Both explanations fit at 120." in c.value for c in app.caption)
    _widget(app.date_input, "Revisit this explanation on (ET)").set_value(date(2027, 5, 6)).run()
    _widget(app.checkbox, "I reviewed these filings, explanations and tests").check().run()
    _widget(app.text_input, "FICT · Alternative high").input("119").run()
    assert _widget(app.button, "Save investigation").disabled
    _widget(app.checkbox, "I reviewed these filings, explanations and tests").check().run()
    _widget(app.button, "Save investigation").click().run()
    row, = _table(app, "Competing explanations")
    assert row[2:4] == ["120 to 150", "105 to 119"] and row[-1].startswith("Unknown")
    plan, = journal.load_tests(tmp_path, profile, _NOW)[0].values()
    assert plan.predictions == (Predictions("Revenues", "120", "150", "105", "119"),)


def test_daily_reopens_competing_growth_cases_and_changed_definition_stays_unknown(tmp_path, portfolio, monkeypatch):
    profile, _, key, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    link = journal.Link(*key, "Company under review", "Revenue falls YoY.", ENTRY.start, ENTRY.end)
    pair = Predictions("Revenues", "105", "115", "125", "135")
    plan = journal.RangeInvestigation("Limited demand.", "Stronger distribution.", (link,), "2025-11-05",
                                      "a"*64, BEFORE.isoformat(), ("Earlier observation.",), (pair,))
    monkeypatch.setattr(journal, "_now", lambda: BEFORE)
    journal._append(tmp_path, profile.revision, None, lambda fd, now: (plan, plan))
    monkeypatch.setattr(journal, "_now", lambda: _NOW)
    monkeypatch.setattr(journal, "list_research_contexts", lambda **kw: [records[key][0]])
    app = _open(tmp_path)
    _widget(app.button, "Review FICT portfolio test · 2025-11-05 ET").click().run()
    assert _table(app, "Competing explanations")[0][-1] == "Alternative only"
    assert _table(app, "Portfolio thesis tests")[0][-2:] == ["Opposite direction", "Open"]
    assert _widget(app.radio, "My judgment").value is None
    _widget(app.radio, "My judgment").set_value("Still uncertain").run()
    _widget(app.text_input, "Which evidence changed or preserved my view?").input("The level fits distribution.")
    _widget(app.text_input, "What should I check in the next estimate?").input("Check distributor inventory.")
    app.run()
    _widget(app.checkbox, "I reviewed the filing and this judgment").check().run()
    _widget(app.button, "Save my judgment").click().run()
    assert _table(app, "Portfolio thesis tests")[0][-1] == "Reviewed"
    saved, = journal.load_tests(tmp_path, profile, _NOW)[1].values()
    assert "Range fit · Alternative only" in saved.reading

    def other_definition(facts, filings):
        _linked_quarters(facts, filings)
        facts["SalesRevenueNet"] = facts.pop("Revenues")

    records[key] = _research(key, _context(other_definition), stamp)
    app.run()
    assert _table(app, "Competing explanations")[0][-1] == "Unknown · definition changed"
    assert _table(app, "Portfolio thesis tests")[0][-1] == "Evidence changed"
    assert journal.load_tests(tmp_path, profile, _NOW)[1][journal.reference(plan), key] == saved


def test_inclusive_bands_exact_margin_and_signed_income():
    link = journal.Link(*KEY, "Company under review", "Operating margin falls YoY.", ENTRY.start, ENTRY.end)
    pair = Predictions("Revenues", "-5", "3", "3", "6")
    report = FiledTest("operating margin", False, Decimal(1), Decimal(3), (), "")
    assert pair.assess(link, report)[1] == "Both"
    assert pair.assess(link, replace(report, after=Decimal("2.999999"))) == ("Just below 3.0000%", "Original only")
    assert pair.assess(link, replace(report, after=Decimal("6.01")))[1] == "Neither"
    loss = replace(report, subject="net income", after=Decimal("-2"), revenue_basis="")
    net = replace(link, test="Net income rises YoY.")
    assert replace(pair, basis="NetIncomeLoss").assess(net, loss)[1] == "Original only"
    with pytest.raises(ValueError):
        pair.validate(replace(link, test="Revenue rises YoY."))
    with pytest.raises(ValueError):
        replace(pair, other_low="-5", other_high="3.00")
    with pytest.raises(ValueError):
        replace(pair, low="NaN")
