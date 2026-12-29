"""A 10-Q beats both forecasts while the observed stock close falls."""
from dataclasses import replace
from decimal import Decimal
from fractions import Fraction

import pytest
from streamlit.testing.v1 import AppTest

from src import holdings_filing_impact as impact
from test_holdings_analytics import _check
from test_holdings_business_review import _table, _widget
from test_holdings_reporting_window import KEY, PERIOD, _app, _during_season, benchmark, window


def _ready(monkeypatch):
    profile, context, history, entries, capture = _during_season(monkeypatch)
    prices = _check(profile.positions[0], [("2026-04-30", 100), ("2026-05-01", 90)])
    context["checks"][KEY].update(prices, last_split=None)
    return profile, context, history, entries, capture


def _open(tmp_path, monkeypatch, data):
    profile, context, history, entries, _ = data
    monkeypatch.setattr(benchmark.forecasts, "expectations", lambda root: (tuple(entries), "test"))
    app = AppTest.from_function(_app, default_timeout=25)
    app.session_state.args = profile, tmp_path, context, history, {}
    app.run()
    app.radio(key="hp-benchmark-year").set_value("Reporting window").run()
    assert not _table(app, impact.TITLE)
    _widget(app.checkbox, "Compare reported sales with valuation and price changes").check().run()
    assert not app.exception
    return app


def test_exact_temporary_and_lasting_effects_counter_an_opposite_market_move(monkeypatch):
    profile, context, history, entries, _ = _ready(monkeypatch)
    item = window.readings(profile, entries, PERIOD, context, history, {})[KEY]
    model = item.operating
    assert model.surprise == Fraction("8.20") and model.target == Fraction("489.60")
    assert float(model.temporary) == pytest.approx(8.2 * .2 / 1.1)
    assert model.lasting / model.enterprise == Fraction(82, 4896)
    assert model.change(Fraction(1, 2)) == (model.temporary + model.lasting) / 2
    with pytest.raises(ValueError):
        model.change(2)
    move = impact.market(profile.positions[0], item.result, profile, context)
    assert impact.direction(item, move) == "Opposite"
    assert impact.direction(replace(item, operating=None), move) == "Unmeasured"
    assert impact.market(profile.positions[1], item.result, profile, context).reason
    context["checks"][KEY]["last_split"] = "2026-05-01"
    assert impact.market(profile.positions[0], item.result, profile, context).reason


def test_reporting_impact_excludes_missing_prices_and_pending_names_from_direction(tmp_path, monkeypatch):
    data = _ready(monkeypatch)
    profile, context, _, _, _ = data
    weights = {p.ticker: Decimal(v) for p, v in zip(profile.positions, (35, 25, 30, 10), strict=True)}
    monkeypatch.setattr(window, "_prices", lambda *a: (weights, "2026-05-01"))
    app = _open(tmp_path, monkeypatch, data)
    assert _table(app, impact.TITLE) == [
        ["FICT", "+$3.00", "+$8.20", "+0.11%", "+1.67%", "−10.00%", "Opposite"]]
    assert _table(app, impact.EXPOSURE) == [
        ["Portfolio", "FICT · 35.00%", "—", "—", "MOCK, SAMP, TEST · 65.00%"]]
    assert any("2026-04-30 $100.00 → 2026-05-01 $90.00" in t.value for t in app.text)
    context["checks"][KEY].pop("last_split")
    app.run()
    assert _table(app, impact.TITLE)[0][3:] == ["+0.11%", "+1.67%", "—", "Unmeasured"]
    assert any("Price comparison unavailable" in line.value for line in app.caption)
