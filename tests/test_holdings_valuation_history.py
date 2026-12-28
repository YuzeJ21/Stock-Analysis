"""Saved valuation changes must be reproducible and scoped to the selected issuer."""
from copy import deepcopy
from datetime import date

import pytest
from streamlit.testing.v1 import AppTest

from src.holdings_valuation_history import valuation_comparison
from src.online_research_context_store import _snapshot
from src.online_research_tools import run_online_scenario
from test_holdings_valuation import FICT, _source, _with_references, parameters

TODAY = date(2026, 12, 23)


def _case(*, target=None, **changes):
    context = _source()
    result = run_online_scenario(context, parameters() | changes, assumed_enterprise_value=target)
    context.update(scenario=result, assumptions=result["assumptions"])
    return _snapshot(context)


def test_explain_saved_enterprise_value_difference_without_changing_any_input():
    a, b = _case(), _case(fcf_margin=.25, wacc=.11)
    original = deepcopy((a, b))
    report = valuation_comparison(FICT, a, b, today=TODAY)
    first, last = (v["context"]["scenario"]["enterprise_value"] for v in (a, b))
    assert report["enterprise_change"] == pytest.approx(last - first)
    assert report["revenue_effect"] == pytest.approx(0)
    assert report["input_effect"] == pytest.approx(last - first)
    assert "FCFF margin 20% → 25%" in report["inputs"] and "WACC 10% → 11%" in report["inputs"]
    assert (a, b) == original


def test_saved_inputs_replay_at_later_revenue_and_never_cross_the_discount_rate():
    from src.holdings_valuation_history import _assumption_steps

    context = _source()
    high = parameters() | dict(revenue_growth=.30, fcf_margin=.23, wacc=.09, terminal_growth=.05, forecast_years=4)
    low = parameters() | dict(revenue_growth=.06, fcf_margin=.15, wacc=.05, terminal_growth=.04, forecast_years=7)
    for left, right in ((high, low), (low, high)):
        original = deepcopy((left, right))
        start, end = (run_online_scenario(context, p) for p in (left, right))
        paths = _assumption_steps(context, left, right, start, end)
        assert len(paths) == 2
        for steps in paths:
            inputs, value = left.copy(), start
            assert {field for field, _, _ in steps} == set(left) and len(steps) == 5
            for field, before, after in steps:
                inputs[field] = right[field]
                assert inputs["wacc"] > inputs["terminal_growth"]
                expected = run_online_scenario(context, inputs)
                assert before == value and after == expected
                value = after
            assert value == end
            assert sum(b["enterprise_value"] - a["enterprise_value"] for _, a, b in steps) == pytest.approx(
                end["enterprise_value"] - start["enterprise_value"])
        assert (left, right) == original


def test_saved_assumption_detail_withholds_incomplete_steps_without_erasing_the_total(monkeypatch):
    from src import holdings_valuation_history as module

    first, last = _case(), _case(fcf_margin=.25, wacc=.11)
    report = valuation_comparison(FICT, first, last, today=TODAY)
    monkeypatch.setattr(module, "run_online_scenario", lambda *_: {"status": "withheld"})
    assert not module._assumption_steps(last["context"], *report["assumption_replay"])
    assert report["input_effect"] == report["after_ev"] - report["before_ev"]


@pytest.mark.parametrize("problem", ["different issuer", "changed EV", "missing", "future", "annual amendment"])
def test_no_change_is_asserted_for_unverified_evidence(problem):
    a, b = _case(), _case(fcf_margin=.3)
    inventory = None
    today = TODAY
    if problem == "different issuer":
        b = _snapshot(dict(b["context"], sec_cik="0000001111"))
    elif problem == "changed EV":
        b["context"]["scenario"]["enterprise_value"] += 1
        b = _snapshot(b["context"])
    elif problem == "missing":
        b = _snapshot(_source())
    elif problem == "future":
        today = date(2020, 1, 1)
    else:
        from test_holdings_fundamentals import _amended, _context
        inventory = _context(_amended)["filing_inventory"]
    assert valuation_comparison(FICT, a, b, today=today, inventory=inventory)["enterprise_change"] is None


