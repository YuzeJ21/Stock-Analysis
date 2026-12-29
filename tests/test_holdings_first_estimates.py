"""Separate prospective saves against retained fictional 10-Qs."""
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

import pytest
from streamlit.testing.v1 import AppTest

from src import holdings_first_estimates as first, holdings_expectations as final
from src.online_research_context_store import _snapshot
from test_holdings_business_review import _widget
from test_holdings_earnings_review import _prior_year
from test_holdings_expectations import BEFORE, ENTRY, _held, _record
from test_holdings_fundamentals import KEY, FICT, NOW, _context
from test_holdings_profile import _load, _path


def _panel():
    import streamlit as st
    from src.holdings_expectations import render_expectations, _now

    s = st.session_state
    s["hp-expectations"] = True
    render_expectations(st, (s.company,), s.get("snapshots", {}), today=_now().date(), profile_key="local",
                        inventories=s.get("inventories", {}), project_root=s.root, checks=s.get("checks", {}),
                        confirmed=True, profile=s.sheet, coverage=s.get("coverage", {}))


def _open(root, sheet):
    app = AppTest.from_function(_panel, default_timeout=15)
    app.session_state.root = root
    app.session_state.company = FICT
    app.session_state.sheet = sheet
    app.run()
    assert not app.exception
    return app


def _text(app):
    assert not app.exception
    return "\n".join(w.value for w in [*app.text, *app.markdown, *app.caption, *app.warning])


def test_first_pass_to_final_lock_then_checked_result_and_missing_refresh(tmp_path, monkeypatch):
    sheet = _load(tmp_path, _held(tmp_path))
    original = _path(tmp_path).read_bytes()
    now = BEFORE
    monkeypatch.setattr(final, "_now", lambda: now)
    app = _open(tmp_path, sheet)
    _widget(app.checkbox, "Record a first estimate before reviewing feedback").check().run()
    assert not any(w.label == "Save my expectation" for w in app.button)
    app.date_input[0].set_value(date.fromisoformat(ENTRY.start))
    app.date_input[1].set_value(date.fromisoformat(ENTRY.end)).run()
    app.text_input[0].set_value("0")
    app.text_input[1].set_value("Renewals delayed.")
    _widget(app.button, "Save first estimate privately").click().run()
    assert "Renewals delayed." in _text(app) and "Final forecast" in _text(app)
    assert _widget(app.text_input, "My expectation in full USD").value == ""
    assert not final.expectations(tmp_path)[0]
    row, = first.first_estimates(tmp_path)[0]
    now += timedelta(hours=2)
    _widget(app.text_input, "My expectation in full USD").set_value("11")
    _widget(app.button, "Save my expectation").click().run()
    assert "Awaiting close" in _text(app)
    assert final.expectations(tmp_path)[0][0].usd == "11"
    now = NOW
    ctx = _context(_prior_year)
    app = _open(tmp_path, sheet)
    app.session_state.snapshots = {KEY: _snapshot(ctx)}
    app.session_state.inventories = {KEY: ctx["filing_inventory"]}
    app.session_state.coverage = {KEY: "Checked"}
    app.session_state.checks = {KEY: dict(filing_status="checked", filing_success_at=ctx["observed_at"])}
    app.run()
    text = _text(app)
    assert "1 of 1 first estimates scored · 1 closer" in text
    assert "Absolute error USD 13 → 2" in text and "Final error reduction vs prior year USD +2" in text
    app.session_state.coverage = {KEY: "Incomplete"}
    app.run()
    assert "0 of 1 first estimates scored" in _text(app) and "Error reduction USD" not in _text(app)
    assert first.first_estimates(tmp_path)[0] == (row,) and _path(tmp_path).read_bytes() == original


def test_reject_late_firsts_duplicate_families_stale_sheets_and_wrong_basis(tmp_path, monkeypatch):
    sheet = _load(tmp_path, _held(tmp_path))
    now = BEFORE
    monkeypatch.setattr(final, "_now", lambda: now)

    def capture(basis, revision=sheet.revision, locks=None):
        return first._save(tmp_path, revision, first.first_estimates(tmp_path)[1], locks, KEY, ENTRY.start,
                           ENTRY.end, basis, "-1", "Temporary costs.")

    with pytest.raises(ValueError):
        capture("Revenues", revision="stale")
    row = capture("Revenues")
    now += timedelta(minutes=1)
    with pytest.raises(ValueError):
        capture("SalesRevenueNet")
    _record(tmp_path)
    with pytest.raises(ValueError):
        capture(ENTRY.basis, locks=final.expectations(tmp_path)[1])
    with pytest.raises(ValueError):
        capture("ProfitLoss", locks=final.expectations(tmp_path)[1])
    assert first.first_estimates(tmp_path)[0] == (row,)
    assert first._comparison(row, replace(ENTRY, basis="SalesRevenueNet"), None, FICT, None, None, NOW)[1] is None
    assert first._comparison(row, replace(ENTRY, basis=row.basis), None, FICT, None, None, NOW)[0] == (
        "No earlier timestamp")


