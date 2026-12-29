"""Walk forward over synthetic linked sales forecasts. The pending result cannot choose its own share."""
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace

from streamlit.testing.v1 import AppTest

from src import holdings_portfolio_tests as journal, holdings_sales_learning as learning
from src.holdings_sales_readthrough import Leg
from test_holdings_business_review import _table
from test_holdings_expectations import ENTRY


def _cycle(year, second, first=120):
    result = []
    for index, amount in enumerate((first, second)):
        entry = replace(ENTRY, ticker=("AAA", "BBB")[index], sec_cik=f"{index+1:010d}", basis="Revenues", usd="100",
                        start=f"{year}-04-01", end=f"{year}-06-30", saved_at=f"{year}-03-31T11:11:00Z")
        link = journal.Link(entry.ticker, entry.sec_cik, "Volume", "Revenue falls YoY.", entry.start, entry.end)
        prior = SimpleNamespace(figures={"Revenues": Decimal(100)},
                                period=SimpleNamespace(source_url="https://example.org/earlier"))
        result.append(Leg(link, entry, prior, Decimal(amount) if amount is not None else None,
                          f"{year}-07-2{index}T15:00:00Z", "https://example.org/quarter"))
    return tuple(result)


def test_walk_forward_deduplicates_cycles_and_never_learns_from_the_result_being_tested():
    first, second, pending = _cycle(2021, 110), _cycle(2022, 110), _cycle(2023, None)
    tied = _cycle(2020, 80)
    tied = tied[0], replace(tied[1], stamp=pending[0].stamp)
    reversed_order = tuple(reversed(_cycle(2019, 80)))
    sample = [first, second, first, pending, reversed_order, tied, _cycle(2024, 80)]
    replay = learning.trial(pending, sample)
    assert replay.prior == (first, second)
    assert replay.share == Fraction(1, 2) and replay.effect == "Pending"
    assert learning.trial(_cycle(2023, 90), sample).effect == "Farther"
    assert learning.trial(_cycle(2023, 110), sample).effect == "Closer"
    assert learning.trial(second, sample).effect == "Kept lock"
    same = learning.trial(pending, [_cycle(2021, 110), _cycle(2022, 90)])
    assert same.reason.startswith("Tie") and not same.share
    loss = learning.trial(_cycle(2023, 10, first=300), [_cycle(2021, 80), _cycle(2022, 80)])
    assert loss.reason.startswith("Negative") and not loss.share


def test_one_filing_cannot_unlock_learning_or_count_twice_in_either_role():
    a, b = _cycle(2022, 110)
    prior = replace(a, entry=replace(a.entry, start="2022-02-01", end="2022-04-30"),
                    stamp="2022-05-10T15:00:00Z")
    a = replace(a, entry=replace(a.entry, start="2022-05-01", end="2022-07-31"),
                stamp="2022-08-03T15:00:00Z")
    b = replace(b, stamp="2022-08-09T15:00:00Z")
    candidates = [(a, b), (prior, b)]
    current = _cycle(2023, None)
    for sample in (candidates, candidates[::-1]):
        result = learning.trial(current, sample)
        assert result.prior == ((prior, b),) and not result.losses
    later = replace(b, entry=replace(b.entry, start="2022-07-01", end="2022-09-30"),
                    stamp="2022-10-28T15:00:00Z")
    assert learning._independent([(a, later), (a, b)]) == ((a, b),)


def test_filing_order_view_inspects_only_prior_errors_and_excludes_pending_observations(monkeypatch):
    def panel():
        import streamlit as st
        from src.holdings_sales_learning import render
        render(st, st.session_state.pair, {}, (), {}, "trial")

    history = [_cycle(2020, 110), _cycle(2021, 110), _cycle(2022, 90)]
    monkeypatch.setattr(learning, "_history", lambda *args: (history, 1))
    app = AppTest.from_function(panel)
    app.session_state.pair = _cycle(2023, None)
    app.run().checkbox[0].check().run()
    rows = _table(app, "Sales estimates tested in filing order")
    assert rows[2][2:] == ["2", "+50%", "Lowest earlier error", "USD 110.00", "Farther"]
    assert rows[-1][-1] == "Pending"
    assert any("Later results scored · 1" in t.value and "Farther 1" in t.value for t in app.text)
    app.selectbox[0].select_index(0).run()
    assert _table(app, "Errors available before this result")[3] == ["+50%", "+0.00 pp"]
    assert len(app.get("link_button")) == 8
    assert not any("2022" in b.label for b in app.get("link_button"))
    history.pop()
    app.run()
    assert not app.exception and any("No later outcome" in c.value for c in app.caption)


def test_history_requires_the_same_tests_and_a_verified_order_for_every_period(monkeypatch):
    current = _cycle(2025, 100)
    old = _cycle(2021, 110)
    assigned = {}
    for year in (2021, 2022, 2023):
        links = tuple(leg.link for leg in _cycle(year, 100))
        if year == 2023:
            links = replace(links[0], test="Revenue rises YoY."), links[1]
        assigned[year] = journal.Plan("Costs", "Did volume change?", links, f"{year}-08-25", "",
                                      f"{year}-03-01T12:00:00Z")
    assigned["dup"] = replace(assigned[2021], event="Volume")
    monkeypatch.setattr(journal, "observe", lambda *a, **kw: None)
    monkeypatch.setattr(learning, "ordered", lambda plan, *args: (
        (old, "") if plan.review_by.startswith("2021") else (None, "Held")))
    history, missing = learning._history(current, assigned, (), dict(now=datetime(2026, 1, 1, tzinfo=timezone.utc)))
    assert history == (old,) and missing == 1
