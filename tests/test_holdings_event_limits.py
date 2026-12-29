"""Shared shocks can create or remove shortfalls between the five summary points."""
from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace

from src.holdings_event_limits import boundaries, intervals
from test_holdings_business_review import _table, _widget
from test_holdings_growth_review import _business_plan, _shared_event_app, basket as basket, plans as plans


def _model(target):
    return SimpleNamespace(plan=SimpleNamespace(operating=(100., 10., 10.)),
                           updated=((10, Decimal(2), 0), (20, Decimal(target), 0)))


def test_offsetting_business_inputs_and_simultaneous_changes_preserve_exact_thresholds():
    # EPS = 1 + 0.2x - 0.8x². Above the lower cutoff only between 6.91% and 18.09%.
    assert boundaries(_model("1.015"), (100., -8.)) == {0: True, 691: False, 1810: True}
    assert boundaries(_model("1.005"), (0., 0.)) == {0: True}
    assert boundaries(_model("1.0049"), (0., 0.)) == {0: False}
    models = {"A": (_model("0.505"), (-50., 0.)), "B": (_model("1.50495"), (50., 0.))}
    result = intervals(dict(A=Decimal(4), B=Decimal(4), C=Decimal(2)), {"A", "B"}, models, Decimal(40))
    assert [(p.start, p.end, p.below) for p in result] == [(0, 9999, {"B"}), (10000, 10000, {"A"})]
    assert all(p.status == "Within limit" and p.known == p.upper == 40 for p in result)


def test_shared_event_finds_a_brief_overlap_then_inspects_the_recovery(tmp_path, plans, monkeypatch):
    data, records = plans
    a, b, c = [replace(p, saved_at="2026-10-29T23:00:00Z") for p in records]
    records[:] = [_business_plan(a, 18.), _business_plan(b, 5.), c]
    original = tuple(records)
    app = _shared_event_app(tmp_path, data, monkeypatch)
    _widget(app.number_input, "AAA sales change (%)").set_value(-50.)
    _widget(app.number_input, "AAA margin change (pp)").set_value(0.)
    _widget(app.number_input, "BBB sales change (%)").set_value(0.)
    _widget(app.number_input, "BBB margin change (pp)").set_value(1.7).run()
    assert all(r[1] != "35.00%" for r in _table(app, "Shared event exposure by scenario"))
    _widget(app.checkbox, "Find where shared exposure crosses my limit").check().run()
    limit = "Maximum stock weight below both EPS targets (%)"
    _widget(app.number_input, limit).set_value(25.).run()
    title = "When earnings shortfalls overlap"
    details = "Operating assumptions at the selected boundary"
    assert _table(app, title) == [
        ["0.00% to 89.44%", "BBB", "20.00%", "85.00%", "Uncertain"],
        ["89.45% to 95.09%", "AAA, BBB", "35.00%", "100.00%", "Over limit"],
        ["95.10% to 100.00%", "AAA", "15.00%", "80.00%", "Uncertain"],
    ]
    assert any("First over at 89.45%" in t.value for t in app.text)
    assert [r[-1] for r in _table(app, details)] == ["2 of 2", "2 of 2"]
    _widget(app.selectbox, "Inspect the start of an interval").select_index(2).run()
    assert [r[-1] for r in _table(app, details)] == ["2 of 2", "1 of 2"]
    _widget(app.number_input, limit).set_value(35.).run()
    assert all(r[-1] == "Uncertain" for r in _table(app, title))
    _widget(app.number_input, "BBB margin change (pp)").set_value(2.).run()
    assert not _table(app, title) and _widget(app.number_input, limit).value is None
    assert tuple(records) == original
