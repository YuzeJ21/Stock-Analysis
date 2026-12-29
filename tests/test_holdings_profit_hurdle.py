"""Carry the same $2 operating shortfall from a forecast to its filed result."""
from dataclasses import replace
from fractions import Fraction

from streamlit.testing.v1 import AppTest

from src import holdings_profit_hurdle as hurdle
from test_holdings_filing_impact import _open, _table
from test_holdings_open_benchmark import _app, benchmark
from test_holdings_revision_evidence import _follow_up, _revised, KEY, window


def _next(entries):
    return replace(entries[1], start="2026-04-01", end="2026-06-30", usd="130",
                   saved_at="2026-05-04T17:55:00Z")


def test_open_then_filed_margin_hurdle_never_substitutes_the_reported_sales_for_the_forecast(tmp_path, monkeypatch):
    with monkeypatch.context() as early:
        data, _ = _revised(early)
        profile, context, history, entries, _ = data
        entries.append(_next(entries))
        early.setattr(benchmark.forecasts, "expectations", lambda root: (tuple(entries), "test"))
        app = AppTest.from_function(_app, default_timeout=25)
        app.session_state.args = profile, tmp_path, context, history, {}
        app.run()
        app.radio(key="hp-benchmark-year").set_value("Open forecasts").run()
        rows = _table(app, hurdle.TITLE)
        assert rows[0] == ["My lock", "$130.00", "+9.23%", "+10.77%", "−$1.00"]
        assert any("began in the quarter ended 2026-03-31" in text.value for text in app.caption)
    later, _, _ = _follow_up(monkeypatch, [129])
    later[3].append(_next(later[3]))
    app = _open(tmp_path, monkeypatch, later)
    result = _table(app, hurdle.TITLE)
    assert rows == result[:-1]
    assert result[-1] == ["Filed sales", "$129.00", "+9.30%", "+10.85%", "−$1.10"]
    assert any("Quarter change −$4.00 · Year-to-date change −$6.00" in line.value for line in app.text)


def test_hurdle_holds_at_lock_ties_incompatible_receipts_and_zero_sales(monkeypatch):
    data, _, _ = _follow_up(monkeypatch, [129])
    profile, context, history, entries, _ = data
    entry = _next(entries)
    score = window.readings(profile, [entry], (entry.start, entry.end), context, history, {})[KEY].result
    (a, b), = score.preceding
    check = hurdle.calculate(entry, score.prior, score.preceding)
    assert check.required == 14 and check.row("Zero", Fraction())[2:4] == ("—", "—")
    assert not hurdle.calculate(replace(entry, saved_at=b.accepted_at.isoformat()), score.prior, score.preceding)
    assert not hurdle.calculate(entry, score.prior, ((a, replace(b, identity=("MOCK", KEY[1]))),))
    missing = replace(a, period=replace(a.period, facts={"revenue": a.period.facts["revenue"]}))
    assert not hurdle.calculate(entry, score.prior, ((missing, b),))
