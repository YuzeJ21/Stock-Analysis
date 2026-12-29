"""Separate new annual evidence from my changed assumptions without selecting a path for me."""
from copy import deepcopy

import pytest
from streamlit.testing.v1 import AppTest

from src.holdings_sales_bridge import _annualized, sales_steps
from src.online_research_tools import run_online_scenario
from test_holdings_sales_progress import _capture_dcf, pair as pair, sales_pair as sales_pair
from test_holdings_valuation import FICT, _source, parameters
from test_holdings_valuation_history import _case, _panel


def test_replay_uses_compound_applied_growth_and_changes_both_rates_together(sales_pair):
    _, before, after = sales_pair
    first = parameters() | {"terminal_growth": .05, "wacc": .10}
    last = first | {"wacc": .05, "terminal_growth": .02, "forecast_years": 8, "fcf_margin": .23}
    earlier = deepcopy((before, after, first, last))
    stages = sales_steps(before, after, first, last, 580.)
    assert [s.label for s in stages] == ["Earlier save", "Reported sales", "FCFF margin",
                                         "WACC / terminal growth", "Forecast years"]
    assert stages[0].sales == 120 and all(s.sales == 150 for s in stages[1:])
    assert stages[0].paths and stages[-1].paths
    for step in stages:
        assert step.paths is not None
        for path in step.paths:
            assert (1 + _annualized(path.applied)) ** len(path.applied) * step.sales == pytest.approx(path.exit_sales)
            assert path.checked_ev == pytest.approx(580.)
    assert (before, after, first, last) == earlier


def _open(issuer, saved):
    app = AppTest.from_function(_panel, default_timeout=15)
    app.session_state.issuer = issuer
    app.session_state.saved = saved
    app.run()
    next(c for c in app.checkbox if "Compare required FCFF margins" in c.label).check().run()
    assert not app.exception
    return app


def _show(app):
    next(c for c in app.checkbox if "Explain changes in required" in c.label).check().run()
    assert not app.exception


def _attribution(app):
    assert not app.exception
    return next((t.value for t in app.text if "Required sales CAGR change" in t.value), "")


def test_owner_selects_ambiguous_path_before_attributing_sales_and_margin_changes(sales_pair):
    issuer, before, after = sales_pair
    first, last = _capture_dcf(before, .20), _capture_dcf(after, .30)
    saved = deepcopy([last, first])
    app = _open(issuer, [last, first])
    target = first["context"]["scenario"]["enterprise_value"]
    field = next(w for w in app.number_input if "Enterprise value to test" in w.label)
    field.set_value(target).run()
    _show(app)
    assert not _attribution(app)
    choose = next(w for w in app.selectbox if "Which path for earlier" in w.label)
    choose.select(2).run()
    text = _attribution(app)
    assert "−14.42 pp" in text and "Reported sales · −5.16 pp" in text and "FCFF margin · −9.26 pp" in text
    assert any("Required − mine" in m.value for m in app.markdown)
    app.number_input(key=field.key).set_value(1e9).run()
    assert not _attribution(app) and any("No path in model limits" in m.value for m in app.markdown)
    assert [last, first] == saved


def test_an_owner_growth_revision_changes_only_the_gap_and_identical_inputs_do_not_need_a_path_choice():
    target = run_online_scenario(_source(), parameters() | {"revenue_growth": .02})["enterprise_value"]
    first, last = _case(target=target, revenue_growth=.02), _case(target=target, revenue_growth=.07)
    app = _open(FICT, [last, first])
    _show(app)
    assert _attribution(app) == "Required sales CAGR change · 0.00 pp"
    assert any("Required − mine" in m.value and "−5.00 pp" in m.value for m in app.markdown)
    assert not any("Which path" in w.label for w in app.selectbox)