@pytest.mark.parametrize("start,lock,reported,direction,closest", [
    ("100", "140", "119", "Overshot", "Half"),
    ("140", "100", "121", "Overshot", "Half"),
    ("-1.00", "-1.01", "-1.005", "Overshot", "Half"),
    ("-15", "5", "-10", "Overshot", "Tie"),
    ("-15", "5", "0", "Overshot", "Tie"),
    ("0", "-10", "-9", "Overshot", "Final"),
    ("10", "20", "11", "Overshot", "First"),
    ("0", "-10", "-15", "Stopped short", "Final"),
    ("30", "15", "30", "First exact", "First"),
    ("30", "15", "15", "Final exact", "Final"),
    ("30", "15", "31", "Moved away", "First"),
])
def test_fixed_half_revision_preserves_direction_and_ties(start, lock, reported, direction, closest):
    replay = first.RevisionReplay(Decimal(start), Decimal(lock), Decimal(reported))
    assert (replay.direction, replay.closest) == (direction, closest)
    assert replay.half * 2 == Decimal(start) + Decimal(lock)


def test_recalling_a_lesson_can_reverse_apparent_progress_against_saved_first(tmp_path, monkeypatch):
    from src import holdings_estimate_outcomes as lessons
    from test_holdings_business_review import _table
    from test_holdings_estimate_accuracy import FIRST, FUTURE
    from test_research_outcome_review import _outcome

    sheet = _load(tmp_path, _held(tmp_path))
    now = BEFORE - timedelta(days=2)
    monkeypatch.setattr(final, "_now", lambda: now)
    initial = first._save(tmp_path, sheet.revision, None, None, KEY, ENTRY.start, ENTRY.end, ENTRY.basis,
                          "12", "Seasonal recovery.")
    ctx = _context(_prior_year)
    inventory = ctx["filing_inventory"]
    lesson = _outcome(ticker=KEY[0], profile_key="local", reviewed_at="2025-06-29T09:00:00Z",
                      observation_start="2025-01-01T00:00:00Z", observation_end="2025-06-27T00:00:00Z",
                      source_published_at="2025-05-01T09:00:00Z", learning="Check churn before revising.")
    source = next(r for r in inventory["periods"]["quarterly"] if r["period_end"] == FIRST.end)
    prior = final.MatchedEstimate(FIRST, Decimal("-9")), lesson, source["source_url"]
    lock = replace(ENTRY, lesson_ref=lessons.lesson_reference(lesson), before_lesson_usd="1",
                   lesson_change="Allowed for customer losses.")
    rows = [FIRST, lock]
    now = NOW
    monkeypatch.setattr(final, "expectations", lambda root: (rows, None))
    monkeypatch.setattr(lessons, "_previous_lesson", lambda *a, **kw: prior)
    app = _open(tmp_path, sheet)
    app.session_state.snapshots = {KEY: _snapshot(ctx)}
    app.session_state.inventories = {KEY: inventory}
    app.session_state.coverage = {KEY: "Checked"}
    app.session_state.checks = {KEY: dict(filing_status="checked", filing_success_at=ctx["observed_at"])}
    app.run()
    history = "Forecast changes by lesson and starting point"
    result, = _table(app, history)
    assert result[-4:] == ["Between saves", "-2", "+9", "Closer only vs recall"]
    assert "A revision looked helpful" in _text(app)
    replay = "Half revisions across holdings"
    row, = _table(app, replay)
    assert row[-6:] == ["Moved away", "$11.00", "$1.00", "$2.00", "$3.00", "First"]
    assert "Between saves · 1 changed · 0 overshot · 0 closer at half" in _text(app)
    _widget(app.date_input, "Quarter starts").set_value(date.fromisoformat(FUTURE.start))
    _widget(app.date_input, "Quarter ends").set_value(date.fromisoformat(FUTURE.end)).run()
    title = "Earlier forecasts using this lesson"
    assert _table(app, title) == [result]
    draft = "Half revisions using this lesson"
    assert _table(app, draft) == [row]
    assert "What supports the direction of this revision" in _text(app)
    rows[-1] = replace(lock, before_lesson_usd="")
    app.run()
    assert _table(app, title)[0][-3:] == ["-2", "—", "No recalled amount"]
    assert "A revision looked helpful" not in _text(app)
    assert _table(app, draft) == [row]
    rows[-1] = replace(lock, usd="14")
    app.run()
    assert _table(app, draft)[0][-6:] == ["Overshot", "$13.00", "$1.00", "$0.00", "$1.00", "Half"]
    assert "What supports the full size of this revision" in _text(app)
    rows[-1] = replace(lock, usd="12")
    app.run()
    assert not _table(app, draft) and not _table(app, replay)
    assert "1 unchanged" in _text(app)
    rows[-1] = lock
    monkeypatch.setattr(lessons, "_previous_lesson", lambda *a, **kw: None)
    app.run()
    assert not _table(app, title) and not _table(app, history)
    assert not _table(app, draft) and not _table(app, replay)
    assert first.first_estimates(tmp_path)[0] == (initial,)
