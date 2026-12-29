"""Opposite business effects can make a shared demand scenario internally inconsistent."""
from dataclasses import replace
from fractions import Fraction

from src.holdings_demand_limits import Requirement, conflicts, solve
from test_holdings_business_review import _table, _widget
from test_holdings_growth_review import _business_plan, _shared_event_app, basket as basket, plans as plans


def test_joint_grid_includes_exact_ties_and_diagnoses_only_one_at_a_time_conflicts():
    up = Requirement("Supplier", Fraction(2), Fraction(1, 500))
    down = Requirement("Loss-making line", Fraction(-1), Fraction(-1, 1000))
    fixed = Requirement("Fixed spending", Fraction(1), Fraction(0))
    assert solve(-9999, [up, down]).label == "10.00%"
    assert solve(-9999, [up, down, fixed]).fixed == ("Fixed spending",)
    one, = conflicts(-9999, [up, down, fixed])
    assert one[0] == fixed.name and one[2:] == (1000, 1)
    harder = replace(up, gap=Fraction("2.00001"))
    assert not solve(-9999, [harder, down]).possible
    assert [row[2:] for row in conflicts(-9999, [harder, down])] == [
        (1000, Fraction("0.00001")), (1001, Fraction("0.001"))]
    assert not list(conflicts(-9999, [harder, fixed, down]))
    edge = replace(down, gap=Fraction(10))
    assert solve(-10000, [edge]).label == "-100.00%"
    assert not solve(-9999, [edge]).possible


def test_spending_can_eliminate_the_common_demand_range_and_blank_cases_drop_out(
        tmp_path, plans, monkeypatch):
    data, records = plans
    a, b, c = [replace(p, saved_at="2026-10-29T23:00:00Z") for p in records]
    records[:] = [_business_plan(a, 18.), _business_plan(b, 10.), c]
    before = tuple(records)
    app = _shared_event_app(tmp_path, data, monkeypatch)
    _widget(app.checkbox, "Model one demand change through exposed sales").check().run()
    _widget(app.number_input, "Demand change from plan (%)").set_value(5.)
    for name, flow in (("AAA", 20.), ("BBB", -10.)):
        _widget(app.number_input, name+" sales exposed (%)").set_value(100.)
        _widget(app.number_input, name+" earnings per changed sales dollar (cents)").set_value(flow)
    app.run()
    _widget(app.checkbox, "Can exit earnings and reinvestment both hold up?").check().run()
    option = "Can one demand change satisfy all modeled companies?"
    for name, margin in (("AAA", 20.), ("BBB", 10.)):
        _widget(app.number_input, name+" operating cash margin (%)").set_value(margin)
    _widget(app.number_input, "AAA exit PP&E (USD millions)").set_value(21.).run()
    assert not any(w.label == option for w in app.checkbox)
    _widget(app.number_input, "BBB exit PP&E (USD millions)").set_value(7.).run()
    _widget(app.checkbox, option).check().run()
    title = "Common demand changes that meet exit requirements"
    easy, hard = _table(app, title)
    assert easy[1:3] == ["-40.00% to 33.33%", "5.00% to 33.33%"]
    assert hard[1:3] == ["None", "None"] and "AAA earnings" in hard[3] and "BBB earnings" in hard[4]
    gap, = _table(app, "Which requirement conflicts with the others?")
    assert gap[1].startswith("BBB earnings") and gap[-2:] == ["10.00%", "$4.33"]
    _widget(app.number_input, "AAA exit PP&E (USD millions)").set_value(30.).run()
    assert _table(app, title)[0][2] == "None"
    assert _table(app, title)[0][3] == "AAA spending · 50.00%"
    _widget(app.number_input, "BBB exit PP&E (USD millions)").set_value(None).run()
    assert not _table(app, title) and any("Joint coverage · 15.00%" in x.value for x in app.caption)
    assert tuple(records) == before
