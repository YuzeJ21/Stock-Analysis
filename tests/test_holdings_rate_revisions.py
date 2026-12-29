"""Compare the same rate shock on two sets of independently reproduced saved scenarios."""
from copy import deepcopy
from datetime import timedelta

import pytest
from streamlit.testing.v1 import AppTest

from src.holdings_dcf_progress import verified_dcf
from src.holdings_dcf_rates import stress
from src.holdings_rate_revisions import attribute
from src.online_research_context_store import _digest, _snapshot
from src.online_research_tools import run_online_scenario
from test_holdings_business_review import _table, _widget
from test_holdings_dcf_rates import _data, _panel
from test_holdings_portfolio_valuation import basket as basket
from test_holdings_valuation import parameters, PEER_NOW


def _append(saves, rate, *, minutes=5, growth=.1):
    context = deepcopy(saves[0]["context"])
    model = run_online_scenario(context, parameters() | dict(wacc=rate, revenue_growth=growth))
    context.update(scenario=model, assumptions=model["assumptions"])
    save = _snapshot(context)
    save["saved_at"] = (PEER_NOW + timedelta(minutes=minutes)).isoformat()
    save.pop("snapshot_sha256")
    save["snapshot_sha256"] = _digest(save)
    saves.append(save)


def _versions(basket):
    data = _data(basket)
    data["now"] += timedelta(minutes=10)
    first, second, *_ = data["history"].values()
    _append(first, .06)
    _append(second, .15, growth=.22)
    return data


def test_change_in_sensitivity_sums_both_effects_and_refuses_an_ambiguous_cutoff(basket):
    data = _versions(basket)
    context = data | dict(issuers={(s.ticker, s.sec_cik): s for s in data["issuers"]})
    for i, (key, saves) in enumerate(list(data["history"].items())[:2]):
        args = key, saves, context, {}, "v1"
        before, _ = verified_dcf(*args, saved_through=PEER_NOW)
        after, _ = verified_dcf(*args)
        old, new = stress(before, 100, 0), stress(after, 100, 0)
        rates, path = attribute(before, after, old, new)
        assert rates + path == pytest.approx(new.drop - old.drop)
        assert abs(path) < 1e-10 if not i else abs(path) > .001
        _append(saves, .08, minutes=0)
        assert not verified_dcf(*args, saved_through=PEER_NOW)[0]
        assert verified_dcf(*args)[0] == after


def test_shock_history_keeps_unmeasured_weights_and_separates_price_staleness_from_model_comparison(basket):
    data = _versions(basket)
    original = deepcopy(data)
    app = AppTest.from_function(_panel, default_timeout=15)
    app.session_state.data = data
    app.run()
    for label, value in (("Increase in WACC (bp)", 100), ("Cut to terminal growth (bp)", 0),
                         ("Flag EV declines of at least (%)", 15.)):
        _widget(app.number_input, label).set_value(value)
    app.run()
    _widget(app.checkbox, "Has the same shock become more consequential since an earlier save?").check().run()
    _widget(app.selectbox, "Include earlier DCFs saved through (UTC)").select(PEER_NOW.isoformat()).run()
    changes = "Same shock across saved models"
    weights = "Changes in rate sensitivity at current weights"
    assert [r[-1] for r in _table(app, changes)] == ["Newly flagged", "Below both"]
    assert _table(app, changes)[0][1:3] == ["11.31%", "20.20%"]
    assert [r[-1] for r in _table(app, weights)] == ["15.00%", "0.00%", "0.00%", "20.00%", "65.00%"]
    assert [r[2] for r in _table(app, "Assumptions behind the change for AAA")] == ["10.00%", "6.00%"]
    assert len(app.get("link_button")) == 2 and data == original
    _widget(app.number_input, "Flag EV declines of at least (%)").set_value(10.).run()
    assert [r[-1] for r in _table(app, changes)] == ["Flagged both", "Cleared"]
    key = next(iter(data["history"]))
    data["checks"][key]["price_status"] = "stale"
    app.run()
    assert not _table(app, weights) and len(_table(app, changes)) == 2
    data["history"][key].pop(0)
    app.run()
    assert [r[0] for r in _table(app, changes)] == ["BBB"]
    assert any("AAA · Earlier model unavailable" in c.value for c in app.caption)