def test_a_changed_revenue_amount_under_one_filing_identifier_is_not_a_new_year_of_growth():
    from src.online_research_context_store import _digest
    from test_holdings_fundamentals import _context

    def higher_revenue(facts, filings):
        for row in facts["Revenues"]["units"]["USD"]:
            if row["end"] == "2025-12-31" and row["form"] == "10-K":
                row["val"] *= 2

    updated = _context(higher_revenue)
    result = run_online_scenario(updated, parameters() | {"fcf_margin": .3})
    updated.update(scenario=result, assumptions=result["assumptions"])
    first, second = _case(), _snapshot(updated)
    for snapshot in (first, second):
        snapshot["saved_at"] = snapshot["observed_at"]
        snapshot.pop("snapshot_sha256")
        snapshot["snapshot_sha256"] = _digest(snapshot)
    report = valuation_comparison(FICT, first, second, today=TODAY)
    assert report["enterprise_change"] is None and "revenue_effect" not in report
    assert not report["latest"]["annual"] and not report["earlier"]["annual"]
    app = AppTest.from_function(_panel, default_timeout=15)
    app.session_state["issuer"] = FICT
    app.session_state["saved"] = [second, first]
    app.run()
    assert not app.exception and any("conflicting annual revenue" in c.value for c in app.caption)
    assert not app.radio and not any(w.label.startswith("Assumed enterprise value") for w in app.number_input)
    assert not any("Revenue effect" in m.value for m in app.markdown)
    assert not any("Compare required FCFF margins" in c.label for c in app.checkbox)
    assert any(b.label == "Open both saved versions" for b in app.button)


def test_same_dated_pe_does_not_become_a_new_price_move():
    issuer, context = _with_references()
    saved = _snapshot(context)
    report = valuation_comparison(issuer, saved, saved, today=TODAY)
    assert report["pe_change"] is None
    assert report["earlier"]["peer"]["subject"]["multiple"] == 30


def test_only_forward_closes_on_the_same_earnings_basis_show_a_multiple_change():
    issuer, context = _with_references()
    latest = _snapshot(deepcopy(context))
    peers = context["peer_read_through"]
    for row in (peers["subject"], *peers["peers"]):
        row.update(price_date="2026-10-29", price_history_last_date="2026-10-29")
    context["price_context"].update(last_price_date="2026-10-29", close=25.)
    peers["subject"].update(price=25., multiple=25.)
    peers["premium_fraction"] = 0.
    earlier = _snapshot(context)
    assert valuation_comparison(issuer, earlier, latest, today=TODAY)["pe_change"] == 5
    assert valuation_comparison(issuer, latest, earlier, today=TODAY)["pe_change"] is None
    peers["subject"]["period_start"] = "2025-01-03"
    changed = valuation_comparison(issuer, _snapshot(context), latest, today=TODAY)
    assert changed["earlier"]["peer"] and changed["latest"]["peer"] and changed["pe_change"] is None


def _panel():
    from datetime import date
    import streamlit as st
    from src.holdings_valuation import render_holdings_valuation
    issuer = st.session_state.issuer
    key = issuer.ticker, issuer.sec_cik
    saved = st.session_state.saved
    render_holdings_valuation(st, (issuer,), {key: saved[0]}, history={key: saved},
                              today=date(2026, 12, 23), checks=st.session_state.get("checks"))


def test_dcf_history_exposes_order_sensitive_effects_and_clears_them_on_a_new_pair():
    app = AppTest.from_function(_panel, default_timeout=15)
    app.session_state["issuer"] = FICT
    first, second = _case(fcf_margin=-.10, revenue_growth=.02), _case(fcf_margin=.10, revenue_growth=.06)
    other = _case(fcf_margin=.20, revenue_growth=.06)
    app.session_state["saved"] = [second, first, other]
    app.run()

    def details():
        assert not app.exception
        return "".join(m.value for m in app.markdown if "Saved DCF changes by assumption" in m.value)

    def control():
        return next(c for c in app.checkbox if c.label == "Explain the saved assumption change")

    assert not details()
    control().check().run()
    assert all(word in details() for word in ("Revenue growth", "FCFF margin", "2% → 6%", "Other order"))
    assert any("Revenue growth" in c.value and "reverses" in c.value for c in app.caption)
    next(b for b in app.selectbox if b.label == "Compare latest save with").select(other["snapshot_id"]).run()
    assert not details() and not control().value
    control().check().run()
    assert "FCFF margin" in details() and "Other order" not in details()
    assert not any("reverses" in c.value for c in app.caption)


@pytest.mark.parametrize("change", [{"wacc": .101}, {"terminal_growth": .03}, {"wacc": .09}])
def test_rate_step_reprices_the_same_cash_flows_before_including_a_change_in_growth(change):
    from src.holdings_valuation_history import _rate_parts

    context = _source()
    first = run_online_scenario(context, parameters())
    revised = parameters() | change
    last = run_online_scenario(context, revised)
    parts = _rate_parts(first, last)
    if change == {"wacc": .09}:
        assert parts is None
        return
    r, g = revised["wacc"], revised["terminal_growth"]
    flows = first["projected_fcfs"]
    fixed = sum(amount / (1 + r)**i for i, amount in enumerate(flows, 1))
    fixed += flows[-1] * (1 + g) / (r - g) / (1 + r)**len(flows)
    assert parts == pytest.approx((fixed - first["enterprise_value"], last["enterprise_value"] - fixed))
    assert sum(parts) == pytest.approx(last["enterprise_value"] - first["enterprise_value"])
    if "wacc" in change:
        assert parts[0] < 0 < sum(parts)


