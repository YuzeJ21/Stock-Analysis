"""A recovering margin does not imply higher dollar profit or a recovered cumulative shortfall."""
from dataclasses import replace
from fractions import Fraction

from streamlit.testing.v1 import AppTest

from src import holdings_profit_followup as follow
from test_holdings_completed_forecasts import KEY, Position, PositionProfile, _app, _case, benchmark
from test_holdings_filing_impact import _open, _table, _widget
from test_holdings_forecast_offsets import _first
from test_holdings_revision_evidence import _follow_up


def test_sales_decline_can_hide_a_partial_then_complete_margin_recovery(tmp_path, monkeypatch):
    data, _, item = _follow_up(monkeypatch, (70, 40))
    changes = tuple(follow.series(item.result))
    assert [c.margin_effect for c in changes] == [Fraction("-3.7"), 1, 4]
    assert all(c.income-c.earlier == c.sales_effect+c.margin_effect < 0 for c in changes)
    assert "shortfall remains" in follow.verdict(Fraction("-3.7"), 1, Fraction("-2.7"))
    assert "erased" in follow.verdict(1, -1, 0)
    app = _open(tmp_path, monkeypatch, data)
    _widget(app.checkbox, follow.OPEN).check().run()
    rows = _table(app, follow.TITLE)
    assert rows[0][3:] == ["+$1.70", "−$3.70", "−$2.00", "−$3.70"]
    assert rows[1][3:] == ["−$5.00", "+$1.00", "−$4.00", "−$2.70"]
    assert rows[2][3:] == ["−$9.00", "+$4.00", "−$5.00", "+$1.30"]
    assert any("offset the original shortfall" in t.value for t in app.text)
    assert len([b for b in app.get("link_button") if "Check operating result" in b.proto.label]) == 6
    score = item.result
    (old, new), last = score.following
    held = replace(new, period=replace(new.period, facts={"revenue": new.period.facts["revenue"]}))
    for pair in ((old, held), last, (old, replace(new, accepted_at=score.report.accepted_at)),
                 (replace(old, identity=("MOCK", KEY[1])), new)):
        assert len(tuple(follow.series(replace(score, following=(pair, last))))) == 1


def test_completed_year_stops_on_missing_profit_without_changing_the_original_score(tmp_path, monkeypatch):
    context, saves, entry = _case(monkeypatch)
    monkeypatch.setattr(benchmark.forecasts, "expectations", lambda root: ((_first(entry),), "test"))
    profile = PositionProfile((Position(*KEY, 1),), "2026-10-29", True, (), "test")
    app = AppTest.from_function(_app, default_timeout=25)
    app.session_state.args = profile, tmp_path, {KEY: saves}, context
    app.run()
    app.radio(key="hp-benchmark-year").set_value("Latest completed 10-K").run()
    original = _table(app, benchmark.TITLE)
    _widget(app.checkbox, follow.OPEN).check().run()
    assert not _table(app, follow.TITLE) and any(follow.STOP == c.value for c in app.caption)
    assert _table(app, benchmark.TITLE) == original and original[0][0] == "FICT · 2025-03-31"
