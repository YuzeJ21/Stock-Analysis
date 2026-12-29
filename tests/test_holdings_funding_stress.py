"""Only reviewed links select companies. Price gaps must not erase cash evidence."""
from dataclasses import replace
from decimal import Decimal

from src.holdings_funding_stress import _stress
from src.holdings_reinvestment import Year
from test_holdings_business_review import _table, _widget
from test_holdings_fundamentals import _context
from test_holdings_profile import _path
from test_holdings_review_ui import _open, portfolio as portfolio
from test_holdings_watchlist_fit import _research, _shared_filing_setup


def test_funding_cutoff_uses_full_precision_and_no_growth_on_nonpositive_cash():
    year = Year(None, Decimal(3), Decimal(2), None, "")
    assert _stress(year, year.spending, Decimal("33.33")).after == Decimal("0.0001")
    assert _stress(year, year.spending, Decimal("33.34")).after < 0
    assert _stress(year, Decimal(4), 0).cushion is None
    assert _stress(year, Decimal(0), 100).after == 0
    assert _stress(year, None, 0) is None
    for base in (0, -1):
        assert _stress(replace(year, operations=Decimal(base)), year.spending, 20) is None


def test_daily_stresses_linked_plans_without_rescaling_or_reusing_revised_annual_evidence(
        tmp_path, portfolio, monkeypatch):
    profile, saved, first, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="checked")
    second = profile.positions[1].identity
    original = _path(tmp_path).read_bytes()
    for check in portfolio[1].values():
        check.update(last_split=None)

    def spending(amount):
        def update(facts, filings):
            facts["PaymentsToAcquirePropertyPlantAndEquipment"]["units"]["USD"][-1]["val"] = amount
        return _research(second, _context(update), stamp)

    records[first] = _research(first, _context(), stamp)
    records[second] = spending(24)
    app = _open(tmp_path)
    app.button(key="hp-daily-business").click().run()
    _widget(app.checkbox, "Compare annual cash and reinvestment").check().run()
    _widget(app.checkbox, "Stress spending across holdings").check().run()
    cash, exposure = "Annual funding stress", "Stock exposure to funding shortfalls"
    decline = "Common operating cash decline (%)"
    assert not _table(app, cash)
    _widget(app.number_input, decline).set_value(20.).run()
    assert _table(app, cash)[1][-2:] == ["$0.00", "20.00%"]
    assert _table(app, exposure)[-1][1:] == ["SAMP, TEST", "72.84%"]
    _widget(app.multiselect, "Focus on a shared business assumption").set_value([g.saved_at for g in saved[0]]).run()
    assert not _table(app, cash)
    review = "I reviewed the business links and current disclosures"
    _widget(app.checkbox, review).check().run()
    assert _widget(app.number_input, decline).value is None
    _widget(app.number_input, decline).set_value(30.).run()
    assert len(_table(app, cash)) == 2 and _table(app, cash)[1][-2] == "−$3.00"
    assert _table(app, exposure)[0][1:] == ["FICT, MOCK", "27.16%"]
    assert _table(app, exposure)[-2][1:] == ["MOCK", "18.58%"]
    assert any("MOCK · Break-even decline 20.00%" in w.value for w in app.text)
    _widget(app.checkbox, "Enter my own annual spending plans").check().run()
    _widget(app.number_input, "FICT · Planned PP&E (USD)").set_value(31.).run()
    assert _table(app, exposure)[3][1] == "FICT" and _table(app, exposure)[-1][1] == "MOCK"
    assert _table(app, exposure)[-2][2] == "0.00%"
    portfolio[1][profile.positions[-1].identity]["price_status"] = "stale"
    app.run()
    assert not _table(app, exposure) and _table(app, cash)[0][-1] == "Already short"
    records[second] = spending(25)
    app.run()
    assert not _table(app, cash) and not _widget(app.checkbox, review).value
    assert _path(tmp_path).read_bytes() == original
