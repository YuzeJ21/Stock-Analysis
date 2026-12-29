"""Use synthetic weights to distinguish material uncertainty from unsupported models without leverage."""
from copy import deepcopy
from decimal import Decimal

import pytest
from streamlit.testing.v1 import AppTest

from src.holdings_exposure_resolution import resolve
from test_holdings_business_review import _table, _widget
from test_holdings_dcf_rates import _data, _panel, basket as basket


def test_minimal_decisive_sets_respect_ties_equality_and_unrounded_weights():
    values = {name: Decimal(x) for name, x in (("A", 30), ("B", 25), ("C", 25), ("D", 20))}
    missing = {"B", "C", "D"}
    item = resolve(values, {"A"}, missing, 75)
    assert item.status == "Unresolved"
    assert item.breach == (("B", "C"),)
    assert item.clear == (("B",), ("C",))
    assert resolve(values, {"A"}, missing, 100).status == "Within limit"
    assert resolve(values, {"A"}, missing, Decimal("29.9999")).status == "Above limit"
    assert resolve(values, {"A"}, missing, 30).clear == (("B", "C", "D"),)
    assert resolve(values, {"A"}, missing, Decimal("74.9999")).breach == (
        ("B", "C"), ("B", "D"), ("C", "D"))
    with pytest.raises(ValueError):
        resolve(values, {"A"}, {"A", "C"}, 60)
    with pytest.raises(ValueError):
        resolve(values, set(), {"UNKNOWN"}, 60)


def test_rate_review_identifies_decisive_missing_model_and_clears_scenario_when_inputs_change(basket):
    app = AppTest.from_function(_panel, default_timeout=15)
    data = _data(basket)
    original = deepcopy(data)
    app.session_state.data = data
    app.run()
    for label, value in [("Increase in WACC (bp)", 150), ("Cut to terminal growth (bp)", 50),
                         ("Flag EV declines of at least (%)", 10.)]:
        _widget(app.number_input, label).set_value(value)
    app.run()
    prompt = "Which missing results could change my exposure conclusion?"
    _widget(app.checkbox, prompt).check().run()
    cap = "Stock weight limit for this scenario (%)"
    _widget(app.number_input, cap).set_value(50.).run()
    title = "Missing evidence that can change the limit"
    a, b = _table(app, title)
    assert a[:2] == ["DDD", "50.00%"] and a[3:] == ["Above limit", "Within limit", "Yes"]
    assert b[:2] == ["CCC", "15.00%"] and b[-1] == "No"
    assert "positive projected cash flows" in b[2]
    pick = "Assume these unresolved holdings are flagged"
    assert _widget(app.multiselect, pick).options == ["DDD"]
    _widget(app.number_input, cap).set_value(90.).run()
    assert any("Fewest flagged results" in t.value and "· 2" in t.value for t in app.text)
    _widget(app.multiselect, pick).select("CCC").run()
    _widget(app.multiselect, "Assume these unresolved holdings are clear").select("DDD").run()
    assert any("Hypothetical · Within limit · 50.00% to 50.00%" in t.value for t in app.text)
    assert data == original
    _widget(app.number_input, "Cut to terminal growth (bp)").set_value(20).run()
    assert not _table(app, title) and not _widget(app.checkbox, prompt).value
    data["checks"][data["profile"].positions[-1].identity]["price_status"] = "stale"
    app.run()
    assert not any(w.label == prompt for w in app.checkbox) and _table(app, "Common rate stress on saved DCFs")
