"""Annual gains can come from worse forecasts that offset unrelated mistakes."""
from dataclasses import replace
from decimal import Decimal
from fractions import Fraction

import pytest
from streamlit.testing.v1 import AppTest

from src import holdings_estimate_benchmark as benchmark
from src.holdings_completed_forecasts import completed_scores
from src.holdings_forecast_offsets import TITLE, replay
from src.holdings_profile import Position, PositionProfile
from test_holdings_business_review import _table, _widget
from test_holdings_completed_forecasts import _app, _case, KEY


def _first(entry):
    return replace(entry, start="2025-01-01", end="2025-03-31", usd="117", saved_at="2025-03-20T12:00:00Z")


def test_only_same_model_and_unreleased_results_can_be_combined(monkeypatch):
    context, saves, second = _case(monkeypatch)
    rows, issue = completed_scores(KEY, [_first(second), second], saves, context, {}, "test")
    assert not issue and len(rows) == 2
    first, last = rows
    # The second forecast was locked one day after the first quarter's filing.
    with pytest.raises(ValueError, match="already|public"):
        replay(rows)
    with pytest.raises(ValueError, match="distinct"):
        replay([first, first])
    with pytest.raises(ValueError, match="model save"):
        replay([first, replace(last, saved="2025-04-03T00:00:00Z")])
    with pytest.raises(ValueError, match="remaining sales"):
        replay([replace(last, closing=replace(last.closing, target=Decimal("180")))])
    model, mine, *_ = replay([last])
    assert model.annual - mine.annual == model.quarters - mine.quarters == Fraction("10.20")
    assert model.offset == mine.offset
    # Neither a cent rounding boundary nor a repeating share changes which side improved.
    fractional = replace(first, original=Fraction(35099, 300))
    model, mine, *_ = replay([fractional])
    assert model.quarters - mine.quarters == Fraction(-1, 300)
    assert model.annual - mine.annual == model.quarters - mine.quarters + mine.offset - model.offset


def test_explain_offset_only_gain_and_reconcile_a_combined_replay(tmp_path, monkeypatch):
    context, saves, entry = _case(monkeypatch)
    entries = _first(entry), replace(entry, saved_at="2025-04-25T12:00:00Z")
    monkeypatch.setattr(benchmark.forecasts, "expectations", lambda root: (entries, ""))
    app = AppTest.from_function(_app, default_timeout=20)
    profile = PositionProfile((Position(*KEY, 1),), "2026-10-29", True, (), "test")
    app.session_state["args"] = profile, tmp_path, {KEY: saves}, context
    app.run()
    app.radio(key="hp-benchmark-year").set_value("Latest completed 10-K").run()
    assert not _table(app, TITLE)
    _widget(app.checkbox, "Would using my estimate have improved annual sales accuracy?").check().run()
    assert [r[-1] for r in _table(app, TITLE)] == ["−$8.20", "+$16.40", "+$8.20"]
    assert any("opposite errors cancelled" in c.value for c in app.caption)
    _widget(app.multiselect, "Include other quarters using this same saved model").set_value(["2025-06-30"]).run()
    assert [r[-1] for r in _table(app, TITLE)] == ["+$2.00", "+$9.20", "+$11.20"]
    assert _table(app, "Annual sales with the selected forecasts")[-2:] == [
        ["All other sales", "Held fixed", "$217.60", "$217.60", "$230.00"],
        ["Full year", "2025-12-31", "$435.20", "$453.60", "$450.00"]]
    assert not any("opposite errors cancelled" in c.value for c in app.caption)
    assert len(app.get("link_button")) == 6
    app.radio(key="hp-benchmark-year").set_value("Current").run()
    assert not _table(app, TITLE)
