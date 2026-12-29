"""Reconcile cumulative cash with all original 10-Qs, even beyond the four visible quarters."""
from dataclasses import replace
from fractions import Fraction

from src import holdings_incremental_cash as growth, holdings_interim_growth as interim
from src.holdings_fundamentals import QuarterSources
from test_holdings_interim_cash import _cumulative, _after_close, _research, _context, _NOW, KEY, _company, FICT, compare
from test_holdings_reinvestment import _open, _table, _widget, _shared_filing_setup, portfolio as portfolio
from test_online_filing_context import _filing


def _complete(facts, filings, *, missing=False, revised=None):
    _after_close(facts, filings)
    _cumulative(facts, filings)
    facts["Revenues"]["units"]["USD"][-1]["val"] = 300
    for i, day in enumerate(("03-31", "06-30", "09-30"), 1):
        if missing and i == 2:
            continue
        accession = f"0000001234-24-00000{i}"
        when = f"2024-0{3*i+1}-29" if i < 3 else "2024-11-01"
        if i < 3:
            filings.append(_filing(f"2024-{day}", when, accession, "10-Q"))
        for tag, value in (("Revenues", 100), ("OperatingIncomeLoss", 10)):
            if i == 3 and tag == "Revenues":
                continue
            rows = facts[tag]["units"]["USD"]
            rows.append(dict(rows[2], start=f"2024-0{3*i-2}-01", end=f"2024-{day}", val=value+int(i == 1 and tag == revised),
                             fy=2024, filed=when, accn=accession))


def _sample(**changes):
    source, inv = _research(KEY, _context(lambda f, i: _complete(f, i, **changes)), _NOW.isoformat())
    check = dict(filing_status="checked", filing_success_at=_NOW.isoformat())
    company = _company(FICT, source, inv, check, "Checked", (), (), _NOW)
    new, old = compare(company, source, inv, _NOW)
    context = dict(inventories={KEY: inv}, issuers={KEY: FICT}, snapshots={KEY: source}, now=_NOW, incomplete=set())
    return new, old, context


def test_disputed_or_uncovered_quarters_never_supply_matching_sales():
    new, old, context = _sample()
    assert new and old
    case, receipts = interim.compare(KEY, new, old, context)
    assert len(receipts) == 6 and case.sales == 50 and case.profit == 5 and case.cash == -5
    assert case.shortfall == 15 and case.ratio(case.cash) == "−10.00%"
    shifted = replace(new, period=replace(new.period, start="2025-01-02"))
    assert not interim.compare(KEY, shifted, old, context)
    assert not interim.compare(KEY, *_sample(missing=True))
    for tag in ("Revenues", "OperatingIncomeLoss"):
        changed = _sample(revised=tag)[2]["snapshots"][KEY]
        copies = QuarterSources(context["snapshots"][KEY], (changed,))
        result = interim.compare(KEY, new, old, dict(context, snapshots={KEY: copies}))
        if tag == "Revenues":
            assert result is None
        else:
            assert result[0].profit is None and result[0].cash == -5
    assert not interim.compare(KEY, new, old, dict(context, incomplete={KEY}))


def test_business_review_traces_six_quarters_and_retires_the_result_on_a_gap(tmp_path, portfolio, monkeypatch):
    _, _, key, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    records[key] = _research(key, _context(_complete), stamp)
    app = _open(tmp_path)
    app.button(key="hp-daily-business").click().run()
    _widget(app.checkbox, "How much operating cash went to investment?").check().run()
    _widget(app.checkbox, interim.OPEN).check().run()
    assert _table(app, growth.TITLE)[0] == [
        "FICT", "2025-09-30", "+$50.00", "+$5.00", "−$5.00", "+10.00%", "−10.00%"]
    assert _table(app, growth.WEIGHTS)[0] == ["More sales, less cash", "FICT", "—"]
    assert len(_table(app, interim.TRACE)) == 6
    assert any("prior cash margin · $15.00" in line.value for line in app.text)
    assert sum(Fraction(r[1].replace("$", "").replace("−", "-")) for r in _table(app, growth.DETAIL)[:-1]) == -5
    records[key] = _research(key, _context(lambda f, i: _complete(f, i, missing=True)), stamp)
    app.run()
    assert not _table(app, interim.TRACE)
    assert _table(app, "Cumulative investment by holding")[0][5] == "$55.00"
