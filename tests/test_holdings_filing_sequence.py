"""A matched pair of filing times is distinct from the earnings announcements and the link save."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace

from src import holdings_expectations as forecasts, holdings_hypothesis_store as store, holdings_review_ui
from src.holdings_business_question import Answer, Fact
from src.holdings_drivers import _displayed_evidence
from src.holdings_filing_sequence import Pair, compare
from src.holdings_profile import Position, load_position_profile
from src.holdings_sales_surprises import replay
from test_holdings_business_question import _ask
from test_holdings_business_review import _table, _widget
from test_holdings_drivers import _summary
from test_holdings_expectations import ENTRY
from test_holdings_linked_shortfalls import _idea
from test_holdings_post_earnings import review as review
from test_holdings_shared_theses import _shared

pytest_plugins = ("test_holdings_review_ui",)
STAMP = datetime(2025, 11, 3, 22, 11, tzinfo=timezone.utc)


def test_pairs_deduplicate_overlaps_distinguish_ties_and_require_earlier_baselines():
    positions = [Position("AAA", "0000001212", 1), Position("BBB", "0000001213", 1)]
    a, b = [p.identity for p in positions]
    groups = (_idea(positions, STAMP-timedelta(days=20)),
              replace(_idea(positions, STAMP+timedelta(hours=1)), event="Orders slow."))
    rise = Fact("revenue", "Revenues", Decimal(10), Decimal(15), True)
    def result(key, time, fact=rise, prior=STAMP-timedelta(days=365)):
        def report(date, stamp):
            return SimpleNamespace(period=SimpleNamespace(end=date, duration=("quarterly", date)), accepted_at=stamp)
        return Answer(key, (report("2024-09-30", prior), report("2025-09-30", time)), (fact,))
    def replay(second):
        return compare({a: SimpleNamespace(sequence=(result(a, STAMP),)), b: SimpleNamespace(sequence=(second,))},
                       groups)
    (pair,), gaps = replay(result(b, STAMP+timedelta(days=1)))
    assert not gaps and pair.finding == "Both matched" and pair.order == "AAA → BBB"
    assert pair.timing == "Between filings" and len(pair.links) == 2
    (tied,), _ = replay(result(b, STAMP))
    assert tied.finding == "No order" and tied.order == "Simultaneous"
    (reverse,), _ = replay(result(b, STAMP-timedelta(hours=1), replace(rise, after=Decimal(5))))
    assert reverse.finding == "Only later matched" and reverse.order == "BBB → AAA"
    assert not replay(result(b, STAMP, replace(rise, basis="SalesRevenueNet")))[0]
    assert not replay(result(b, STAMP+timedelta(days=1), prior=STAMP))[0]


def test_link_review_opens_the_exact_ordered_exception_and_holds_on_changed_disclosure(tmp_path, portfolio,
                                                                                       review, monkeypatch):
    def later(facts, filings):
        row = next(f for f in filings if f["reportDate"] == "2025-09-30")
        row["acceptanceDateTime"] = "2025-11-03T22:12:00Z"

    other, _, _ = _shared(tmp_path, portfolio, review, change=later)
    profile = load_position_profile("local", portfolio[0], project_root=tmp_path)
    notes = {p.identity: _summary("Capital spending grew.") for p in profile.positions[:2]}
    evidence = _displayed_evidence("Infrastructure spending across holdings", tuple(notes), notes)
    group = _idea(profile.positions[:2], STAMP-timedelta(days=20), evidence)
    monkeypatch.setattr(store, "load_hypotheses", lambda root: ((group,), (1,)))
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **kw: (notes, []))
    app = _ask(tmp_path, "Did revenue rise YoY?")
    _widget(app.checkbox, "Did this pattern repeat or depend on the comparison period?").check().run()
    _widget(app.checkbox, "Did linked businesses show the same pattern when one filed first?").check().run()
    _widget(app.multiselect, "Focus on a shared business assumption").set_value([group.saved_at]).run()
    order = "Linked filing order and exceptions"
    assert not _table(app, order)
    consent = "I reviewed the business links and current disclosures"
    _widget(app.checkbox, consent).check().run()
    assert _table(app, "What followed the first filing") == [["FICT → MOCK", "1", "0", "1", "0", "0", "1"]]
    assert _table(app, order)[0][-3:] == ["Only earlier matched", "0:01:00", "Before both"]
    assert len([b for b in app.get("link_button") if "Sequence 10-Q" in b.proto.label]) == 4
    assert any("FICT rose, MOCK fell" in t.value for t in app.text)
    locks = [replace(ENTRY, ticker=p.ticker, sec_cik=p.identity[1], basis="Revenues",
                     usd="150" if p.ticker == "FICT" else "140", review_when="Below", review_usd="130")
             for p in profile.positions[:2]]
    monkeypatch.setattr(forecasts, "expectations", lambda root: (tuple(locks), None))
    _widget(app.checkbox, "Would the first sales surprise have improved my second estimate?").check().run()
    assert not app.exception
    assert _table(app, "Sales surprises across linked holdings") == [
        ["2025-09-30 · FICT → MOCK", "-20.00 pp", "-5.56 pp", "Both too high", "Closer", "Farther"]]
    assert _table(app, "Replay for MOCK") == [
        ["Kept my estimate", "USD 140.00", "USD 10.00", "Reference"],
        ["Half", "USD 122.00", "USD 8.00", "Closer"],
        ["Full", "USD 104.00", "USD 26.00", "Farther"]]
    assert any("Review condition not met" in t.value for t in app.text)
    locks.pop()
    app.run()
    assert not _table(app, "Replay for MOCK") and _table(app, order)
    notes[other] = _summary("Capital spending fell.")
    app.run()
    assert not _table(app, order) and _table(app, "Business pattern history")


def test_sales_replay_keeps_ties_late_links_and_hindsight_out_of_the_sample():
    positions = [Position("AAA", "0000001212", 1), Position("BBB", "0000001213", 1)]
    locks = [replace(ENTRY, ticker=p.ticker, sec_cik=p.identity[1], basis="Revenues", usd=str(value))
             for p, value in zip(positions, (60, 30), strict=True)]

    def answer(p, date, actual):
        fact = Fact("revenue", "Revenues", Decimal(100), Decimal(actual), True)
        def filing(end, stamp, sales):
            return forecasts.ReportedQuarter(p.identity, SimpleNamespace(start=ENTRY.start, end=end), stamp,
                                             {"Revenues": sales})
        reports = (filing("2024-09-30", STAMP-timedelta(days=365), fact.before),
                   filing(ENTRY.end, date, fact.after))
        return Answer(p.identity, reports, (fact,))

    first = answer(positions[0], STAMP, 20)
    second = answer(positions[1], STAMP+timedelta(days=1), 40)
    now = STAMP+timedelta(days=4)
    pair = Pair(first, second, (_idea(positions, STAMP-timedelta(days=1)),))
    item, issue = replay(pair, locks, now)
    assert not issue and item.errors == "Opposite"
    assert item.result(1) == "Below zero" and item.result(Fraction(1, 2)) == "Farther"
    exact = replace(pair, second=answer(positions[1], pair.stamps[-1], 20))
    item, _ = replay(exact, locks, now)
    assert item.result(Fraction(1, 2)) == "Equal error"
    late = replace(first.reports[0], accepted_at=datetime.fromisoformat(ENTRY.saved_at))
    disputed = replace(first.reports[0], conflicts=frozenset({"Revenues"}))
    for old in (late, disputed):
        assert not replay(replace(pair, first=replace(first, reports=(old, first.reports[1]))), locks, now)[0]
    assert not replay(replace(pair, links=(_idea(positions, STAMP),)), locks, now)[0]
    assert not replay(replace(pair, second=answer(positions[1], STAMP, 40)), locks, now)[0]
    assert not replay(pair, locks + locks, now)[0]
