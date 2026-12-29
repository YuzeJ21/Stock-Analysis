"""Start with the full current basket even before every holding has model history or a sales lock."""
from dataclasses import replace

from streamlit.testing.v1 import AppTest

import test_holdings_reporting_window as season
from src import holdings_expectations, holdings_intelligence, holdings_reporting_board as board, holdings_review_ui
from src.holdings_profile import load_position_profile, save_positions
from test_holdings_business_review import _table, _widget
from test_holdings_open_benchmark import _data
from test_holdings_reporting_window import KEY, _during_season, window
from test_holdings_review_ui import _NOW, _open, portfolio as portfolio


def test_open_next_quarter_missing_history_and_ambiguous_locks_stay_distinct(monkeypatch):
    profile, context, history, entries = _data(monkeypatch)
    other = profile.positions[1].identity
    rows = board.board(profile, entries, history, context, {})
    assert len(rows) == 4 and rows[KEY].opened.period == ("2026-01-01", "2026-03-31")
    assert rows[other].opened.period == rows[KEY].opened.period and rows[other].opened != rows[KEY].opened
    assert not board.board(replace(profile, confirmed=False), entries, history, context, {})
    assert not board.board(profile, None, history, context, {})
    assert board.board(profile, [], history, context, {})[KEY].step == "Prepare a forecast"
    assert board.board(profile, [*entries, entries[-1]], history, context, {})[other].step == "Check the open lock"
    history[KEY] = []
    row = board.board(profile, entries, history, context, {})[KEY]
    assert not row.target and row.step == "Review annual filing"


def test_overview_selects_pending_holding_directly_and_rechecks_freshness(tmp_path, portfolio, monkeypatch):
    tracked, checks = portfolio
    before = load_position_profile("local", tracked, project_root=tmp_path)
    profile = save_positions("local", tracked, before.positions, project_root=tmp_path, as_of=before.as_of,
                             confirmed=True)
    monkeypatch.setattr(season, "NOW", _NOW)
    _, context, versions, entries, _ = _during_season(monkeypatch)
    for key, fields in context["checks"].items():
        checks[key].update(fields, last_split=None, price_status="stale")

    def research(warn, issuers, scope, *, history=None):
        if history is not None:
            history.update(versions)
        return {k: saves[0] for k, saves in versions.items()}, context["inventories"], set()

    monkeypatch.setattr(holdings_review_ui, "_saved_research", research)
    monkeypatch.setattr(holdings_intelligence, "overview_expectations", lambda *a: entries)
    monkeypatch.setattr(holdings_expectations, "expectations", lambda root: (tuple(entries), "test"))
    app = _open(tmp_path)
    _widget(app.checkbox, board.OPEN).check().run()
    rows = _table(app, board.TITLE)
    assert len(rows) == len(profile.positions) and rows[0][-1] == "Reconcile reported sales"
    assert rows[1][-1] == "Review pending estimate"
    assert all("Refresh filing check" in r for r in rows[2:])
    other = profile.positions[1].identity
    _widget(app.selectbox, "Continue research for").select(other).run()
    _widget(app.button, "Review MOCK · 2026-03-31").click().run()
    assert _widget(app.selectbox, "Trace a reported or pending forecast").value == "MOCK"
    assert _table(app, window.DETAIL)[1][1] == "Pending"
    checks[other]["filing_comparison_incomplete"] = True
    app.run()
    assert not _table(app, window.DETAIL) and any("reporting window changed" in w.value for w in app.warning)
    app.radio(key="hp-section").set_value("Overview").run()
    _widget(app.checkbox, board.OPEN).check().run()
    assert _table(app, board.TITLE)[1][-1] == "Refresh filing check"
    _widget(app.selectbox, "Continue research for").select(other).run()
    _widget(app.button, "MOCK · Forecasts").click().run()
    assert not app.exception and app.session_state["hp-section"] == "Financials"
    assert app.session_state["hp-expectation-issuer"] == other


def _navigate():
    import streamlit as st
    from src import holdings_daily_window, holdings_reporting_board

    profile, context, history, entries, root = st.session_state.inputs
    if target := st.session_state.get("hp-reporting-review"):
        holdings_daily_window.render(st, target, profile, root, history, context, {})
    else:
        holdings_reporting_board.render(st, profile, entries, history, context)


def test_open_handoff_pins_the_selected_name_and_cannot_replace_a_lost_lock(tmp_path, monkeypatch):
    profile, context, history, entries = _data(monkeypatch)
    monkeypatch.setattr(holdings_expectations, "expectations", lambda root: (tuple(entries), "test"))
    app = AppTest.from_function(_navigate, default_timeout=25)
    app.session_state.inputs = (profile, context, history, entries, tmp_path)
    app.run()
    _widget(app.checkbox, board.OPEN).check().run()
    _widget(app.selectbox, "Continue research for").select(profile.positions[1].identity).run()
    _widget(app.button, "Compare open MOCK forecast").click().run()
    assert not app.exception and _widget(app.selectbox, "Inspect an open estimate").value == "MOCK"
    entries.pop()
    app.run()
    assert any("open forecast changed" in w.value for w in app.warning) and not app.selectbox
