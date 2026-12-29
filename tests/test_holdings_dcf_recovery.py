"""Joint operating and financing pressure on hypothetical positive-FCFF paths."""
from copy import deepcopy
from dataclasses import replace

import pytest
from streamlit.testing.v1 import AppTest

from src.holdings_dcf_rates import stress
from src.holdings_dcf_recovery import recovery
from test_holdings_business_review import _table, _widget
from test_holdings_dcf_rates import _model, _data, _panel
from test_holdings_portfolio_valuation import basket as basket


def test_margin_needed_reprices_each_delay_including_final_year_and_terminal(basket):
    case = _model(basket)
    shock = stress(case, 125, 50)
    steps = recovery(case, shock, 10, 12)
    assert len(steps) == 5
    assert steps[0].required == pytest.approx(.20 * shock.original / (.9 * shock.ending))
    assert all(a.required < b.required and a.cap_ev > b.cap_ev for a, b in zip(steps, steps[1:]))
    for step in steps:
        flows = [f*.90*(step.required/.2 if n >= step.start else 1)
                 for n, f in enumerate(case.model["projected_fcfs"], 1)]
        terminal = flows[-1] * 1.015 / (.1125 - .015)
        ev = sum(f/1.1125**n for n, f in enumerate(flows, 1)) + terminal/1.1125**5
        assert ev == pytest.approx(shock.original)
        assert step.can_restore == (step.cap_ev >= shock.original)
    assert steps[-1].required > steps[0].required


def test_exact_recovery_keeps_the_boundary_and_limits_unsupported_margins(basket):
    case = _model(basket)
    no_rate_change = stress(case, 0, 0)
    steps = recovery(case, no_rate_change, 20, 5)
    assert steps[0].can_restore and steps[0].required == pytest.approx(.25)
    assert not steps[1].can_restore
    assert steps[0].max_sales_drop == pytest.approx(.20)
    assert not recovery(case, no_rate_change, 20.01, 5)[0].can_restore
    assert all(s.can_restore and s.required == .2 for s in recovery(case, no_rate_change, 0, 0))
    extreme = recovery(case, stress(case, 900, 300), 50, 40)[0]
    assert extreme.cap == .45 and extreme.required > .45 and not extreme.can_restore
    assert recovery(case, stress(case, 500, 200), 0, 0)[0].max_sales_drop is None
    for loss, increase in ((100, 1), (-5, 1), (1, -1), (float("nan"), 1), (1, True)):
        with pytest.raises(ValueError):
            recovery(case, no_rate_change, loss, increase)
    with pytest.raises(ValueError):
        recovery(case, replace(no_rate_change, ending=100), 1, 1)


def test_recovery_portfolio_weights_and_timing_keep_unmeasured_stocks_visible(basket):
    app = AppTest.from_function(_panel, default_timeout=15)
    data = _data(basket)
    original = deepcopy(data)
    app.session_state.data = data
    app.run()
    for label, value in [("Increase in WACC (bp)", 0), ("Cut to terminal growth (bp)", 0),
                         ("Flag EV declines of at least (%)", 10.)]:
        _widget(app.number_input, label).set_value(value)
    app.run()
    title = "Restoring saved enterprise value"
    exposure = "Stock weights by recovery timing"
    assert not _table(app, title)
    _widget(app.checkbox, "Could stronger cash margins offset weaker sales and higher rates?").check().run()
    _widget(app.number_input, "Sales below the saved path (%)").set_value(20.)
    _widget(app.number_input, "Maximum FCFF margin improvement (pp)").set_value(5.).run()
    assert _table(app, title)[0][-3:] == ["25.00%", "25.00%", "Year 1"]
    assert _table(app, title)[1][-3:] == ["37.50%", "35.00%", "No year"]
    assert [r[-1] for r in _table(app, exposure)] == ["15.00%", "0.00%", "20.00%", "65.00%"]
    detail = "Margin timing for AAA"
    assert len(_table(app, detail)) == 5 and _table(app, detail)[0][-1] == "Yes"
    assert all(row[-1] == "No" for row in _table(app, detail)[1:])
    assert data == original
    _widget(app.selectbox, "Trace a model’s change in value").select("BBB").run()
    assert not _table(app, detail) and len(_table(app, "Margin timing for BBB")) == 5
    _widget(app.number_input, "Increase in WACC (bp)").set_value(100).run()
    assert [r[-1] for r in _table(app, exposure)] == ["0.00%", "0.00%", "35.00%", "65.00%"]
    data["checks"][data["profile"].positions[-1].identity]["price_status"] = "stale"
    app.run()
    assert not _table(app, exposure) and _table(app, title)
    data["incomplete"].add(data["profile"].positions[0].identity)
    app.run()
    assert not _table(app, title)
