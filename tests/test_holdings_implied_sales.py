"""Revenue growth inputs can give more than one path to an assumed enterprise value."""

from copy import deepcopy
from math import nextafter

import pytest

from src.holdings_implied_sales import growth_solutions
from src.online_research_context_store import _snapshot
from src.online_research_tools import run_online_scenario
from src.online_scenario_ui import _amount
from test_holdings_sensitivity import _enter, _tables
from test_holdings_valuation import _open, _source, parameters


def test_two_sides_of_the_discount_rate_reproduce_one_ev_with_different_sales():
    context = _source()
    saved = deepcopy(context)
    inputs = parameters()
    target = run_online_scenario(context, inputs)["enterprise_value"]
    left, right = growth_solutions(context, inputs, target)
    assert 0 < left.low == left.high < inputs["wacc"] == right.low == right.high
    assert left.applied == pytest.approx([left.low] * 5)
    assert right.applied == pytest.approx([.088, .076, .064, .052, .04])
    assert right.first_sales > left.first_sales and right.exit_sales < left.exit_sales
    for path in (left, right):
        replay = run_online_scenario(context, inputs | {"revenue_growth": path.low})
        assert path.checked_ev == replay["enterprise_value"] == pytest.approx(target, rel=1e-10)
        assert path.exit_sales * inputs["fcf_margin"] == pytest.approx(replay["projected_fcfs"][-1])
    assert context == saved


def test_one_year_reports_full_flat_bands_and_never_interpolates_across_the_reset():
    context = _source()
    inputs = parameters() | {"forecast_years": 1}

    def target(rate):
        return run_online_scenario(context, inputs | {"revenue_growth": rate})["enterprise_value"]

    floor, = growth_solutions(context, inputs, target(-.30))
    assert (floor.low, floor.high, floor.applied) == (-.50, -.10, (-.10,))
    single, plateau = growth_solutions(context, inputs, target(.40))
    assert single.low == single.high == pytest.approx(.04)
    assert (plateau.low, plateau.high, plateau.applied) == (.10, .40, (.04,))
    highest = target(nextafter(.10, 0))
    assert growth_solutions(context, inputs, highest * 1.001) == ()
    assert growth_solutions(context, inputs, target(-.50) / 2) == ()
    assert growth_solutions(context, inputs | {"fcf_margin": 0}, highest) == ()
    assert growth_solutions(context, inputs, 0) is None
    context["scenario_base"]["revenue"] += 1
    assert growth_solutions(context, inputs, highest) is None


def test_owner_can_check_both_paths_and_missing_cases_without_altering_the_forward_model():
    context = _source()
    target = run_online_scenario(context, parameters())["enterprise_value"]
    app = _open(_snapshot(context))
    _enter(app, {"Discount rate": 10., "Terminal growth": 2., "Forecast years": 5,
                 "Bear growth": 4., "Bear FCFF margin": -1., "Base growth": 10.,
                 "Base FCFF margin": 20., "Bull growth": 15., "Assumed enterprise value": target})
    originals = _tables(app)
    next(c for c in app.checkbox if "What sales growth" in c.label).check().run()
    assert not app.exception
    table, = [t for t in _tables(app) if "Sales paths to" in t]
    assert [t for t in _tables(app) if t != table] == originals
    assert all(text in table for text in ("Path 1", "Path 2", "Positive EV needs a positive margin",
                                           "8.8% → 7.6%", "Year 1 sales", "Exit sales", _amount(target)))
    assert "Bull" not in table
    _enter(app, {"Assumed enterprise value": target * 100})
    changed, = [t for t in _tables(app) if "Sales paths to" in t]
    assert "Outside growth limits" in changed and "Path 1" not in changed
    _enter(app, {"Assumed enterprise value": 0.})
    assert not any("Sales paths to" in t for t in _tables(app))
