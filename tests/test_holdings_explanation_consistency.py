"""Two separate fictional investigations can share one quarter and disagree about a reported level."""
from dataclasses import replace
from decimal import Decimal
import json

from src import holdings_passage_review as local, holdings_portfolio_tests as journal
from src.holdings_explanation_consistency import Comparison, _compare, _summary, shared
from src.holdings_explanation_ranges import Predictions
from test_holdings_business_review import _table, _widget
from test_holdings_decision_memory import _inputs
from test_holdings_expectations import BEFORE, ENTRY
from test_holdings_fundamentals import KEY, _context
from test_holdings_prediction_alignment import _plan
from test_holdings_review_ui import _NOW, _open, portfolio as portfolio
from test_holdings_watchlist_fit import _linked_quarters, _research, _shared_filing_setup


def test_match_levels_even_under_different_directions_but_never_substitute_bases_dates_or_measures():
    plan = _plan(KEY, ENTRY.start, ENTRY.end, BEFORE)
    link, = plan.links
    pair, = plan.predictions
    other = replace(plan, event="Higher prices.", links=(replace(link, test="Revenue rises QoQ."),))
    assert shared(plan, other) == ((link, pair, other.links[0], pair),)
    assert not shared(plan, plan)
    for change in ({"ticker": "EXMP"}, {"sec_cik": "0000007788"}, {"start": "2025-07-02"},
                   {"end": "2025-09-29"}, {"test": "Operating margin falls YoY."}):
        assert not shared(plan, replace(other, links=(replace(link, **change),)))
    assert not shared(plan, replace(other, predictions=(replace(pair, basis="SalesRevenueNet"),)))


def test_exact_margin_endpoint_and_small_gaps_do_not_depend_on_display_precision():
    link = journal.Link(*KEY, "Service costs", "Operating margin falls YoY.", ENTRY.start, ENTRY.end)
    left = Predictions("Revenues", "-5", "0", "4", "8")
    right = Predictions("Revenues", "0", "1", "8.01", "12")
    row = Comparison(link, left, right, "0%", Decimal(0))
    assert row.interval(0, 0) == "Only 0" and row.outcome(0, 0) == "Both"
    assert row.interval(1, 1) == "Gap · 0.01 pp" and row.outcome(1, 1) == "Neither"
    assert replace(row, value=Decimal("0.00001")).outcome(0, 0) == "Second only"
    assert _summary([replace(row, value=None)], 1, 1)[2:] == ("No overlap · FICT", "Incomplete")


def test_display_preserves_a_threshold_crossing_specific_to_the_second_investigation(monkeypatch):
    context = _inputs()["context"]
    original = _plan(KEY, ENTRY.start, ENTRY.end, BEFORE)
    result = journal.observe(original, original.links[0], **context)
    link = replace(original.links[0], test="Operating margin rises YoY.")
    first = replace(original, links=(link,), predictions=(Predictions("Revenues", "-1", "2", "3", "6"),))
    second = replace(first, event="Rising costs", predictions=(Predictions("Revenues", "-1", "0", "3", "6"),))
    near = replace(result, test=replace(result.test, subject="operating margin", after=Decimal("0.00001")))
    monkeypatch.setattr(journal, "observe", lambda *args, **kwargs: near)
    row = _compare(shared(first, second)[0], second, {}, {KEY[0]: (near, None)}, context)
    assert row.outcome(0, 0) == "First only" and row.filed == "Just above 0.0000%"


def test_stale_review_and_conflicting_or_missing_sources_withhold_only_filing_answers():
    context = _inputs()["context"]
    a = _plan(KEY, ENTRY.start, ENTRY.end, BEFORE)
    b = replace(a, event="Pricing improved.")
    row, = shared(a, b)
    original, other = (journal.observe(plan, plan.links[0], **context) for plan in (a, b))
    ref = journal.reference(b)
    latest = {(ref, KEY): journal.Lesson(ref, *KEY, other.evidence, other.reading, "Private",
                                         "2025-11-22T15:00:00Z")}

    def check(first, memory=latest):
        return _compare(row, b, memory, {KEY[0]: (first, None)}, context)

    assert check(original).value == 130
    stale = replace(latest[ref, KEY], evidence="c"*64)
    assert check(original, {(ref, KEY): stale}).filed == "Recheck changed evidence"
    assert check(None).value is None
    for altered in (replace(original.test, after=Decimal("130.01")),
                    replace(original.test, revenue_basis="SalesRevenueNet"),
                    replace(original.test, sources=original.test.sources[::-1])):
        held = check(replace(original, test=altered))
        assert held.value is None and not held.url and not held.evidence
        assert held.interval(0, 0) == "100 to 110"


