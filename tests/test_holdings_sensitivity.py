"""Synthetic forward case inputs stay local and use the actual scenario model."""

import pytest

from src.holdings_sensitivity import _projection_column
from src.online_research_context_store import _snapshot
from src.online_research_tools import run_online_scenario
from src.online_scenario_ui import _amount, _rate
from test_holdings_valuation import _open, _source, parameters


def _enter(app, values):
    for prefix, value in values.items():
        next(field for field in app.number_input if field.label.startswith(prefix)).set_value(value)
    app.run()
    assert not app.exception


def _tables(app):
    return [item.value for item in app.markdown if '<table class="scenario-grid">' in item.value]


def test_crosses_only_completed_case_inputs_and_replays_tapered_growth():
    context = _source()
    app = _open(_snapshot(context))
    _enter(app, {"Discount rate": 10., "Terminal growth": 2., "Forecast years": 3, "Bear growth": 5.,
                 "Bear FCFF margin": 10., "Base growth": 30., "Bull growth": 40., "Bull FCFF margin": 20.})
    _, grid, projections = _tables(app)
    assert "Enterprise value by growth and FCFF margin · USD" in grid
    assert "Bear" in grid and "Bull" in grid and "Base" not in grid
    for growth in (.05, .40):
        for margin in (.10, .20):
            model = run_online_scenario(context, parameters() | dict(
                revenue_growth=growth, fcf_margin=margin, forecast_years=3))
            assert _amount(model["enterprise_value"]) in grid
    # The 40% input tapers to 28%, 16%, 4% on the three-year path.
    assert "192.00 · 38.40" in projections and "231.63 · 46.33" in projections
    assert "Year 3" in projections and "Year 4" not in projections
    assert _amount(sum(model["discounted_fcfs"])) in projections
    assert _amount(model["discounted_terminal_value"]) in projections
    assert _rate(model["terminal_value_contribution"]) in projections
    _enter(app, {"Terminal growth": 5., "Discount rate": 5.})
    assert not _tables(app) and app.warning


@pytest.mark.parametrize("margin", [0., -.15])
def test_nonpositive_models_keep_projected_revenue_without_terminal_percent(margin):
    result = run_online_scenario(_source(), parameters() | dict(
        revenue_growth=.4, fcf_margin=margin, forecast_years=1))
    column = _projection_column(result)
    assert column[0] == f"156.00 · {_amount(156 * margin)}"
    assert column[-1] == "—"


def test_does_not_create_extra_sensitivity_inputs_or_fill_a_missing_axis():
    app = _open(_snapshot(_source()))
    assert not _tables(app)
    _enter(app, {"Discount rate": 10., "Terminal growth": 2., "Forecast years": 3, "Bear growth": 5.,
                 "Bear FCFF margin": 10., "Base growth": 5., "Base FCFF margin": 15.})
    assert len(_tables(app)) == 2
    assert "Hypothetical revenue and FCFF" in _tables(app)[1]
    assert all(field.value is None for field in app.number_input if field.label.startswith("Bull"))


def test_financial_issuer_gets_manual_eps_grid_without_dcf_or_position_data():
    context = _source()
    context["scenario_base"].update(status="excluded", reason="financial_sector_operating_company_dcf_excluded")
    app = _open(_snapshot(context))
    assert not app.radio
    _enter(app, {"Bear EPS": 1.25, "Bear P/E": 10., "Base EPS": 1.25, "Base P/E": 10.,
                 "Bull EPS": 2., "Bull P/E": 20.})
    _, grid = _tables(app)
    assert "EPS and P/E sensitivity · USD per assumed share" in grid
    assert "12.50 · Bear · Base" in grid and "40.00 · Bull" in grid
    assert "<td>25.00</td>" in grid and "<td>20.00</td>" in grid
    assert grid.count('<th scope="row">') == 2
    app.selectbox[0].select("MOCK").run()
    assert not app.exception and not _tables(app) and all(field.value is None for field in app.number_input)


def test_invalid_cross_product_is_withheld_without_losing_valid_cases():
    app = _open()
    _enter(app, {"Bear EPS": 1e11, "Bear P/E": 1., "Base EPS": 1., "Base P/E": 1e11})
    _, grid = _tables(app)
    assert grid.count("<td>—</td>") == 1 and "<td>1.00</td>" in grid
    assert " · Bear" in grid and " · Base" in grid
