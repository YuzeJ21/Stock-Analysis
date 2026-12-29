"""Cross-check guidance thresholds with actual point distances and both research views."""
from dataclasses import replace
from decimal import Decimal
from fractions import Fraction

from streamlit.testing.v1 import AppTest

from src import holdings_guidance_edge as edge
from test_holdings_filing_decision import _guides
from test_holdings_filing_impact import KEY, PERIOD, _open, _ready, _table, _widget, window
from test_holdings_open_benchmark import _app, _data, benchmark


def test_win_intervals_exclude_all_ties_with_the_nearest_competitor(monkeypatch):
    for mine in range(6):
        for half in range(11):
            for low, high in ((0, 0), (1, 3), (4, 5)):
                band = edge.winning(Fraction(mine, 100), Fraction(half, 200),
                                    Fraction(low, 100), Fraction(high, 100))
                for x in range(10):
                    expected = abs(2*x-2*mine) < min(abs(2*x-half), 2*max(0, low-x, x-high))
                    assert (band.low <= x and (band.high is None or x <= band.high)) == expected
    entry = _data(monkeypatch)[3][1]
    right = edge.winning(114, 109, 107, 113)
    assert right.low == 11351 and right.high is None
    above = replace(entry, review_when="Above", review_usd="113.50")
    assert right.status(above) == "Always triggers"
    assert right.quiet(replace(above, review_usd="113.51")).description == "$113.51"
    assert right.status(replace(entry, review_when="", review_usd="", reason="")) == "No rule"
    guide = replace(_guides(KEY)[0], low="120", high="125")
    assert edge.realized(entry, Fraction("108.8"), guide, Fraction("116.999")) == (
        "Beat both", "+<$0.01", "Quiet")


def test_filed_and_pending_comparison_uses_only_guidance_at_lock_and_keeps_unverified_names(tmp_path, monkeypatch):
    data = _ready(monkeypatch)
    profile = data[0]
    weights = {p.ticker: Decimal(v) for p, v in zip(profile.positions, (35, 25, 30, 10), strict=True)}
    monkeypatch.setattr(window, "_prices", lambda *a: (weights, "2026-05-01"))
    before, later = _guides(KEY)
    other = _guides(profile.positions[1].identity)[0]
    records = [replace(before, low="120", high="125"), other, replace(later, low="80", high="90")]
    monkeypatch.setattr(edge.guidance, "saved_guidance", lambda root: (tuple(records), "test"))
    app = _open(tmp_path, monkeypatch, data)
    _widget(app.checkbox, edge.OPEN).check().run()
    rows = _table(app, edge.TITLE)
    assert rows[0][4:] == ["$111.41 to $116.99"]*2 + ["Tied nearest", "$0.00", "Quiet"]
    assert rows[1][4:] == ["None", "None", "No result", "—", "—"]
    assert _table(app, edge.EXPOSURE) == [
        ["Portfolio", "FICT · 35.00%", "—", "—", "MOCK · 25.00%", "SAMP, TEST · 40.00%"]]
    records.insert(2, replace(before, saved_at="2026-03-17T00:00:00Z", published="2026-03-16",
                              low="", high="", withdrawn=True))
    app.run()
    assert _table(app, "Guidance comparison withheld") == [["FICT", "Withdrawn at lock"]]
    assert _table(app, edge.EXPOSURE)[0][-1] == "FICT, SAMP, TEST · 75.00%"


def test_filing_freshness_is_evaluated_within_each_selected_group(monkeypatch):
    profile, context, history, entries, _ = _ready(monkeypatch)
    readings = window.readings(profile, entries, PERIOD, context, history, {})
    other = profile.positions[1].identity
    readings[other] = replace(readings[other], stamp=readings[KEY].stamp)
    sets = {"Both": {KEY: None, other: None}, "Pending": {other: None}}
    assert edge.eligible({}, sets, readings) == {"Both": {KEY}, "Pending": {other}}


def test_open_comparison_keeps_the_same_boundaries_before_a_filing(tmp_path, monkeypatch):
    profile, context, history, entries = _data(monkeypatch)
    guide = replace(_guides(KEY)[0], low="120", high="125")
    monkeypatch.setattr(edge.guidance, "saved_guidance", lambda root: ((guide,), "test"))
    monkeypatch.setattr(benchmark.forecasts, "expectations", lambda root: (tuple(entries), "test"))
    app = AppTest.from_function(_app, default_timeout=25)
    app.session_state.args = profile, tmp_path, context, history, {}
    app.run()
    app.radio(key="hp-benchmark-year").set_value("Open forecasts").run()
    _widget(app.checkbox, edge.OPEN).check().run()
    assert _table(app, edge.TITLE)[0][4:7] == ["$111.41 to $116.99"]*2 + ["No result"]
    assert _table(app, edge.EXPOSURE)[0][-1] == "MOCK, SAMP, TEST"
