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


def test_one_enterprise_value_tests_each_completed_path_without_changing_the_forward_cases():
    from test_online_research_tools import CIK

    context = _source()
    app = _open(_snapshot(context))
    _enter(app, {"Discount rate": 10., "Terminal growth": 2., "Forecast years": 5,
                 "Bear growth": -50., "Bear FCFF margin": -10.,
                 "Base growth": 10., "Base FCFF margin": 0., "Bull growth": 40.})
    original = _tables(app)
    assumed = run_online_scenario(context, parameters())["enterprise_value"]
    field = "Assumed enterprise value"

    def reverse():
        assert not app.exception
        return next((table for table in _tables(app) if "FCFF margins required at" in table), "")

    assert not reverse()
    _enter(app, {field: assumed})
    assert all(v in reverse() for v in ("USD", _amount(assumed), "Base", "20%", "+20.00 pp", "Above 45% limit"))
    assert "Bull" not in reverse() and [t for t in _tables(app) if t != reverse()] == original
    _enter(app, {"Bull FCFF margin": 35.})
    check = run_online_scenario(context, parameters() | dict(revenue_growth=.40, fcf_margin=.35),
                                assumed_enterprise_value=assumed)
    assert _rate(check["reverse_dcf"]["required_fcff_margin"]) in reverse() and "Bull" in reverse()
    _enter(app, {"Base FCFF margin": 20.})
    assert "0.00 pp" in reverse() and "+20.00 pp" not in reverse()
    _enter(app, {"Base FCFF margin": 20.001})
    assert "−0.001 pp" in reverse()
    _enter(app, {field: 0.})
    assert not reverse() and app.warning and any("Your hypothetical cases" in table for table in _tables(app))
    _enter(app, {field: assumed})
    app.session_state["snapshots"] = {("FICT", CIK): _snapshot(dict(context, source_revision="f" * 64))}
    app.run()
    assert not reverse() and all(w.value is None for w in app.number_input)


def test_two_dcf_breakdowns_reconcile_and_switching_order_negates_every_effect():
    from src.holdings_sensitivity import _case_effects

    def case(value, terminal=0):
        return dict(status="calculated", enterprise_value=value, discounted_terminal_value=terminal,
                    discounted_fcfs=[value - terminal])

    first, second = case(100, 80), case(180, 138)
    assert _case_effects(first, second, case(150), case(120)) == (55, 25, 22, 58, 80)
    assert _case_effects(second, first, case(120), case(150)) == (-55, -25, -22, -58, -80)
    assert _case_effects(first, second, dict(status="withheld"), case(120)) == (None, None, 22, 58, 80)
    assert _case_effects(first, case(100, 75), case(110), case(90)) == (10, -10, 5, -5, 0)
    assert _case_effects(case(-50, -30), case(0), case(-50), case(0)) == (0, 50, 20, 30, 50)


def test_explain_dcf_cases_uses_the_applied_growth_paths_and_holds_incomplete_inputs():
    context = _source()
    app = _open(_snapshot(context))
    _enter(app, {"Discount rate": 10., "Terminal growth": 2., "Forecast years": 3, "Bear growth": 5.,
                 "Bear FCFF margin": 10., "Base growth": 30., "Bull growth": 40., "Bull FCFF margin": 20.})

    def explanation():
        assert not app.exception
        return "".join(table for table in _tables(app) if "Why enterprise values differ" in table)

    def case(growth, margin):
        return run_online_scenario(context, parameters() | dict(
            revenue_growth=growth, fcf_margin=margin, forecast_years=3))

    assert not explanation()
    next(c for c in app.checkbox if "Explain what separates" in c.label).check().run()
    a, b, g, m = case(.05, .10), case(.40, .20), case(.40, .10), case(.05, .20)
    delta = b["enterprise_value"] - a["enterprise_value"]
    by_growth = (g["enterprise_value"] - a["enterprise_value"] + b["enterprise_value"] - m["enterprise_value"]) / 2
    terminal = b["discounted_terminal_value"] - a["discounted_terminal_value"]
    assert "Bear → Bull" in explanation() and "Base" not in explanation()
    assert all(_amount(v) in explanation() for v in (delta, by_growth, delta - by_growth, terminal, delta - terminal))
    _enter(app, {"Base FCFF margin": 15.})
    assert explanation().count(" → ") == 3
    _enter(app, {"Bull growth": 5., "Bear FCFF margin": 20.})
    assert "Bear → Bull" in explanation() and "<td>0.00</td>" in explanation()
    _enter(app, {"Discount rate": 5., "Terminal growth": 5.})
    assert not explanation()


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
    assert not any(w.label.startswith("Assumed enterprise value") for w in app.number_input)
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
