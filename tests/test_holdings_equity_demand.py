"""One sales shock on operating value, with fixed owner assumptions for claims."""
from types import SimpleNamespace

from src.holdings_dcf_demand import Crossing, crossing, equity_crossing
from src.holdings_dcf_rates import Stress
from src.holdings_equity_stress import Capital, bridge
from test_holdings_business_review import _table, _widget
from test_holdings_equity_stress import _fill
from test_holdings_portfolio_valuation import basket as basket
from test_holdings_rate_overlap import _prepare


def test_no_net_claims_means_identical_flags_at_the_exact_decimal_boundary():
    scenario = Stress(.11, .02, 1000., 899.7, 0., 0., 0., 0.)
    item = bridge(scenario, Capital("20", "20", "15", "Common"))
    assert scenario.drop == 10.03 and item.flag(10.03) == "Flagged"
    assert equity_crossing(item, 10.03, 0) == crossing(scenario.drop, 10.03, 0) == Crossing(0, 0)


def test_only_operating_value_scales_with_exposed_revenue():
    def item(assets, debt):
        return bridge(SimpleNamespace(original=1000, ending=800), Capital(assets, debt, "10", "Assumed"))
    leveraged = item("0", "500")
    assert equity_crossing(leveraged, 40, None) == Crossing(0, 0)
    assert equity_crossing(leveraged, 50, 50) == Crossing(1250, 1250)
    assert equity_crossing(leveraged, 50.0001, 50) == Crossing(1251, 1251)
    assert equity_crossing(leveraged, 50, None) == Crossing(625, 10000)
    assert equity_crossing(leveraged, 50, 0) == Crossing(10000, 10000)
    assert equity_crossing(item("500", "0"), 20, 100) == Crossing(1250, 1250)
    assert equity_crossing(item("0", "900"), 90, 0) == Crossing(0, 0)
    assert equity_crossing(item("0", "1000"), 90, 0) == Crossing(0, 10000)
    assert equity_crossing(None, 10, None) == Crossing(0, 10000)


def test_cash_protection_changes_business_limit_and_a_capital_edit_requires_renewed_review(
        tmp_path, basket, monkeypatch):
    app, _, _ = _prepare(basket, tmp_path, monkeypatch)
    _widget(app.checkbox, "How does financing stress reach common equity?").check().run()
    _fill(app, "AAA", ("9999999999999999", "0", "1000", "Extra assets"))
    _widget(app.checkbox, "I reviewed the business links and current disclosures").check().run()
    _widget(app.checkbox, "How much weaker demand would put my portfolio over a limit?").check().run()
    _widget(app.number_input, "Maximum stock weight flagged (%)").set_value(10.)
    _widget(app.number_input, "AAA · Combined share of sales exposed (%)").set_value(100.).run()
    title = "Does financing change the demand loss that breaches the limit?"
    ev, eq = _table(app, title)
    assert ev[2] == "0.00%" and eq[1:3] == ["0.00%", "No crossing"]
    row, = _table(app, "Common equity exposure as linked demand falls")
    assert row[1:] == ["None", "BBB, CCC, DDD", "0.00%", "85.00%", "Uncertain"]
    _widget(app.text_input, "AAA · Excess cash and other nonoperating assets (USD)").input("0").run()
    assert not _table(app, title)
    assert not _widget(app.checkbox, "I reviewed the business links and current disclosures").value
