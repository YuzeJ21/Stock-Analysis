"""Portfolio rate inversion on a synthetic basket with uncovered companies."""
from copy import deepcopy
from decimal import Decimal

from streamlit.testing.v1 import AppTest

from src.holdings_dcf_rates import stress
from src.holdings_rate_frontier import frontier, limits
from test_holdings_business_review import _table, _widget
from test_holdings_dcf_rates import _data, _model, _panel
from test_holdings_portfolio_valuation import basket as basket


def test_whole_bp_frontier_matches_exhaustive_small_domain_and_never_rescales_coverage(basket, monkeypatch):
    cases = {"A": _model(basket), "B": _model(basket, 1)}
    weights = {"A": Decimal("15"), "B": Decimal("20"), "C": Decimal("65")}
    assert limits(cases) == (1000, 400)
    assert frontier(cases, weights, 10, 35.01) == ()
    monkeypatch.setattr("src.holdings_rate_frontier.limits", lambda data: (16, 18))
    decline = stress(cases["A"], 6, 7).drop
    for target in (15, 20, 35):
        reached = {}
        for x in range(17):
            for y in range(19):
                names = tuple(name for name, c in cases.items() if stress(c, x, y).drop >= decline)
                if sum(weights[n] for n in names) >= target:
                    reached[x, y] = names
        expected = {(x, y): names for (x, y), names in reached.items()
                    if (x-1, y) not in reached and (x, y-1) not in reached}
        rows = frontier(cases, weights, decline, target)
        assert len(expected) > 1 and {(p.rise, p.cut): p.flagged for p in rows} == expected
        assert all(a.cut < b.cut and a.rise > b.rise for a, b in zip(rows, rows[1:]))


def test_owner_starts_with_exposure_then_reprices_the_same_models_without_modifying_saved_cases(basket):
    data = _data(basket)
    original = deepcopy(data)
    app = AppTest.from_function(_panel, default_timeout=20)
    app.session_state.data = data
    app.run()
    _widget(app.number_input, "Flag EV declines of at least (%)").set_value(10.)
    _widget(app.checkbox, "Which rate changes would reach my exposure limit?").check().run()
    _widget(app.number_input, "Stock weight to reach (%)").set_value(35.).run()
    title = "Holdings at the exposure boundary"
    initial = _table(app, title)
    assert initial[0][-2:] == ["AAA, BBB", "35.00%"] and len(initial) == 2
    _widget(app.selectbox, "Inspect a minimum rate combination").select_index(1).run()
    example = _table(app, title)
    assert len(example) == 3 and all(r[-1] != "35.00%" for r in example[1:])
    _widget(app.button, "Use this combination in the model comparison").click().run()
    assert _widget(app.number_input, "Increase in WACC (bp)").value == int(example[0][1])
    assert _widget(app.number_input, "Cut to terminal growth (bp)").value == int(example[0][2])
    assert _table(app, "Stock weights by model sensitivity")[0][-1] == "35.00%"
    assert original == data
    data["checks"][data["profile"].positions[-1].identity]["price_status"] = "stale"
    app.run()
    assert not _table(app, title) and _table(app, "Common rate stress on saved DCFs")
