"""Synthetic operating disclosures, cost thresholds and whole-basket exposure."""
from dataclasses import replace
from decimal import Decimal
from fractions import Fraction

import pytest

from src.holdings_compensation import Awards, sensitivity
from src.holdings_drivers import _inspection_key
from src.holdings_fundamentals import QuarterSources
from src.holdings_reinvestment import Comparison, Year, compare
from src.online_research_context_store import _validate_snapshot
from src.sec_operating_drivers import _extract
from test_holdings_business_review import _table, _widget
from test_holdings_fundamentals import FICT, KEY, _context
from test_holdings_profile import _path
from test_holdings_reinvestment import _inspection
from test_holdings_review_ui import _NOW, _open, portfolio as portfolio
from test_holdings_sales_progress import _capture_dcf
from test_holdings_watchlist_fit import _research, _shared_filing_setup
from test_sec_inline_filing import _xml
from test_sec_operating_drivers import _context as xml_context, _fact


def _document(inventory, extra=""):
    context = xml_context("old", None, "2024-01-01", "2024-12-31")
    facts = (_fact("g:ShareBasedCompensation", "cur", 40, "new-pay")
             + _fact("g:ShareBasedCompensation", "old", 2, "old-pay") + extra)
    xml = (_xml(annual=True).replace("20-F", "10-K").replace("iso:TWD", "iso:USD")
           .replace("</head>", context+"</head>").replace("</body>", facts+"</body>")
           .replace('scale="3" decimals="-3"', 'scale="0" decimals="0"'))
    inspect = _inspection(inventory)
    packet = dict(period_kind="annual", periods=[dict(kind="annual", period_start="2025-01-01",
                  period_end="2025-12-31")], sec_cik=KEY[1], unit="USD", source_url=inspect.source,
                  payload_sha256=inspect.payload_sha256, observed_at=inspect.observed_at)
    parsed = _extract(xml.encode(), packet)
    return replace(parsed, rows=parsed.rows + inspect.rows)


def _saved(amount):
    def update(facts, filings):
        year = facts["NetCashProvidedByUsedInOperatingActivities"]["units"]["USD"][-1]
        facts["ShareBasedCompensation"] = {"units": {"USD": [dict(year, val=amount)]}}

    return _research(KEY, _context(update), _NOW.isoformat())


def test_the_exact_fraction_can_erase_a_gain_and_a_reported_zero_is_not_a_gap():
    a = Year(None, Decimal(10), Decimal(0), Decimal(2), "")
    b = Year(None, Decimal(11), Decimal(0), Decimal(3), "")
    case = Comparison(a, b, Awards(Decimal(0), Decimal(3), ("a", "b"), ""))
    assert sensitivity(case, 33).at_par == Fraction(1, 3)
    assert not sensitivity(case, 33).reversal
    assert sensitivity(case, Fraction(100, 3)).reversal
    assert not sensitivity(case, 100, True).reversal
    assert sensitivity(case, 0, True).later == Fraction(11, 3)
    assert sensitivity(replace(case, awards=None), 0) is None
    assert sensitivity(replace(case, current=replace(b, shares=None)), 100, True) is None
    with pytest.raises(ValueError):
        sensitivity(case, 101)


def test_conflicting_fact_tags_and_retained_copies_withhold_only_the_cost_assumption():
    saved, inventory = _saved(40)
    state, version = _inspection_key(FICT, "annual", inventory["packet_digest"], "v1")
    check = dict(filing_success_at=_NOW.isoformat(), filing_status="checked")

    def read(drivers, source=saved):
        case, issue = compare({state: (version, drivers)}, FICT, source, inventory, check, "Checked", "v1", _NOW)
        assert case and not issue and case.current.cash == 23
        return case

    document = _document(inventory)
    assert read(document).awards.ids == ("old-pay", "new-pay")
    incomplete = _capture_dcf(dict(saved["context"], filing_inventory=None))
    assert _validate_snapshot(incomplete)["saved_at"] == saved["saved_at"]
    assert read(document, QuarterSources(saved, (incomplete,))).awards == read(document).awards
    assert not read(document, QuarterSources(saved, (_saved(42)[0],))).awards
    for key in ("old", "cur"):
        bad = _document(inventory, _fact("g:ShareBasedCompensation", key, 90, "dup"))
        assert not read(bad).awards
    (new, old), shares = document.rows
    for change in (dict(start="2024-01-02"), dict(value=-2), dict(unit="shares"), dict(fact_id=new.fact_id),
                   dict(dimensions=(("axis", "business", "member", "segment"),))):
        assert not read(replace(document, rows=((new, replace(old, **change)), shares))).awards


def test_annual_workflow_separates_sensitivity_from_cash_and_withdraws_on_evidence_change(
        tmp_path, portfolio, monkeypatch):
    profile, _, key, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="checked")
    for check in portfolio[1].values():
        check.update(last_split=None)
    records[key] = _research(key, _context(), stamp)
    inventory = records[key][1]
    original = _path(tmp_path).read_bytes()
    app = _open(tmp_path)
    state, version = _inspection_key(FICT, "annual", inventory["packet_digest"], profile.revision)
    doc = _document(inventory)
    app.session_state[state] = version, doc
    app.button(key="hp-daily-business").click().run()
    _widget(app.checkbox, "Compare annual cash and reinvestment").check().run()
    base = _table(app, "Annual reinvestment")
    _widget(app.checkbox, "Does cash growth survive a cost for share-based compensation?").check().run()
    title, weight = "Cash growth under the compensation assumption", "Exposure to the compensation assumption"
    assert not _table(app, title) and _table(app, "Reported share-based compensation")[0][-1] == "$40.00"
    _widget(app.number_input, "Fraction counted as a cost (%)").set_value(50).run()
    assert _table(app, title)[0][2:] == ["$3.00", "$3.00", "$0.00", "50.00%", "Gain erased"]
    assert _table(app, weight)[0][1:] == ["FICT", "8.58%"]
    assert _table(app, title)[1][-1] == "Unknown"
    _widget(app.checkbox, "Compare per diluted share").check().run()
    assert _table(app, title)[0][-1] == "Declines"
    assert _table(app, weight)[0][-1] == "0.00%"
    portfolio[1][profile.positions[-1].identity]["price_status"] = "stale"
    app.run()
    assert not _table(app, weight) and _table(app, title)
    app.session_state[state] = version, replace(doc, conflicted_prior_totals=frozenset({"ShareBasedCompensation"}))
    app.run()
    assert not app.exception and not _table(app, title) and _table(app, "Annual reinvestment") == base
    assert _path(tmp_path).read_bytes() == original
