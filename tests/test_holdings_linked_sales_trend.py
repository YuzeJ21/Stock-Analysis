"""Divergence, portfolio coverage and an opt-in local challenge across two fictional companies."""
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal
import json
from types import SimpleNamespace

from streamlit.testing.v1 import AppTest

from src import holdings_passage_review as local
from src.holdings_expectations import _direct_quarter
from src.holdings_linked_sales import memberships, signal
from src.holdings_linked_sales_trend import TITLE, contrary, direction, preceding
from src.holdings_profile import Position
from src.holdings_repeat_links import boundary
from src.holdings_sales_pace import compare
from test_holdings_business_review import _table, _widget
from test_holdings_candidate_history import OTHER, _record, _history
from test_holdings_linked_shortfalls import _idea
from test_holdings_sales_pace import _example, KEY

SECOND = OTHER.ticker, OTHER.sec_cik
WINDOW = "2025-07-01", "2025-09-30", "2024-07-01", "2024-09-30"


def _data():
    first, *args = _example(target="600")
    now = args[-1]
    other = _record(_history, OTHER)
    source = other.saves[0]
    reports = tuple(_direct_quarter(OTHER, source, other.inventory, now, q.period.end)[0] for q in first.year.reports)
    second = replace(first, year=replace(first.year, reports=reports), target=Decimal(560))
    names = (Position(*KEY, 1), Position(*SECOND, 1))
    link = _idea(names, now.replace(year=2024))
    matches = {KEY: (first, compare(first, *args)),
               SECOND: (second, compare(second, OTHER, source, other.inventory, now))}
    results = {k: SimpleNamespace(original=Decimal(500), temporary=Decimal(490), persistent=Decimal(400),
                                 revised=Decimal(x)) for k, x in (("FICT", 480), ("MOCK", 440))}
    ev = {name: boundary(r, 15) for name, r in results.items()}
    return dict(groups=(link,), matches=matches, results=results, operating=ev, equity={},
                values={"FICT": Decimal(3), "MOCK": Decimal(5), "ELSE": Decimal(2)},
                day="2025-11-04", limit=15., token="trend")


def test_late_link_is_new_coverage_not_a_reversal_and_two_separate_links_do_not_imply_a_pair():
    data = _data()
    groups, matches, results = data["groups"], data["matches"], data["results"]
    members = memberships(groups)["#1"]
    previous, = preceding(members, matches, WINDOW)

    def signals(window):
        return {k: signal(k, stamp, window, matches, results) for k, stamp in members.items()}

    before, after = signals(previous), signals(WINDOW)
    assert list(contrary(groups, before, after, data["operating"])) == [(1, KEY, SECOND)]
    extra = Position("OTHER", "0000003333", 1)
    separate = tuple(_idea((Position(*k, 1), extra), stamp) for k, stamp in members.items())
    assert not list(contrary(separate, before, after, data["operating"]))
    members[SECOND] = matches[SECOND][0].year.reports[1].accepted_at
    first = signals(previous)
    ev = data["operating"]["MOCK"]
    assert direction(first[SECOND], after[SECOND], ev) == "New coverage"
    assert direction(after[SECOND], first[SECOND], ev) == "Lost coverage"
    assert direction(before[SECOND], after[SECOND], None) == "Unknown"
    assert not list(contrary(groups, first, after, data["operating"]))
    assert not preceding(members, matches, (*WINDOW[:2], "2024-07-02", WINDOW[-1]))


def _panel():
    import streamlit as st
    from src.holdings_linked_sales import render
    render(st, **st.session_state.data)


def test_compare_two_quarters_without_sending_valuation_assumptions_or_weights_and_clear_on_basis_change(monkeypatch):
    data = _data()
    original = deepcopy(data)
    calls = []
    monkeypatch.setattr(local, "_run_swift", lambda packet: calls.append(json.loads(packet)) or "D timing")
    app = AppTest.from_function(_panel, default_timeout=15)
    app.session_state.data = data
    app.run()
    _widget(app.checkbox, "Did this risk persist in the same holdings?").check().run()
    assert _table(app, TITLE) == [["Repeat twice", "FICT", "30.00%"], ["Toward saved", "MOCK", "50.00%"]]
    compare_title = "Opposing evidence for the same business link"
    assert [r[-1] for r in _table(app, compare_title)] == ["Repeat", "Repeat", "Repeat", "Saved"]
    assert len(app.get("link_button")) == 12
    _widget(app.checkbox, "Challenge this shared explanation with the opposing results").check().run()
    assert _widget(app.text_input, "Shared explanation to question").value == data["groups"][0].event
    _widget(app.text_input, "Competing explanation").set_value("Timing changes independently.").run()
    assert not calls
    _widget(app.button, "Ask this Mac about the opposing results").click().run()
    assert len(calls[0]["passages"]) == 4
    assert all(s not in str(calls[0]) for s in ("FICT", "MOCK", "sec.gov", "30.00%", "480.00", "440.00", "150.00"))
    assert any("Question about MOCK for the quarter ended 2025-09-30" in w.value for w in app.text)
    assert app.session_state.data == original
    _widget(app.radio, "Test persistence in").set_value("Common equity").run()
    assert _table(app, TITLE) == [["Unknown", "FICT, MOCK", "80.00%"]]
    assert not _table(app, compare_title) and not app.text_input and len(calls) == 1