def test_two_plans_in_reverse_order_trace_incompatibility_to_the_right_issuer_and_recheck_local_question(
        tmp_path, portfolio, monkeypatch):
    profile, _, first, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    second = profile.positions[1].identity
    links = tuple(journal.Link(*key, "Private role", "Revenue falls YoY.", ENTRY.start, ENTRY.end)
                  for key in (first, second))
    bands = (Predictions("Revenues", "125", "130", "100", "110"), Predictions("Revenues", "125", "140", "100", "110"))
    a = journal.RangeInvestigation("Demand expanded.", "Private rival.", links, "2025-11-05",
                                   "a"*64, BEFORE.isoformat(), ("Private note.", "Private reading."), bands)
    b = replace(a, event="Private price view.", question="Production rose.", links=links[::-1],
                saved_at="2025-07-01T12:00:00Z", review_by="2025-11-12",
                predictions=(Predictions("Revenues", "100", "110", "120", "140"),
                             Predictions("Revenues", "130", "140", "127", "140")))
    monkeypatch.setattr(journal, "_now", lambda: _NOW)
    journal._append(tmp_path, profile.revision, None, lambda fd, now: (a, a))
    journal._append(tmp_path, profile.revision, journal.load_tests(tmp_path, profile, _NOW)[2], lambda fd, now: (b, b))
    original = journal.load_tests(tmp_path, profile, _NOW)
    calls = []
    monkeypatch.setattr(local, "_run_swift", lambda raw: calls.append(json.loads(raw)) or "B mix")
    app = _open(tmp_path)
    _widget(app.button, "Review FICT portfolio test · 2025-11-05 ET").click().run()
    summary, details = "Compatibility across investigations", "Shared prediction levels"
    assert not _table(app, summary)
    _widget(app.checkbox, "Can two investigations fit the same results?").check().run()
    assert _table(app, summary)[0][2:] == ["No overlap · MOCK", "Outside at least one"]
    assert _table(app, summary)[1][2:] == ["Possible", "Fits both across shared figures"]
    assert _table(app, details)[0][-3:] == ["Only 130", "USD 130", "Both"]
    assert _table(app, details)[1][-3:] == ["Gap · 15 USD", "USD 130", "First only"]
    _widget(app.selectbox, "Inspect a combination").select_index(1).run()
    _widget(app.checkbox, "Challenge these two explanations with the shared results").check().run()
    assert not calls
    _widget(app.button, "Ask this Mac for a question about the shared results").click().run()
    packet, = calls
    assert (packet["assumption"], packet["alternative"]) == (a.event, b.question)
    assert all(word not in str(packet) for word in ("Private", "FICT", "MOCK", "https"))
    assert [p["date"] for p in packet["passages"]] == ["2025-11-03"]*2
    assert any("Question for B · MOCK" in t.value for t in app.text)
    assert _widget(app.radio, "My judgment").value is None

    def corrected(facts, filings):
        _linked_quarters(facts, filings)
        facts["Revenues"]["units"]["USD"][2]["val"] = 131

    records[second] = _research(second, _context(corrected), stamp)
    app.run()
    assert _table(app, details)[1][-2] == "USD 131"
    assert not any("Question for B · MOCK" in t.value for t in app.text)
    portfolio[1][first]["filing_comparison_incomplete"] = True
    app.run()
    assert _table(app, summary)[1][-1] == "Incomplete"
    assert _table(app, details)[0][-1] == "Unknown" and _table(app, details)[1][-1] == "Both"
    assert not any("Challenge these two" in w.label for w in app.checkbox)
    _widget(app.button, "Open the second investigation").click().run()
    assert not app.exception and _widget(app.selectbox, "Portfolio test").value == journal.reference(b)
    assert _widget(app.selectbox, "Review one company test").value == first[0]
    assert not any(w.label == "My judgment" for w in app.radio)
    assert len(calls) == 1 and journal.load_tests(tmp_path, profile, _NOW) == original
