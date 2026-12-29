"""Join three independently checked views while counting overlapping holdings only once."""
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from src import holdings_hypothesis_store as store, holdings_benchmarks
from src.holdings_adjusted_moves import adjusted_windows
from src.holdings_drivers import _displayed_evidence
from src.holdings_rate_overlap import missed_days, categories
from src.holdings_sessions import close_time, trailing_sessions
from test_holdings_adjusted_moves import _sample
from test_holdings_analytics import _check
from test_holdings_beta import A, B, OLD, HISTORY
from test_holdings_business_review import _table, _widget
from test_holdings_dcf_rates import _data, _panel
from test_holdings_drivers import _summary
from test_holdings_linked_shortfalls import _idea
from test_holdings_portfolio_valuation import basket as basket
from test_holdings_review_ui import _NOW


def test_contributions_partition_all_names_and_link_dates_are_independent_of_rates():
    result, bars, funds = _sample()
    bars[OLD.identity]["closes"][65] = (HISTORY[65], 99.)
    from src.holdings_analytics import analyze_holdings
    result = analyze_holdings((A, B, OLD), bars, today=_NOW.date(), benchmarks=funds, positions_as_of=HISTORY[-1])
    window = adjusted_windows(result, bars, funds, now=_NOW)[0]["SPY"]
    groups = [_idea((A, B), close_time(date.fromisoformat(HISTORY[62]))),
              _idea((B, OLD), close_time(date.fromisoformat(HISTORY[63]))+timedelta(minutes=1))]
    models = {"AAA": SimpleNamespace(drop=15), "BBB": SimpleNamespace(drop=8)}
    assert categories(iter(window.stocks), models, 15) == ({"AAA"}, {"BBB"}, {"OLD"})
    days = missed_days(window, groups, models, 15)
    assert any(d.known for d in days)
    for day in days:
        assert day.outside == 0
        assert day.portfolio == pytest.approx(day.flagged + day.other + day.uncovered)
        if day.index == 1:
            assert day.flagged < 0 and day.other < 0 and day.uncovered < 0


def _prepare(basket, tmp_path, monkeypatch):
    data = _data(basket)
    data.update(root=tmp_path, summaries={key: _summary("Capital spending increased.") for key in data["checks"]})
    notes = data["summaries"]
    stocks = data["profile"].positions
    dates = trailing_sessions(date.fromisoformat(data["checks"][stocks[0].identity]["close_date"]), 85)
    fund = [(d, 100+i%4) for i, d in enumerate(dates)]
    for p in stocks:
        status = data["checks"][p.identity]
        path = [(d, status["close"] * price / 100) for d, price in fund]
        if p in stocks[:2]:
            path[67] = (dates[67], status["close"] * .90)
        status.update(_check(p, path))
    evidence = _displayed_evidence("Infrastructure spending across holdings", notes.keys(), notes)
    groups = tuple(_idea(stocks[i:i+2], close_time(date.fromisoformat(dates[60+i])), evidence) for i in range(2))
    monkeypatch.setattr(store, "load_hypotheses", lambda root: (groups, (1,)))
    funds = {"SPY": fund}
    reads = []
    monkeypatch.setattr(holdings_benchmarks, "benchmark_review", lambda **kw: (reads.append(kw) or funds, ()))
    app = AppTest.from_function(_panel, default_timeout=15)
    app.session_state.data = data
    app.run()
    for field, value in zip(app.number_input, (150, 50, 10.), strict=True):
        field.set_value(value)
    app.run()
    assert not app.exception and not reads
    _widget(app.checkbox, "Which business links overlap this rate sensitivity?").check().run()
    _widget(app.multiselect, "Focus on a shared business assumption").set_value([g.saved_at for g in groups]).run()
    return app, data, funds


def test_reviewed_overlap_retains_unknowns_and_resets_on_model_or_filing_changes(basket, tmp_path, monkeypatch):
    app, data, funds = _prepare(basket, tmp_path, monkeypatch)
    exposure = "Business links and model exposure"
    history = "Portfolio shortfalls by exposure"
    consent = "I reviewed the business links and current disclosures"
    assert not _table(app, exposure)
    _widget(app.checkbox, consent).check().run()
    rows = _table(app, exposure)
    assert rows[-1] == ["Linked total", "50.00%", "35.00%", "0.00%", "15.00%"]
    assert sum("BBB" in r[0] for r in rows) == 1 and _table(app, history)
    assert any("AAA, BBB" in t.value and "35.00%" in t.value for t in app.text)
    _widget(app.number_input, "Increase in WACC (bp)").set_value(125).run()
    assert not _table(app, exposure)
    _widget(app.checkbox, consent).check().run()
    assert _table(app, history)
    funds.clear()
    app.run()
    assert not _table(app, history)
    _widget(app.checkbox, consent).check().run()
    assert _table(app, exposure) == rows
    data["summaries"][data["profile"].positions[1].identity] = _summary("Capital spending declined.")
    app.run()
    assert not _table(app, exposure) and _table(app, "Stock weights by model sensitivity")
