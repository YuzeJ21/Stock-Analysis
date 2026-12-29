"""Sales-to-cash conversion is independent of a personal forecast or a stock price."""
from dataclasses import replace
from fractions import Fraction

from src import holdings_incremental_cash as conversion
from test_holdings_reinvestment import (
    KEY, FICT, QuarterSources, _context, _inspection, _inspection_key, _NOW, _open, _research,
    _shared_filing_setup, _table, _widget, compare, portfolio as portfolio,
)


def _figures(*amounts):
    return conversion.Figures(*map(Fraction, amounts))


def test_cash_change_reconciles_even_if_sales_fall_or_operating_profit_is_withheld():
    old = _figures(120, -5, 10, 6)
    new = _figures(150, 20, 30, 7)
    case = conversion.Growth(old, new)
    assert case.cash == 19 and case.state == conversion.STATES[1]
    assert [effect for _, effect in case.contributions()] == [Fraction("-1.25"), Fraction("26.25"), -5, -1]
    assert case.ratio(case.cash) == "+63.33%"
    below = replace(case, current=_figures(150, 20, 3, 10))
    assert below.state == conversion.STATES[0] and below.shortfall == 12
    for sales in (90, 120, 150):
        for profit in (None, 0, -15):
            changed = replace(case, current=replace(new, sales=Fraction(sales), profit=profit))
            assert sum(n for _, n in changed.contributions()) == changed.cash
            assert len(tuple(changed.contributions())) == (2 if profit is None else 4)
            assert changed.ratio(changed.cash) == ("—" if sales <= 120 else "+63.33%")


def test_saved_conflicts_hold_only_the_affected_annual_comparison():
    source, inv = _research(KEY, _context(), _NOW.isoformat())
    check = dict(filing_success_at=_NOW.isoformat(), filing_status="checked")
    for tag in ("Revenues", "OperatingIncomeLoss"):
        def change(facts, filings):
            rows = facts[tag]["units"]["USD"]
            next(r for r in rows if r["end"] == "2024-12-31" and r["form"] == "10-K")["val"] += 1

        other, _ = _research(KEY, _context(change), _NOW.isoformat())
        pair, issue = compare({}, FICT, QuarterSources(source, (other,)), inv, check, "Checked", "test", _NOW)
        assert not issue and pair.current.cash-pair.prior.cash == 19
        result = conversion.compare(pair.prior, pair.current, pair.growth_conflicts)
        if tag == "Revenues":
            assert result is None
        else:
            assert result.cash == 19 and result.profit is None


def test_business_review_uses_checked_annual_inputs_and_keeps_incomplete_positions(tmp_path, portfolio, monkeypatch):
    profile, _, key, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    records[key] = _research(key, _context(), stamp)
    inventory = records[key][1]
    app = _open(tmp_path)
    app.button(key="hp-daily-business").click().run()
    _widget(app.checkbox, "Compare annual cash and reinvestment").check().run()
    _widget(app.checkbox, conversion.OPEN).check().run()
    assert _table(app, conversion.TITLE)[0] == [
        "FICT", "2025-12-31", "+$30.00", "+$25.00", "+$19.00", "+83.33%", "+63.33%"]
    assert _table(app, conversion.WEIGHTS)[-1] == ["Unmeasured", "MOCK, SAMP, TEST", "—"]
    assert _table(app, conversion.DETAIL)[-1][-1] == "+63.33%"
    state, version = _inspection_key(FICT, "annual", inventory["packet_digest"], profile.revision)
    evidence = replace(_inspection(inventory), conflicted_prior_totals=frozenset({"Revenues"}))
    app.session_state[state] = version, evidence
    app.run()
    assert not _table(app, conversion.DETAIL)
    assert _table(app, conversion.TITLE)[0][2:] == ["—"]*5
    assert _table(app, "Annual cash allocation across holdings")[0][4] == "19.00"
