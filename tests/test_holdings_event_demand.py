"""One hypothetical demand move affects only the stated portion of each business."""
from dataclasses import replace
from decimal import Decimal

import pytest

from src.holdings_event_demand import Demand
from src.holdings_event_limits import boundaries
from src.holdings_event_valuation import scenario_path
from test_holdings_business_review import _table, _widget
from test_holdings_event_limits import _model
from test_holdings_growth_review import _business_plan, _shared_event_app, basket as basket, plans as plans


def test_affine_earnings_preserve_a_half_cent_cutoff_and_explain_unreachable_targets():
    change = _model("1.005")
    demand = Demand(-20., 50., 0.)
    end = scenario_path(change, demand)[100]
    assert end.sales == 90 and end.eps == 1 and end.short == 2
    assert boundaries(change, demand) == {0: True}
    assert demand.required(Decimal(100), Decimal(10), Decimal(11)) == "Unreachable · no effect"
    assert Demand(10, 0, 50).required(Decimal(100), Decimal(10), Decimal(10)) == "Already met · no effect"
    for flow, needed, expected in ((30, 11, "At least 6.667%"), (-30, 11, "At most -6.667%"),
                                   (-10, 16, "Unreachable"), (20, 0, "Any valid change")):
        model = Demand(20, 50, flow)
        assert model.required(Decimal(100), Decimal(10), Decimal(needed)) == expected
    assert boundaries(_model("0.9"), Demand(-50, 50, 20)) == {0: False, 2100: True}
    with pytest.raises(ValueError):
        Demand(-101, 0, 0)
    with pytest.raises(ValueError):
        Demand(10, 101, 10)
    with pytest.raises(ValueError, match="removes all sales"):
        scenario_path(change, Demand(-100., 100., 50.))


def test_demand_drives_coverage_cash_and_post_filing_replay_from_the_same_assumptions(
        tmp_path, plans, monkeypatch):
    data, records = plans
    a, b, c = [replace(p, saved_at="2026-10-29T23:00:00Z") for p in records]
    first = _business_plan(a, 18.)
    records[:] = [first, _business_plan(b, 5.), c,
                  replace(first, revenue_m=200., saved_at="2026-10-31T01:30:00Z")]
    original = tuple(records)
    app = _shared_event_app(tmp_path, data, monkeypatch)
    _widget(app.checkbox, "Model one demand change through exposed sales").check().run()
    _widget(app.number_input, "Demand change from plan (%)").set_value(-40.)
    _widget(app.number_input, "AAA sales exposed (%)").set_value(75.).run()
    title = "Demand through exposed sales"
    assert not _table(app, title)
    _widget(app.number_input, "AAA earnings per changed sales dollar (cents)").set_value(30.)
    _widget(app.number_input, "BBB sales exposed (%)").set_value(50.)
    _widget(app.number_input, "BBB earnings per changed sales dollar (cents)").set_value(-10.).run()
    assert [r[2:] for r in _table(app, title)] == [
        ["$75.00", "−$30.00", "−$9.00", "$1.80", "$0.90"],
        ["$50.00", "−$20.00", "+$2.00", "$0.50", "$0.70"]]
    thresholds = _table(app, "Demand needed for each earnings target")
    assert thresholds[0][-1] == "At least 8.889%" and thresholds[-1][-1] == "At most -33.334%"
    assert _table(app, "Shared event exposure by scenario")[-1][1:] == ["15.00%", "15.00%", "AAA", "BBB"]
    _widget(app.checkbox, "Can exit earnings and reinvestment both hold up?").check()
    _widget(app.checkbox, "Replay the event with my latest post-filing plans").check().run()
    _widget(app.number_input, "AAA operating cash margin (%)").set_value(20.)
    _widget(app.number_input, "AAA exit PP&E (USD millions)").set_value(15.).run()
    assert _table(app, "Minimum exit sales in USD millions")[0][2] == "$70.00"
    assert _table(app, "Full event EPS gaps under both plans")[0][2] == "$0.90 → $1.80"
    _widget(app.number_input, "Demand change from plan (%)").set_value(0.).run()
    assert _table(app, title)[0][-1] == "$1.80"
    assert _table(app, "Minimum exit sales in USD millions")[0][2] == "$100.00"
    assert _table(app, "Full event EPS gaps under both plans")[0][2] == "$1.80 → $3.60"
    assert tuple(records) == original
