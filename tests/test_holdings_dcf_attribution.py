"""Joint threshold effects and order-independent shares on fictional positive-cash-flow DCFs."""
from copy import deepcopy
from decimal import Decimal

import pytest
from streamlit.testing.v1 import AppTest

from src.holdings_dcf_attribution import contributions, crossing_sets, declines
from test_holdings_business_review import _table, _widget
from test_holdings_dcf_rates import _data, _model, _panel
from test_holdings_portfolio_valuation import basket as basket


def test_each_subset_reprices_the_same_explicit_and_terminal_flows_before_recovery(basket):
    case = _model(basket)
    original = deepcopy(case)
    path = declines(case, 100, 75, 8.75)
    for mask in range(8):
        rate = .11 if mask & 2 else .1
        growth = .0125 if mask & 4 else .02
        sales = .9125 if mask & 1 else 1
        flows = [cash * sales for cash in case.model["projected_fcfs"]]
        pv = sum(flow / (1 + rate)**i for i, flow in enumerate(flows, 1))
        pv += flows[-1] * (1 + growth) / (rate - growth) / (1 + rate)**len(flows)
        assert float(path[mask]) == pytest.approx(100 * (1 - pv / case.model["enterprise_value"]), abs=1e-10)
    shares = contributions(path)
    assert sum(shares.values()) == pytest.approx(path[7])
    assert all(v > 0 for v in shares.values())
    assert not any(declines(case, 0, 0, 0).values()) and original == case
    assert crossing_sets(declines(case, 0, 0, 8.75), Decimal("8.75")) == (1,)
    with pytest.raises(ValueError):
        declines(case, 10, 50, 100)


def test_overlapping_sufficient_shocks_and_joint_only_crossings_allocate_once():
    # Either sales alone or both financing inputs can cross. No single reversal suffices.
    path = {k: Decimal(bool(k & 1 or k & 6 == 6)) * 30 for k in range(8)}
    assert crossing_sets(path, 30) == (1, 6)
    assert crossing_sets(path, 30, undo=True) == (3, 5)
    assert contributions(path) == {1: 20, 2: 5, 4: 5}
    assert not crossing_sets(path, 31, undo=True)
    together = {k: Decimal(30 if k & 3 == 3 else 0) for k in range(8)}
    assert crossing_sets(together, 10) == (3,)
    assert crossing_sets(together, 10, undo=True) == (1, 2)
    assert contributions(together) == {1: 15, 2: 15, 4: 0}


def test_see_joint_only_exposure_then_reprice_and_withhold_stale_weights_but_keep_models(basket):
    app = AppTest.from_function(_panel, default_timeout=15)
    data = _data(basket)
    original = deepcopy(data)
    app.session_state.data = data
    app.run()
    for label, value in (("Increase in WACC (bp)", 75), ("Cut to terminal growth (bp)", 0),
                         ("Flag EV declines of at least (%)", 15.)):
        _widget(app.number_input, label).set_value(value)
    app.run()
    _widget(app.checkbox, "Which assumptions drive the most portfolio exposure?").check().run()
    _widget(app.number_input, "Sales below the saved path (%)").set_value(10.).run()
    attribution = "Which assumption drives exposure?"
    paths = "Which changes matter together?"
    scenarios = "Every combination of the three assumptions"
    assert _table(app, attribution) == [
        ["Sales", "0.00%", "17.50%", "35.00%", "AAA, BBB"],
        ["WACC", "0.00%", "17.50%", "35.00%", "AAA, BBB"],
        ["Terminal growth", "0.00%", "0.00%", "0.00%", "None"]]
    assert all(r[-2:] == ["Sales + WACC", "Sales or WACC"] for r in _table(app, paths))
    assert any("Unmeasured 65.00%" in t.value for t in app.text)
    assert len(_table(app, scenarios)) == 8 and data == original
    _widget(app.number_input, "Sales below the saved path (%)").set_value(15.).run()
    assert _table(app, attribution)[0][1:4] == ["35.00%"]*3
    data["checks"][data["profile"].positions[-1].identity]["price_status"] = "stale"
    app.run()
    assert not _table(app, attribution)
    assert len(_table(app, paths)) == 2 and len(_table(app, scenarios)[0]) == 3
