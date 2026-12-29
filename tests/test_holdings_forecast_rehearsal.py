"""Practice a past forecast without giving the model, or the exercise, the later result."""
from datetime import datetime, timezone
import json

from streamlit.testing.v1 import AppTest

from src import holdings_expectations as final, holdings_first_estimates as initial, holdings_passage_review as local
from src.online_research_context_store import _snapshot
from test_holdings_business_review import _table, _widget
from test_holdings_earnings_review import _prior_year
from test_holdings_expectations import ENTRY, BEFORE, _held
from test_holdings_first_estimates import _text
from test_holdings_fundamentals import FICT, KEY, NOW, _context
from test_holdings_profile import _load
from test_holdings_review_ui import _open, _section, portfolio as portfolio


def _panel():
    import streamlit as st
    from src.holdings_forecast_rehearsal import render
    s = st.session_state
    render(st, s.root, (s.company,), s.snapshots, s.inventories, s.checks, s.coverage, (), s.now, s.sheet)


def _exercise(tmp_path, monkeypatch, month, *, first_at=BEFORE):
    sheet = _load(tmp_path, _held(tmp_path))
    clock = first_at
    monkeypatch.setattr(final, "_now", lambda: clock)
    initial._save(tmp_path, sheet.revision, None, None, KEY, ENTRY.start, ENTRY.end, ENTRY.basis, "9", "First reason.")
    clock = datetime(2025, month, 8, tzinfo=timezone.utc)
    final._save(tmp_path, (KEY,), None, KEY, ENTRY.start, ENTRY.end, ENTRY.basis, "12", reason="Sealed final view.")
    clock = NOW
    app = AppTest.from_function(_panel, default_timeout=12)
    for field, value in dict(root=tmp_path, sheet=sheet, company=FICT, now=NOW).items():
        app.session_state[field] = value
    ctx = _context(_prior_year)
    app.session_state.snapshots = {KEY: _snapshot(ctx)}
    app.session_state.inventories = {KEY: ctx["filing_inventory"]}
    app.session_state.coverage = {KEY: "Checked"}
    app.session_state.checks = {KEY: dict(filing_status="checked", filing_success_at=ctx["observed_at"])}
    app.run()
    _widget(app.checkbox, "Replay a past estimate with the outcome hidden").check().run()
    return app


def test_replay_preserves_unaided_answer_and_limits_optional_challenge(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(local, "_run_swift", lambda payload: calls.append(json.loads(payload)) or "B timing")
    app = _exercise(tmp_path, monkeypatch, 8)
    saved = final.expectations(tmp_path), initial.first_estimates(tmp_path)
    assert "First reason." in _text(app) and "After first estimate" in _text(app)
    assert "Sealed final view" not in _text(app) and "$13.00" not in _text(app) and not app.get("html")
    assert len(app.get("link_button")) == 2
    _widget(app.text_input, "My replay estimate in USD").input("0").run()
    _widget(app.button, "Keep my answer before a challenge").click().run()
    assert "My replay estimate · $0.00" in _text(app) and not calls
    _widget(app.text_input, "My explanation for this exercise").input("Costs rose.")
    _widget(app.text_input, "My alternative for this exercise").input("Volume declined.").run()
    _widget(app.button, "Challenge my replay using earlier filings only").click().run()
    assert "Check observation B" in _text(app) and "Sealed final view" not in _text(app)
    assert calls == [dict(assumption="Costs rose.", alternative="Volume declined.", passages=[
        dict(id="A", date="2024-11-01", text="NetIncomeLoss · 2024-07-01 to 2024-09-30 · Reported $17.00."),
        dict(id="B", date="2025-08-01", text="NetIncomeLoss · 2025-04-01 to 2025-06-30 · Reported $0.00."),
    ])]
    _widget(app.text_input, "Reconsidered amount in USD (optional)").input("14")
    _widget(app.button, "Reveal my original forecast and filed result").click().run()
    assert "Sealed final view" in _text(app)
    assert _table(app, "Replay against the same filed result") == [
        ["Saved first", "$9.00", "+$4.00", "$4.00"], ["Replay", "$0.00", "+$13.00", "$13.00"],
        ["Replay after review", "$14.00", "−$1.00", "$1.00"], ["Original final", "$12.00", "+$1.00", "$1.00"]]
    assert saved == (final.expectations(tmp_path), initial.first_estimates(tmp_path))
    app.session_state.coverage = {}
    app.run()
    assert "Need a current verified result" in _text(app) and "Sealed final view" not in _text(app)
    assert "hp-rehearsal-response" not in app.session_state and len(calls) == 1


def test_equal_first_save_and_acceptance_are_not_ordered(tmp_path, monkeypatch):
    stamp = datetime(2025, 8, 1, 12, tzinfo=timezone.utc)
    app = _exercise(tmp_path, monkeypatch, 8, first_at=stamp)
    assert "Same timestamp · order unknown" in _text(app)


def test_replay_excludes_adjacent_quarter_filed_after_lock_and_rejects_changed_evidence(tmp_path, monkeypatch):
    app = _exercise(tmp_path, monkeypatch, 7)
    assert "2024-09-30" in _text(app) and "Previous quarter" not in _text(app)
    assert len(app.get("link_button")) == 1
    _widget(app.text_input, "My replay estimate in USD").input("19").run()
    _widget(app.button, "Keep my answer before a challenge").click().run()
    app.session_state.snapshots = {KEY: _snapshot(_context())}
    app.run()
    assert "Need a current verified result" in _text(app)
    assert not app.button and "hp-rehearsal-response" not in app.session_state


def test_financials_isolates_replay_from_statements_and_earnings(tmp_path, portfolio, monkeypatch):
    from src.holdings_profile import save_positions
    from test_holdings_watchlist_fit import _shared_filing_setup, _research
    profile, _, first, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="checked")
    tracked, _ = portfolio
    sheet = save_positions("local", tracked, profile.positions[:1], project_root=tmp_path, as_of=profile.as_of)
    records[first] = _research(first, _context(_prior_year), stamp)
    clock = BEFORE
    monkeypatch.setattr(final, "_now", lambda: clock)
    initial._save(tmp_path, sheet.revision, None, None, first, ENTRY.start, ENTRY.end, ENTRY.basis, "9", "First reason.")
    clock = datetime(2025, 8, 8, tzinfo=timezone.utc)
    final._save(tmp_path, (first,), None, first, ENTRY.start, ENTRY.end, ENTRY.basis, "12", reason="Sealed final view.")
    clock = NOW
    app = _open(tmp_path)
    _section(app, "Financials")
    choice = "Replay a past estimate with the outcome hidden"
    assert any(e.label == "My quarterly expectations" for e in app.expander)
    _widget(app.checkbox, choice).check().run()
    assert "First reason." in _text(app) and "Sealed final view" not in _text(app)
    assert not any(e.label == "My quarterly expectations" for e in app.expander)
    assert not any("Direct quarter" in str(w.options) for w in app.radio)
    _widget(app.checkbox, choice).uncheck().run()
    assert any(e.label == "My quarterly expectations" for e in app.expander)
