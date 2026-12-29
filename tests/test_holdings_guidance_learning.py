"""Only comparable forecasts can contribute to all four error baselines."""
from dataclasses import replace
from decimal import Decimal
from fractions import Fraction

from streamlit.testing.v1 import AppTest

from src import holdings_guidance_learning as learning
from test_holdings_business_review import _table, _widget
from test_holdings_completed_forecasts import KEY, Position, PositionProfile, _app, _case, benchmark, completed_scores
from test_holdings_filing_decision import _guides


def _facts(monkeypatch):
    context, saves, entry = _case(monkeypatch)
    rows = (replace(entry, start="2025-01-01", end="2025-03-31", usd="110", saved_at="2025-03-23T00:00:00Z"),
            entry, replace(entry, start="2025-07-01", end="2025-09-30", usd="132", saved_at="2025-08-23T00:00:00Z"))
    base = _guides(KEY)[0]
    guides = [replace(base, start=r.start, end=r.end, published="2025-"+day,
                      saved_at="2025-"+day+"T16:00:00Z", low=low, high=high)
              for r, day, low, high in zip(rows, ("03-19", "04-27", "08-12"), ("96", "103", "125"),
                                           ("103", "110", "127"), strict=True)]
    return context, saves, rows, guides


def test_error_bounds_use_each_prior_base_with_no_rounded_wins(monkeypatch):
    context, saves, entries, guides = _facts(monkeypatch)
    rows, _ = completed_scores(KEY, entries, saves, context, {}, "test")
    values = [learning.compare(r, g) for r, g in zip(rows, guides, strict=True)]
    assert values[0].values == (Fraction("-1.2"), -10, Fraction("-9.5"), -6)
    assert values[0].verdict == "Behind both"
    assert values[1].values == (Fraction("10.2"), 9, Fraction("12.5"), 16)
    assert values[2].values == (Fraction("19.2"), 1, 2, 3)
    assert learning.average(values).verdict == "Mixed or tied"
    assert learning.average(values[1:]).verdict == "Ahead of both"
    alternate = replace(rows[0], previous=Decimal(200), entry=replace(entries[0], usd="101"))
    case = learning.compare(alternate, guides[0])
    assert case.verdict == "Depends on range" and case.nearest == Fraction("-0.5")
    assert learning.direction(alternate, guides[0]) == "Inside guidance"
    tiny = replace(case, nearest=Fraction(1, 1000000), middle=1)
    assert tiny.verdict == "Ahead of both" and tiny.show()[1] == "+<0.01 pp"
    assert replace(tiny, nearest=0).verdict == "Mixed or tied"


def test_each_holding_is_removed_with_all_of_its_quarters():
    first = learning.Comparison(*(Fraction(1),)*4)
    last = learning.Comparison(*(Fraction(-1),)*4)
    rows = learning.exclusions({"a": first, "b": first, "c": last}, {"a": "One", "b": "One", "c": "Two"})
    assert rows == {"One": (1, last), "Two": (2, first)}
    assert not learning.exclusions({"a": first}, {"a": "One"})


def test_closed_year_traces_sensitive_forecast_and_removes_a_late_range(tmp_path, monkeypatch):
    context, saves, entries, guides = _facts(monkeypatch)
    monkeypatch.setattr(benchmark.forecasts, "expectations", lambda root: (entries, "test"))
    monkeypatch.setattr(learning.guidance, "saved_guidance", lambda root: (tuple(guides), "test"))
    profile = PositionProfile((Position(*KEY, 1),), "2026-10-29", True, (), "test")
    app = AppTest.from_function(_app, default_timeout=25)
    app.session_state.args = profile, tmp_path, {KEY: saves}, context
    app.run()
    app.radio(key="hp-benchmark-year").set_value("Latest completed 10-K").run()
    _widget(app.checkbox, learning.OPEN).check().run()
    assert _table(app, learning.TITLE)[0] == ["3", "+9.40 pp", "0.00 pp", "+1.67 pp", "+4.33 pp", "Mixed or tied"]
    assert _table(app, learning.DETAIL)[0][-1] == "Ahead of both"
    label = "FICT · 2025-06-30"
    _widget(app.selectbox, "Inspect a matched forecast").select(label).run()
    _widget(app.button, "Trace this forecast below").click().run()
    assert _widget(app.selectbox, "Trace a quarterly forecast comparison").value == label
    guides[0] = replace(guides[0], saved_at=entries[0].saved_at)
    app.run()
    assert _table(app, learning.HELD) == [["FICT · 2025-03-31", "No matching range recorded before lock"]]
    assert _table(app, learning.TITLE)[0][-1] == "Ahead of both"
    guides.clear()
    app.run()
    assert not _table(app, learning.TITLE) and len(_table(app, benchmark.TITLE)) == 3