def test_history_exposes_a_higher_discount_rate_that_raises_value_through_the_growth_path():
    app = AppTest.from_function(_panel, default_timeout=15)
    app.session_state["issuer"] = FICT
    app.session_state["saved"] = [_case(wacc=.101), _case()]
    app.run()
    next(c for c in app.checkbox if c.label == "Explain the saved assumption change").check().run()
    assert not app.exception
    table = next(m.value for m in app.markdown if "When rates change the growth path" in m.value)
    assert all(text in table for text in ("WACC", "4% → 10%", "Fixed cash flows", "Growth path effect"))
    assert any("reversed the direction" in c.value for c in app.caption)


def test_saved_reverse_comparison_holds_one_target_recalculates_both_and_resets_on_pair_change():
    from src.online_scenario_ui import _amount, _rate

    target = run_online_scenario(_source(), parameters())["enterprise_value"]
    earlier = _case(target=target / 2)
    later = _case(target=target, wacc=.12, fcf_margin=.27)
    other = _case(revenue_growth=.01)
    original = deepcopy([later, earlier, other])
    app = AppTest.from_function(_panel, default_timeout=15)
    app.session_state["issuer"] = FICT
    app.session_state["saved"] = [later, earlier, other]
    app.run()

    def reverse():
        assert not app.exception
        return next((m.value for m in app.markdown if "FCFF margins required at" in m.value), "")

    def control():
        return next(c for c in app.checkbox if "Compare required FCFF margins" in c.label)

    def choose(index):
        next(b for b in app.selectbox if b.label == "Enterprise value for both saves").select_index(index).run()

    assert not reverse()
    control().check().run()
    required = later["context"]["scenario"]["reverse_dcf"]["required_fcff_margin"]
    assert all(word in reverse() for word in ("Earlier", "Later", _amount(target), "0.00 pp", _rate(required)))
    assert any("Same growth input" in c.value and "4% → 10%" in c.value for c in app.caption)
    assert any(f"Required margin change · {100 * (required - .2):+.2f} pp" in c.value for c in app.caption)
    choose(1)
    assert _amount(target / 2) in reverse() and "−10.00 pp" in reverse() and _rate(required / 2) in reverse()
    choose(2)
    assert not reverse()

    def enter(amount):
        next(w for w in app.number_input if w.label == "Enterprise value to test (full USD)").set_value(amount).run()

    enter(0.)
    assert not reverse() and any("positive enterprise value" in w.value for w in app.warning)
    enter(target * 2.2)
    assert "Above 45% limit" in reverse() and "+24.00 pp" in reverse()
    assert not any("Required margin change" in c.value for c in app.caption)
    assert any("Revenue effect" in m.value for m in app.markdown)
    next(b for b in app.selectbox if b.label == "Compare latest save with").select(other["snapshot_id"]).run()
    assert not reverse() and not control().value and app.session_state["saved"] == original


def test_select_earlier_snapshot_and_reopen_exact_comparison():
    app = AppTest.from_function(_panel, default_timeout=15)
    app.session_state["issuer"] = FICT
    latest, earlier, oldest = _case(fcf_margin=.27), _case(fcf_margin=.25), _case()
    app.session_state["saved"] = [latest, earlier, oldest]
    app.run()
    assert not app.exception
    next(b for b in app.selectbox if b.label == "Compare latest save with").select(oldest["snapshot_id"]).run()
    assert not app.exception and any("FCFF margin 20% → 27%" in c.value for c in app.caption)
    next(b for b in app.button if b.label == "Open both saved versions").click().run()
    assert app.query_params["research_baseline"] == [oldest["snapshot_id"]]
    assert app.query_params["research_snapshot"] == [latest["snapshot_id"]]


def test_a_statement_only_refresh_does_not_hide_the_previous_pair_or_change_the_active_model():
    app = AppTest.from_function(_panel, default_timeout=15)
    app.session_state["issuer"] = FICT
    current = _snapshot(_source())
    later, earlier = _case(fcf_margin=.25), _case()
    app.session_state["saved"] = [current, later, earlier]
    app.run()
    assert not app.exception
    assert any("two reproducible" in c.value for c in app.caption)
    assert not any("Saved assumptions" in c.value for c in app.caption)
    next(x for x in app.selectbox if x.label == "Later valuation save").select(later["snapshot_id"]).run()
    assert not app.exception and any("FCFF margin 20% → 25%" in c.value for c in app.caption)
    assert any("Historical pair" in c.value for c in app.caption)
    assert not any("Saved assumptions" in c.value for c in app.caption)
    next(b for b in app.button if b.label == "Open both saved versions").click().run()
    assert app.query_params["research_baseline"] == [earlier["snapshot_id"]]
    assert app.query_params["research_snapshot"] == [later["snapshot_id"]]
