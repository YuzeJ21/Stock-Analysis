"""Synthetic annual cash statements, inspected share counts and owner assumptions."""
from dataclasses import replace

from src.holdings_drivers import _inspection_key
from src.holdings_fundamentals import QuarterSources
from src.holdings_reinvestment import compare
from src.sec_operating_drivers import Disclosure, OperatingDrivers
from test_holdings_business_review import _table, _widget
from test_holdings_fundamentals import FICT, KEY, _context
from test_holdings_profile import _path
from test_holdings_review_ui import _NOW, _open, portfolio as portfolio
from test_holdings_watchlist_fit import _research, _shared_filing_setup
from test_online_filing_context import _filing


def _inspection(inventory):
    def count(year, shares):
        return Disclosure("Weighted average diluted shares", ("https://fasb.org/us-gaap/2025",
                          "WeightedAverageNumberOfDilutedSharesOutstanding"), (), f"{year}-01-01", f"{year}-12-31",
                          shares, "shares", f"shares{year}", None, "")

    anchor = inventory["latest"]["annual"]
    return OperatingDrivers(anchor["source_url"], _NOW.isoformat(), "b"*64, ((count(2025, 100), count(2024, 10)),), 0)


def test_daily_checks_cash_and_per_share_divergence_then_models_spending_without_writes(tmp_path, portfolio, monkeypatch):
    profile, _, key, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    original = _path(tmp_path).read_bytes()
    records[key] = _research(key, _context(), stamp)
    inventory = records[key][1]
    app = _open(tmp_path)
    app.button(key="hp-daily-business").click().run()
    _widget(app.checkbox, "Compare annual cash and reinvestment").check().run()
    title = "Annual cash allocation across holdings"
    rows = _table(app, title)
    assert len(rows) == 4 and rows[0][1:6] == ["2025-12-31", "20.00", "1.00", "19.00", "Unknown"]
    assert rows[1][1] == "—" and len(_table(app, "Annual reinvestment")) == 3
    state, version = _inspection_key(FICT, "annual", inventory["packet_digest"], profile.revision)
    evidence = _inspection(inventory)
    app.session_state[state] = version, evidence
    app.run()
    assert _table(app, title)[0][5] == "−$0.17"
    assert "Cash improved but cash per diluted share did not" in _table(app, title)[0][6]
    assert any("Share count −$2.07" in w.value for w in app.text)
    assert len([b for b in app.get("link_button") if "10-K filed" in b.proto.label]) == 2
    _widget(app.checkbox, "Test next year's spending budget").check().run()
    _widget(app.number_input, "Next annual PP&E spending (USD)").set_value(10.)
    _widget(app.number_input, "Change in diluted shares (%)").set_value(10.).run()
    assert not app.exception and any("per diluted share · $35.30" in w.value for w in app.text)
    app.session_state[state] = version, replace(evidence, conflicted_prior_totals=frozenset({
        "WeightedAverageNumberOfDilutedSharesOutstanding"}))
    app.run()
    assert _table(app, title)[0][5] == "Unknown" and not app.number_input
    portfolio[1][key]["filing_comparison_incomplete"] = True
    app.run()
    assert _table(app, title)[0][1] == "—" and not _table(app, "Annual reinvestment")
    assert _path(tmp_path).read_bytes() == original


def test_amendments_disputed_cash_and_misaligned_comparatives_do_not_fill_gaps():
    record, inventory = _research(KEY, _context(), _NOW.isoformat())
    state, version = _inspection_key(FICT, "annual", inventory["packet_digest"], "v1")
    evidence = _inspection(inventory)
    current, previous = evidence.rows[0]
    check = dict(filing_success_at=_NOW.isoformat(), filing_status="checked")

    def read(source=record, checked=inventory, drivers=evidence):
        return compare({state: (version, drivers)}, FICT, source, checked, check, "Checked", "v1", _NOW)

    assert read(drivers=replace(evidence, rows=((current, replace(previous, start="2024-02-01")),)))[0].prior.shares is None

    def amend(facts, filings):
        filings.append(_filing("2024-12-31", "2026-05-01", "0000001234-26-000038", "10-K/A"))

    def disagree(facts, filings):
        facts["PaymentsToAcquirePropertyPlantAndEquipment"]["units"]["USD"][-2]["val"] = 9

    amended = _research(KEY, _context(amend), _NOW.isoformat())[1]
    assert not read(checked=amended)[0]
    disputed = _research(KEY, _context(disagree), _NOW.isoformat())[0]
    assert "disagree" in read(QuarterSources(record, (disputed,)))[1]
