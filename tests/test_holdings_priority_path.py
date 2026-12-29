"""Synthetic first and last reports agree, even though the middle one reversed both conditions."""
from copy import deepcopy
from dataclasses import replace
import json

from streamlit.testing.v1 import AppTest

from src import holdings_passage_review as local, holdings_research_priority as memory
from src.holdings_candidate_history import matched, series
from src.holdings_priority_history import replay
from src.holdings_priority_path import intervening, trajectory, TITLE
from src.holdings_profile import PositionProfile, Position
from test_holdings_business_review import _table, _widget
from test_holdings_candidate_history import _record, _history, _NOW, OTHER, FICT, KEY


def _reports():
    def change(facts, filings):
        _history(facts, filings)
        for row, x in zip(facts["Revenues"]["units"]["USD"], (90, 135, 120)):
            row["val"] = x

    records = (_record(change, OTHER), _record(_history))
    pairs = matched(series((OTHER.ticker, OTHER.sec_cik), records[0], _NOW), series(KEY, records[1], _NOW))
    first = memory.ChallengedPriority(*pairs[2], FICT.ticker, "Demand may weaken.", "Revenue growth",
                                        True, "2025-12-17", "", "2025-05-05T12:00:00Z",
                                        "Margins may hold up.", "Operating margin")
    last = memory.Priority(*pairs[0], FICT.ticker, "Check volumes.", first.metric, True, "2025-12-18",
                           "Follow mix.", "2025-11-06T12:00:00Z")
    return records, pairs, first, last


def test_no_middle_signal_across_a_save_a_correction_or_overlapping_acceptances():
    _, pairs, first, last = _reports()
    end, middle, start = pairs

    def review(history, checked=pairs):
        return [intervening(i, checked) for i in replay(history, end, checked, _NOW)]

    assert review([first]) == [middle]
    assert review([first, last]) == [middle, None]
    mid_save = replace(last, candidate=middle[0], holding=middle[1], saved_at="2025-08-15T12:00:00Z")
    assert review([first, mid_save, last]) == [None, None, None]
    assert review([first], (end, start)) == [None]
    assert review([replace(first, saved_at=middle[1].accepted)]) == [None]
    crossed = (replace(middle[0], accepted=end[1].accepted), middle[1])
    assert review([first], (end, crossed, start)) == [None]
    assert review([first], (end, middle, (replace(start[0], source=start[0].prior_source), start[1]))) == [None]
    assert trajectory([1, 0, 1], True) == "Lapsed then returned"
    assert trajectory([0, -1, 0], False) == "Appeared then cleared"
    assert trajectory([1, None, 1], True) == "Incomplete"


def _panel():
    import streamlit as st
    from src.holdings_priority_history import render

    records, end, prior, profile, companies, now = st.session_state.data
    render(st, prior, end, records, companies, {}, profile, now, "test")


def test_trace_both_reversals_and_question_only_dated_reports_then_withdraw_on_changed_history(monkeypatch):
    records, pairs, first, last = _reports()
    profile = PositionProfile((Position(*KEY, 1),), "2026-10-29", True, (), "test")
    calls = []
    monkeypatch.setattr(local, "_run_swift", lambda packet: calls.append(json.loads(packet)) or "B timing")
    app = AppTest.from_function(_panel, default_timeout=15)
    data = records, pairs[0], (first, last), profile, (OTHER, FICT), _NOW
    original = deepcopy(data)
    app.session_state.data = data
    app.run()
    _widget(app.checkbox, "Review earlier research decisions for this pair").check().run()
    a, b = _table(app, TITLE)
    assert a[3:] == ["−10.00 pp", "+15.00 pp", "−10.00 pp", "Appeared then cleared"]
    assert b[3:] == ["+1.11 pp", "−1.11 pp", "+0.83 pp", "Lapsed then returned"]
    assert len(app.get("link_button")) == 12
    _widget(app.checkbox, "Question both explanations across these reports").check().run()
    assert not calls and _widget(app.text_input, "Earlier reason for prioritizing this company").value == first.why
    _widget(app.button, "Ask this Mac about the change in direction").click().run()
    assert any("Question about the reports ending 2025-06-30" in t.value for t in app.text)
    assert all(word not in str(calls[0]) for word in ("MOCK", "FICT", "sec.gov", last.why, last.lesson))
    assert app.session_state.data == original
    changed = replace(records[0], saves=records[0].saves + _record(_history, OTHER).saves)
    app.session_state.data = ((changed, records[1]), *data[1:])
    app.run()
    assert not app.exception and not _table(app, TITLE) and not app.text_input and len(calls) == 1
