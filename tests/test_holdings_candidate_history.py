"""Consecutive matched reports for unheld alternatives, independent of price data."""
from dataclasses import replace

from src.holdings_candidate_criteria import Criteria
from src.holdings_candidate_history import matched, series, verdict
from src.holdings_profile import load_position_profile, save_positions
from src.holdings_watchlist_fit import WatchlistResearch, latest_statement
from test_holdings_business_review import _table, _widget
from test_holdings_fundamentals import FICT, KEY, OTHER, _context
from test_holdings_review_ui import _DAYS, _NOW, _open, _section, portfolio as portfolio
from test_holdings_watchlist_fit import _linked_quarters, _open_shortlist, _research, _shared_filing_setup
from test_online_filing_context import _filing


def _history(facts, filings, *, skip=False):
    _linked_quarters(facts, filings)
    rows = facts["Revenues"]["units"]["USD"]
    for num, end in ((1, "03-31"), (2, "06-30")):
        if skip and num == 2:
            continue
        accession = f"0000001234-24-00000{num}"
        filed = f"2024-0{3*num+1}-29"
        rows.append(dict(rows[2], start=f"2024-0{3*num-2}-01", end=f"2024-{end}",
                         val=100, fy=2024, filed=filed, accn=accession))
        filings.append(_filing(f"2024-{end}", filed, accession, "10-Q"))


def _record(modifier, issuer=FICT):
    saved, inv = _research((issuer.ticker, issuer.sec_cik), _context(modifier), _NOW.isoformat())
    check = dict(filing_status="checked", filing_success_at=inv["observed_at"])
    statement, issue = latest_statement(issuer, saved, inv, check, "Checked", _NOW)
    assert not issue
    return WatchlistResearch(statement, issue, (saved,), inv)


def test_three_periods_do_not_skip_a_missing_comparative_or_overrule_a_conflicting_copy():
    record = _record(_history)
    rows = series(KEY, record, _NOW)
    assert [p.values[0] for p in rows] == ["30.00", "20.00", "0.00"]
    incomplete = _record(lambda f, i: _history(f, i, skip=True))
    assert series(KEY, incomplete, _NOW) == rows[:1]

    def correction(facts, filings):
        _history(facts, filings)
        facts["Revenues"]["units"]["USD"][1]["val"] = 121

    revised = replace(record, saves=record.saves + _record(correction).saves)
    assert series(KEY, revised, _NOW) == rows[:1]
    assert not series(("OTHER", KEY[1]), record, _NOW)
    assert not series(KEY, replace(record, inventory=None), _NOW)
    assert matched(rows, [rows[0], replace(rows[1], definition="Changed"), rows[2]]) == ((rows[0], rows[0]),)


def test_repeated_annual_figures_keep_the_date_they_were_reported_and_incomplete_metrics_never_pass():
    years = series(KEY, _record(None), _NOW)
    assert [p.end for p in years] == ["2025-12-31", "2024-12-31"]
    assert years[0].accepted == years[1].accepted and years[0].source == years[1].source
    criteria = Criteria(("0", "", "0", ""), "", _NOW.isoformat())
    holding = series((OTHER.ticker, OTHER.sec_cik), _record(None, OTHER), _NOW)
    assert verdict(criteria, matched(years, holding)) == "Meets in last 2 periods"
    missing = replace(holding[1], values=("20.00", None, None, None))
    assert verdict(criteria, matched(years, (holding[0], missing))) == "Meets now · no complete prior test"
    assert verdict(criteria, ()) == "Unknown"


def test_shortlist_explains_a_newly_passing_gap_and_rechecks_each_reference_with_stale_prices(
        tmp_path, portfolio, monkeypatch):
    all_names, _, first, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    tracked, checks = portfolio
    profile = save_positions("local", tracked, all_names.positions[:2], project_root=tmp_path, as_of=_DAYS[0])
    _, holding, candidate, other = (p.identity for p in all_names.positions)

    def candidate_results(facts, filings):
        _history(facts, filings)
        rows = facts["Revenues"]["units"]["USD"]
        rows[1]["val"], rows[2]["val"] = 110, 145

    for key, change in ((holding, _history), (candidate, candidate_results), (other, None)):
        records[key] = _research(key, _context(change), stamp)
        checks[key].update(filing_success_at=stamp, last_split=None, price_status="stale")
    app = _open(tmp_path)
    _section(app, "Financials")
    _open_shortlist(app)
    _widget(app.multiselect, "Unheld companies to review together").set_value([candidate, other])
    _open_shortlist(app)
    _widget(app.checkbox, "Check my research criteria against a holding").check()
    _open_shortlist(app)
    _widget(app.selectbox, "Holding to use as the reference").select(holding)
    _open_shortlist(app)
    _widget(app.text_input, "Minimum gap · Revenue growth").input("5")
    _open_shortlist(app)
    title = "Business criteria across consecutive periods"
    assert not _table(app, title)
    _widget(app.checkbox, "Did the business advantage last?").check()
    _open_shortlist(app)
    assert [r[4] for r in _table(app, title)] == ["Newly meets", "Unknown"]
    assert _table(app, "What changed the business gap?") == [
        ["Revenue growth", "+35.00 pp", "+10.00 pp", "+5.00 pp", "−10.00 pp", "2025-06-30"]]
    assert [r[-1] for r in _table(app, "Matched business differences over time")] == [
        "+15.00 pp", "−10.00 pp", "0.00 pp"]
    _widget(app.checkbox, "Compare one candidate with every holding").check()
    _open_shortlist(app)
    _widget(app.checkbox, "Did the business advantage last?").check()
    _open_shortlist(app)
    assert [(r[1], r[4]) for r in _table(app, title)] == [
        (first[0], "Meets now · no complete prior test"), (holding[0], "Newly meets")]
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile
