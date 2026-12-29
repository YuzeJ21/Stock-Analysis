"""The first applied year in a saved DCF is compared with an independent subsequent 10-K."""
from copy import deepcopy
from datetime import timedelta
from math import prod

import pytest
from streamlit.testing.v1 import AppTest

from src.company_sec_online_preview import _utc_timestamp
from src.holdings_dcf_outcomes import review
from src.online_research_context_store import _digest
from test_holdings_review_ui import _html
from test_holdings_sales_progress import _capture_dcf, _annual_row, pair as pair, sales_pair as sales_pair
from test_holdings_valuation import parameters
from src.online_research_tools import run_online_scenario


def _stamp(snapshot, when):
    copy = deepcopy(snapshot)
    copy["saved_at"] = when
    copy.pop("snapshot_sha256")
    copy["snapshot_sha256"] = _digest(copy)
    return copy


def _case(sales_pair):
    issuer, before, after = sales_pair
    inventory = after["filing_inventory"]
    check = dict(filing_status="checked", filing_success_at=inventory["observed_at"])
    return (issuer, [_capture_dcf(after), _capture_dcf(before, .2)], inventory, check,
            "Checked", _utc_timestamp(inventory["observed_at"]))


def test_replay_applied_sales_without_peers_or_a_new_scenario_and_reconcile_both_paths(sales_pair):
    issuer, before, after = deepcopy(sales_pair)
    for ctx in (before, after):
        ctx["peer_read_through"] = None
    args = _case((issuer, before, after))
    original = deepcopy(args)
    outcome, reason = review(*args)
    assert not reason and outcome and args == original
    assert outcome.expected[0] == pytest.approx(130.56)
    assert outcome.actual == 150
    assert outcome.sales_gap == pytest.approx(19.44)
    assert outcome.target == pytest.approx(120 * prod(1+r for r in [.088, .076, .064, .052, .04]))
    assert outcome.remaining == 4 and outcome.required == pytest.approx((outcome.target / 150)**.25 - 1)
    assert outcome.carry.sales[0] == 150 and outcome.carry.sales[1] == pytest.approx(150 * 1.076)
    assert outcome.carry.value == pytest.approx(outcome.original * 150 / 130.56)
    assert outcome.rejoin.sales[-1] == pytest.approx(outcome.target)
    assert outcome.rejoin.sales[1] == pytest.approx(150 * (1 + outcome.required))
    assert outcome.rejoin.value == pytest.approx(sum(.20 * v / 1.1**i for i, v in enumerate(outcome.rejoin.sales, 1))
                                                 + outcome.target * .20 * 1.02 / .08 / 1.1**5)


def test_one_year_has_no_remaining_target_or_invented_period(sales_pair):
    args = _case(sales_pair)
    ctx = deepcopy(sales_pair[1])
    scenario = run_online_scenario(ctx, parameters() | {"forecast_years": 1})
    ctx.update(scenario=scenario, assumptions=scenario["assumptions"])
    args[1][1] = _capture_dcf(ctx)
    result, reason = review(*args)
    assert not reason and result.remaining == 0 and result.rejoin is None and result.required is None
    assert result.carry.sales == (150.,)
    assert result.carry.value == pytest.approx(result.original * 150 / result.target)


def test_latest_before_year_end_selected_with_no_credit_for_late_or_ambiguous_saves(sales_pair):
    args = _case(sales_pair)
    saves = args[1]
    late = _stamp(_capture_dcf(sales_pair[1], .40), "2025-12-31T00:00:00+00:00")
    preferred = _stamp(_capture_dcf(sales_pair[1], .22), "2025-12-30T23:00:00+00:00")
    saves.extend((late, preferred))
    result, reason = review(*args)
    assert not reason and result.margin == .22
    saves.append(_stamp(saves[1], preferred["saved_at"]))
    assert review(*args)[0] is None
    saves[:] = [saves[0], late]
    assert review(*args)[0] is None


def test_fail_closed_on_changed_revenue_amended_or_stale_check_and_unreproducible_scenario(sales_pair):
    args = _case(sales_pair)
    issuer, saves, inv, check, status, now = args
    assert review(*args[:-1], now+timedelta(hours=25))[0] is None
    assert review(issuer, saves, inv, check, "Incomplete", now)[0] is None
    damaged = deepcopy(sales_pair[2])
    _annual_row(damaged, "2024-12-31")["fields"]["revenue"]["value"] = 121
    assert review(issuer, [*saves, _capture_dcf(damaged)], inv, check, status, now)[0] is None
    assert review(issuer, [_capture_dcf(damaged), saves[1]], inv, check, status, now)[0] is None
    bad = deepcopy(inv)
    bad["latest"]["annual"]["amendment"] = True
    assert review(issuer, saves, bad, check, status, now)[0] is None
    saves[1]["context"]["scenario"]["enterprise_value"] += 5
    saves[1] = _stamp(saves[1], saves[1]["saved_at"])
    assert review(*args)[0] is None


def _panel():
    import streamlit as st
    from src.holdings_dcf_outcomes import render
    issuer, saves, inventory, check, status, now = st.session_state.args
    key = (issuer.ticker, issuer.sec_cik)
    render(st, [issuer], {key: saves}, {key: inventory}, {key: check}, {key: status}, now, "fictional",
           project_root=st.session_state.get("root"))


def test_inspect_saved_path_and_filing_then_lose_coverage(sales_pair):
    app = AppTest.from_function(_panel, default_timeout=12)
    args = _case(sales_pair)
    app.session_state.args = args
    app.run()
    assert not app.exception and "Sales vs saved DCF" not in _html(app)
    app.checkbox(key="hp-dcf-outcomes").check().run()
    html = _html(app)
    assert not app.exception and "Sales vs saved DCF" in html and "Year-by-year sales" in html
    assert "$130.56" in html and "+$19.44" in html and "25.00%" in html
    assert len({link.proto.url for link in app.get("link_button")}) == 2
    app.session_state.args = (*args[:4], "Incomplete", args[-1])
    app.run()
    assert not app.exception and "Year-by-year sales" not in _html(app) and not app.get("link_button")
