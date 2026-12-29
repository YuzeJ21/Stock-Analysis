"""Assumed financing changes are explicit and kept outside operating cash flow."""
from copy import deepcopy
from decimal import Decimal

import pytest

from src.holdings_dcf_rates import stress
from src.holdings_equity_recovery import solve
from src.holdings_equity_stress import Capital
from test_holdings_business_review import _table, _widget
from test_holdings_dcf_rates import _model
from test_holdings_equity_stress import _show, _fill
from test_holdings_portfolio_valuation import basket as basket


def test_new_shares_with_and_without_cash_and_repriced_margin_requirements(basket):
    case = _model(basket)
    shock = stress(case, 0, 0)
    base = Capital("0", "0", "100", "Common only")
    issued = Capital("0", "0", "125", "Noncash dilution")
    before = deepcopy(case)
    r = solve(case, shock, base, issued, 0, 5)
    assert r.count_effect == Decimal(str(shock.original))/4 and r.claims_effect == 0
    assert r.steps[0].required == pytest.approx(.25) and r.latest == 1
    assert float(r.at_cap(r.steps[0])) == pytest.approx(float(r.per_share))
    assert not solve(case, shock, base, issued, .1, 5).latest
    cash = Capital("20", "0", "125", "Cash retained outside operations")
    paid = solve(case, shock, base, cash, 0, 5)
    assert paid.target == r.target-20 and paid.steps[0].required < r.steps[0].required
    repurchased = Capital("0", "20", "75", "Debt funded")
    financed = solve(case, shock, base, repurchased, 0, 5)
    assert financed.count_effect == -r.count_effect and financed.claims_effect == 20
    assert case == before


def test_exhaustion_unreachable_margin_and_excess_assets_are_distinct(basket):
    case = _model(basket)
    shock = stress(case, 150, 30)
    plain = Capital("0", "0", "100", "Common")
    extra = Capital("9999999999999999", "0", "100", "Nonoperating cash")
    debt = Capital("0", "9999999999999999", "100", "Claims")
    with pytest.raises(ValueError):
        solve(case, shock, debt, plain, 0, 0)
    assert solve(case, shock, plain, extra, 0, 0).timing == "Extra assets suffice"
    gap = solve(case, shock, plain, debt, 10, 45)
    assert gap.steps[0].required > .45 and not gap.latest and gap.timing == "No year"


def test_nearly_exhausted_common_equity_cannot_use_a_tolerance_based_on_enterprise_value(basket):
    from dataclasses import replace
    from src.valuation import discount_projected_fcfs

    case = _model(basket)
    flows = [1e11]
    discounts, _, terminal = discount_projected_fcfs(flows, wacc=.1, terminal_growth=0.)
    case = replace(case, inputs=dict(case.inputs, wacc=.1, terminal_growth=0.),
                   model=dict(projected_fcfs=flows, discounted_fcfs=discounts, discounted_terminal_value=terminal,
                              enterprise_value=sum(discounts)+terminal))
    shock = stress(case, 0, 0)
    base = Capital("0", "999999999999.50", "1", "Thin residual")
    exhausted = Capital("0", "1000000000000", "1", "Extra claim")
    result = solve(case, shock, base, exhausted, 0, 0)
    assert not result.latest and result.steps[0].max_sales_drop is None
    assert solve(case, shock, base, base, 0, 0).latest == 1


def test_owner_sees_recovery_schedule_and_uncovered_weight_and_changed_basis_resets_it(basket):
    app, _ = _show(basket)
    _fill(app, "AAA", ("0", "0", "1000", "Common only"))
    _widget(app.checkbox, "Could operating performance offset a change in share count?").check().run()
    _widget(app.number_input, "Reduction from projected sales (%)").set_value(10.)
    _widget(app.number_input, "Maximum sustained margin gain (pp)").set_value(1.)
    for label, value in [("Revised extra assets (USD)", "0"), ("Revised claims (USD)", "0"),
                         ("Revised common shares", "1500"), ("What changed and how was it funded?", "Noncash")]:
        _widget(app.text_input, "AAA · "+label).input(value)
    app.run()
    title = "Preserving value per assumed common share"
    assert _table(app, title)[0][-1] == "No year"
    assert any("15.00% of stocks" in t.value and "85.00% of stocks" in t.value for t in app.text)
    assert len(_table(app, "When would the margin need to change?")) == 5
    _widget(app.text_input, "AAA · Assumed common shares outstanding").input("1100").run()
    assert not _table(app, title)
