"""Keep what was recorded at the sales lock separate from later guidance or withdrawals."""
from dataclasses import replace
from fractions import Fraction

from streamlit.testing.v1 import AppTest

from src import holdings_filing_decision as decision, holdings_reporting_board as board
from test_holdings_filing_impact import KEY, PERIOD, _ready, _table, _widget, window
from test_holdings_reporting_board import _navigate


def _guides(key):
    first = decision.guidance.Guidance(*key, *PERIOD, "Revenues", "2026-02-01", "108.80", "115", False,
                                       "Synthetic first range.", "https://example.org/first", "2026-03-14T12:00:00Z")
    second = replace(first, published="2026-03-19", low="120", high="130", saved_at="2026-03-20T00:00:00Z",
                     wording="Synthetic revision.", source="https://example.org/second")
    return first, second


def test_strict_lock_boundaries_withdrawal_and_unrounded_review_rules(monkeypatch):
    profile, context, history, entries, _ = _ready(monkeypatch)
    item = window.readings(profile, entries, PERIOD, context, history, {})[KEY]
    first, second = _guides(KEY)
    at_filing = replace(second, saved_at=item.stamp.isoformat())
    held = decision.references(item, [first, at_filing])
    assert held[-1].source == first and held[-1].rule(item.entry) == "Would stay quiet"
    assert held[-1].compare(Fraction("115"))[1] == "Inside"
    assert replace(held[-1], low=Fraction("108.799")).rule(item.entry) == "Depends on amount"
    late = replace(first, saved_at=item.entry.saved_at)
    assert [c.label for c in decision.references(item, [late]) if c.source] == ["Later guidance before filing"]
    withdrawn = replace(second, low="", high="", withdrawn=True)
    last = decision.references(item, [first, withdrawn])[-1]
    assert last.rule(item.entry) == "—" and last.compare(Fraction(117))[0] == "Withdrawn"
    assert not any(c.source for c in decision.references(item, _guides(profile.positions[1].identity)))


def test_overview_opens_selected_report_with_decision_rule_and_both_recording_dates(tmp_path, monkeypatch):
    profile, context, history, entries, capture = _ready(monkeypatch)
    key = profile.positions[1].identity
    capture(key, 104)
    guides = _guides(key)
    monkeypatch.setattr(decision.guidance, "saved_guidance", lambda root: (guides, "test"))
    from src import holdings_expectations
    monkeypatch.setattr(holdings_expectations, "expectations", lambda root: (tuple(entries), "test"))
    app = AppTest.from_function(_navigate, default_timeout=25)
    app.session_state.inputs = profile, context, history, entries, tmp_path
    app.run()
    _widget(app.checkbox, board.OPEN).check().run()
    _widget(app.selectbox, "Continue research for").select(key).run()
    _widget(app.button, "Review MOCK · 2026-03-31").click().run()
    assert not app.exception and _widget(app.selectbox, "Inspect a filing and its model").value == key
    rows = _table(app, decision.TITLE)
    assert rows[0][1:4] == ["$110.00", "Below", "−$6.00"]
    assert rows[-2][-1] == "Depends on amount" and rows[-1][3] == "−$16.00"
    assert any("Review condition met" in t.value for t in app.text)
    assert any("Synthetic revision" in t.value for t in app.text)
    _widget(app.selectbox, "Inspect a filing and its model").select(KEY).run()
    assert _table(app, decision.TITLE)[0][1:4] == ["$114.00", "Above", "+$3.00"]
    assert not any("Synthetic revision" in t.value for t in app.text)
