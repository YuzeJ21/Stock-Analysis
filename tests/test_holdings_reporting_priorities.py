"""Route the most relevant original filing directly, even when its stock is listed second."""
from dataclasses import replace
from decimal import Decimal

from streamlit.testing.v1 import AppTest

from src import holdings_reporting_board as board, holdings_shared_theses as shared
from src.holdings_profit_test import DETAIL
from test_holdings_filing_impact import KEY, PERIOD, _ready, _table, _widget, benchmark, window
from test_holdings_reporting_board import _navigate


def test_review_rule_leads_then_quiet_profit_conflict_and_overlapping_signals_count_once(tmp_path, monkeypatch):
    profile, context, history, entries, capture = _ready(monkeypatch)
    key = profile.positions[1].identity
    capture(key, 104)
    monkeypatch.setattr(benchmark.forecasts, "expectations", lambda root: (tuple(entries), "test"))
    values = {p.ticker: Decimal(v) for p, v in zip(profile.positions, (35, 25, 30, 10), strict=True)}
    monkeypatch.setattr(shared, "_prices", lambda *a: (values, "2026-05-04"))
    app = AppTest.from_function(_navigate, default_timeout=25)
    app.session_state.inputs = profile, context, history, entries, tmp_path
    app.run()
    _widget(app.checkbox, board.OPEN).check().run()
    rows = _table(app, board.TITLE)
    assert rows[0][4:7] == ["Above both", "Below both", "Quiet"]
    assert rows[1][4:7] == ["Below both", "Below both", "Triggered"]
    assert _widget(app.selectbox, "Continue research for").value == key
    assert any("60.00% of stocks" in t.value for t in app.text)
    entries[1] = replace(entries[1], review_when="Above", review_usd="116")
    app.run()
    assert _widget(app.selectbox, "Continue research for").value == key
    assert any("60.00% of stocks" in t.value for t in app.text)
    context["checks"][key]["filing_comparison_incomplete"] = True
    app.run()
    assert _widget(app.selectbox, "Continue research for").value == KEY
    assert any("35.00% of stocks" in t.value for t in app.text)
    _widget(app.button, "Review FICT · 2026-03-31").click().run()
    assert _table(app, DETAIL)[0][1] == "$11.40"
    capture(KEY, 106)
    app.run()
    assert not _table(app, DETAIL) and any("reporting window changed" in w.value for w in app.warning)


def test_an_older_result_and_a_stale_pending_check_do_not_become_current_flags(monkeypatch):
    profile, context, history, entries, _ = _ready(monkeypatch)
    readings = window.readings(profile, entries, PERIOD, context, history, {})
    key = profile.positions[1].identity
    readings[key] = replace(readings[key], stamp=readings[KEY].stamp)
    monkeypatch.setattr(board, "readings", lambda *a: readings)
    rows = board.board(profile, entries, history, context, {})
    assert rows[key].step == "Refresh filing check" and not rows[key].target
    assert rows[KEY].outcome.opposite and rows[KEY].outcome.priority == 1
    inv = context["inventories"][KEY]
    newer = dict(inv["latest"]["quarterly"], period_end="2026-06-30")
    assert not board.finding(readings[KEY], dict(inv, latest={"quarterly": newer}))
    assert not board.finding(readings[KEY], dict(inv, metadata_gaps=[{"period_end": None}]))
