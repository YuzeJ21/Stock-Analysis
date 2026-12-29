"""Joint financing and earnings requirements on fictional operating plans."""
from dataclasses import replace
from decimal import Decimal
from html import escape

import pytest

from src.holdings_event_valuation import path
from src.holdings_exit_funding import funding
from test_holdings_business_review import _table, _widget
from test_holdings_event_limits import _model
from test_holdings_growth_review import _business_plan, _shared_event_app, basket as basket, plans as plans


def test_break_even_uses_both_margins_and_keeps_earnings_precision_separate():
    point = path(_model("1.004"), 0., 0.)[100]
    exact = funding(point, 15., 15.)
    assert exact.remaining == 0 and exact.required_margin == 15 and exact.earnings == "Near a target"
    assert exact.joint(point.cases[1][4]) == (Decimal("100.4"), "EPS")
    assert exact.joint(Decimal(100)) == (100, "Both")
    assert funding(point, 0., 0.).joint(Decimal(100)) == (100, "EPS")
    assert funding(point, -1., 0.).joint(Decimal(100)) == (None, "Cash margin infeasible")
    assert funding(point, 0., 1.).joint(None) == (None, "Both margins infeasible")
    assert exact.joint(None) == (None, "Earnings margin infeasible")
    assert funding(point, 3., 4.).joint(Decimal(130))[1] == "PP&E"
    with pytest.raises(ValueError):
        funding(point, 10., -1.)
    with pytest.raises(ValueError):
        funding(point, float("nan"), 1.)


def test_better_eps_can_hide_a_spending_gap_when_exit_sales_fall(tmp_path, plans, monkeypatch):
    data, records = plans
    a, b, c = [replace(p, saved_at="2026-10-29T23:00:00Z") for p in records]
    records[:] = [_business_plan(a, 18.), _business_plan(b, 5.), c]
    original = tuple(records)
    app = _shared_event_app(tmp_path, data, monkeypatch)
    for name, sales, margin in (("AAA", -25., 12.), ("BBB", 10., 0.)):
        _widget(app.number_input, name+" sales change (%)").set_value(sales)
        _widget(app.number_input, name+" margin change (pp)").set_value(margin)
    app.run()
    _widget(app.checkbox, "Can exit earnings and reinvestment both hold up?").check().run()
    exposure = "Earnings and spending across holdings"
    cash = escape("Operating cash after PP&E")
    sales = "Minimum exit sales in USD millions"
    assert not _table(app, exposure) and not app.exception
    _widget(app.number_input, "AAA operating cash margin (%)").set_value(20.)
    _widget(app.number_input, "AAA exit PP&E (USD millions)").set_value(18.)
    _widget(app.number_input, "BBB operating cash margin (%)").set_value(10.).run()
    assert any("Joint coverage · 15.00%" in x.value and "85.00%" in x.value for x in app.caption)
    assert ["Gap", "Above both", "0.00%", "15.00%", "AAA"] in _table(app, exposure)
    assert _table(app, cash)[0][2:] == ["+$2.00", "−$3.00", "New gap", "24.00%"]
    assert _table(app, sales)[0][2:] == ["$75.00", "66.667", "90.00", "90.00", escape("PP&E")]
    _widget(app.number_input, "BBB exit PP&E (USD millions)").set_value(11.).run()
    assert _table(app, cash)[1][2:] == ["−$1.00", "$0.00", "Gap closed", "10.00%"]
    assert ["Covered", "Below both", "0.00%", "20.00%", "BBB"] in _table(app, exposure)
    assert any("Joint coverage · 35.00%" in x.value and "65.00%" in x.value for x in app.caption)
    assert not app.exception and tuple(records) == original
    records[0] = replace(records[0], margin_pct=15.)
    app.run()
    assert not app.exception and [r[0] for r in _table(app, cash)] == ["BBB"]
    _widget(app.number_input, "AAA sales change (%)").set_value(-25.)
    _widget(app.number_input, "AAA margin change (pp)").set_value(12.).run()
    assert _widget(app.number_input, "AAA operating cash margin (%)").value is None
    assert not app.exception and [r[0] for r in _table(app, sales)] == ["BBB", "BBB"]
