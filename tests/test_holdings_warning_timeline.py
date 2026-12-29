"""Two separate challenges can share a holding. Only verified original reports establish timing."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from src import holdings_portfolio_tests as journal
from src.holdings_warning_timeline import Reading, combine, sequence
from test_holdings_business_review import _table, _widget
from test_holdings_fundamentals import _context
from test_holdings_review_ui import _NOW, _open, _section, portfolio as portfolio
from test_holdings_watchlist_fit import _linked_quarters, _research, _shared_filing_setup


def test_simultaneous_reports_do_not_invent_an_order_or_double_count_reused_facts():
    def reading(ref, name, when, result=True):
        test = SimpleNamespace(direction="Same direction" if result else "No change")
        return Reading(ref, SimpleNamespace(ticker=name), SimpleNamespace(test=test) if when else None, when, "")

    rows = [reading("one", "A", 1), reading("one", "B", 2), reading("two", "A", 1),
            reading("two", "C", 2), reading("two", "D", 2, False), reading("three", "B", 2),
            reading("three", "E", None)]
    assert list(sequence(rows)) == [(1, {"A"}, set(), set()),
                                    (2, {"B", "C", "D"}, {"A", "B", "C"}, {"A", "B", "C"})]
    assert combine(rows) == {"one": {"A", "B"}, "two": {"A", "C"}}
    assert combine(rows, include_unknown=True)["three"] == {"B", "E"}


def test_trace_held_disclosures_and_reopen_the_selected_company_without_marking_a_review(
        tmp_path, portfolio, monkeypatch):
    profile, _, first, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="checked")
    for check in portfolio[1].values():
        check["last_split"] = None
    first, second, third, fourth = [p.identity for p in profile.positions]

    def later(facts, filings):
        _linked_quarters(facts, filings)
        next(r for r in filings if r["reportDate"] == "2025-09-30")["acceptanceDateTime"] = "2025-11-03T22:15:00Z"

    records[second] = _research(second, _context(later), stamp)
    records[third] = _research(third, _context(later), stamp)
    portfolio[1][third]["filing_success_at"] = stamp
    clock = datetime(2025, 6, 17, tzinfo=timezone.utc)
    monkeypatch.setattr(journal, "_now", lambda: clock)

    def save(event, ids, period=("2025-07-01", "2025-09-30")):
        nonlocal clock
        links = tuple(journal.Link(*key, "Supplier", "Revenue rises YoY.", *period) for key in ids)
        version = journal.load_tests(tmp_path, profile, clock)[2]
        plan = journal.save_plan(tmp_path, profile.revision, version, event, "Was it sustained?", links, "2026-03-01")
        clock += timedelta(minutes=1)
        return journal.reference(plan)

    a = save("Subscriptions", (first, second))
    b = save("Cross-selling", (second, third, fourth))
    c = save("Another quarter", (first, second), ("2025-10-01", "2025-12-31"))
    clock = _NOW
    before = journal.load_tests(tmp_path, profile, clock)
    app = _open(tmp_path)
    _section(app, "Business review")
    _widget(app.checkbox, "Test one event across holdings").check().run()
    _widget(app.checkbox, "When did more than one holding trigger the same business test?").check().run()
    select = "Business tests to trace in filing order"
    _widget(app.multiselect, select).set_value([a, b]).run()
    title = "When warnings extended to other holdings"
    rows = _table(app, title)
    assert not app.exception and len(rows) == 2 and rows[0][-1] == "0.00%"
    assert rows[-1][2] == "FICT, MOCK, SAMP" and rows[-1][-1] != "100.00%"
    assert _table(app, "Operating warnings across business tests")[-1][-2:] == ["TEST", "Multiple"]
    _widget(app.selectbox, "Check a warning or counterexample").select_index(1).run()
    _widget(app.button, "Open this company’s original test").click().run()
    assert _widget(app.selectbox, "Portfolio test").value == a
    assert _widget(app.selectbox, "Review one company test").value == second[0]
    portfolio[1][second]["filing_comparison_incomplete"] = True
    app.run()
    assert _table(app, title)[-1][-1] == "0.00%"
    assert [r[-1] for r in _table(app, "Operating warnings across business tests")] == ["Possible", "Possible"]
    _widget(app.multiselect, select).set_value([a, c]).run()
    assert not _table(app, title) and any("no fiscal dates" in s.value for s in app.caption)
    assert journal.load_tests(tmp_path, profile, clock) == before
