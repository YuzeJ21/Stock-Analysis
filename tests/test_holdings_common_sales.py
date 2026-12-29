"""One model year, identical annual evidence, separate equity and enterprise tests."""
from dataclasses import replace
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from src.holdings_common_sales import compare, reconcile
from src.holdings_dcf_progress import progress
from src.holdings_growth_review import GrowthChange
from src.holdings_hurdle_store import OperatingHurdle
from test_holdings_business_review import _table, _widget
from test_holdings_dcf_progress import _sample, pair as pair, sales_pair as sales_pair


def _plan(company, history):
    save = history[0]
    plan = OperatingHurdle(*company.key, save["snapshot_id"], save["snapshot_sha256"], 1, 0., 15., 30.,
                           "2026-03-01T12:00:00Z", .0002, 20., .00001)
    cases = ((Decimal(15), Decimal(4), 0), (Decimal(30), Decimal(2), 0))
    current = save["context"]["peer_read_through"]["subject"]
    return GrowthChange(plan, date(2026, 12, 31), 1, cases, cases, current, current)


def test_first_year_is_not_repeated_when_solving_different_growth_rates(sales_pair):
    company, history, context = _sample(sales_pair)
    case, _ = progress(company, history, context, {}, "revision")
    change = _plan(company, history)
    one = compare(case, change)
    assert one.factor == 1 and one.first == one.exit_sales == Decimal("163.2")
    assert one.eps == Decimal("3.264") and one.short == 1
    low, high = one.hurdles
    assert (low.sales, low.remaining, low.binding) == (200, 65, "Earnings")
    assert (high.sales, high.remaining, high.binding) == (100, Decimal("28.2"), "DCF")
    assert high.enterprise == pytest.approx(case.value) and low.enterprise > case.value
    later = replace(case, rates=(.088, .25, -.2, .5))
    three = compare(later, replace(change, remaining=3))
    assert three.factor == 1 and three.first == three.exit_sales == one.exit_sales
    assert compare(later, replace(change, remaining=2)).hurdles[0].sales == 160
    with pytest.raises(ValueError, match="explicit"):
        compare(later, replace(change, remaining=5))
    with pytest.raises(ValueError, match="positive"):
        compare(later, replace(change, plan=replace(change.plan, margin_pct=0.)))
    with pytest.raises(ValueError, match="positive"):
        compare(replace(later, margin=-.1), change)


def test_only_identical_verified_annual_and_quarterly_bases_and_pre_filing_plans_qualify(sales_pair):
    company, history, context = _sample(sales_pair)
    change = _plan(company, history)
    def check(c=company, ch=change, ctx=context):
        return reconcile(c, history, ch, ctx, {}, "r")
    item, issue = check()
    assert item and not issue, issue
    assert not check(ch=replace(change, current=dict(change.current, accession="different")))[0]
    assert not check(ch=replace(change, end=date(2027, 12, 31)))[0]
    late = replace(change.plan, saved_at=company.latest.accepted_at.isoformat())
    assert not check(ch=replace(change, plan=late))[0]
    assert not check(ctx=dict(context, incomplete={company.key}))[0]
    assert not check(c=replace(company, reports=company.reports[:-1]))[0]


def _panel():
    import streamlit as st
    from src.holdings_common_sales import render_paths
    render_paths(st, **st.session_state.data)


def test_unknown_holdings_keep_their_weight_and_changed_evidence_withdraws_the_trial(sales_pair, tmp_path):
    company, history, context = _sample(sales_pair)
    change = _plan(company, history)
    key, other = company.key, ("OTHER", "0000004934")
    data = dict(companies={key: company, other: None}, available={key: (change,)}, issues={other: "Missing plan"},
                values={key[0]: Decimal(25), other[0]: Decimal(75)}, history={key: history}, context=context,
                root=tmp_path, profile=SimpleNamespace(revision="r"), review_sources=None)
    app = AppTest.from_function(_panel)
    app.session_state.data = data
    app.run()
    assert _table(app, "Earnings gaps by stock weight")[1::2] == [
        ["One missed", key[0], "25.00%"], ["Unknown", "OTHER", "75.00%"]]
    assert _table(app, "One sales path for both models")[0][2:5] == ["$200.00", "Earnings", "$65.00"]
    assert len(app.get("link_button")) == 4
    data["preferred"] = other[0]
    app.run()
    assert _widget(app.selectbox, "Inspect a common sales path").value is None
    assert not _table(app, "One sales path for both models") and not app.get("link_button")
    _widget(app.selectbox, "Inspect a common sales path").select(key[0]).run()
    trial = "My sales scenario across both models"
    entry = "Try remaining sales in both models (USD)"
    _widget(app.number_input, entry).set_value(0.).run()
    assert [r[-1] for r in _table(app, trial)] == ["Neither met", "Only earnings"]
    _widget(app.number_input, entry).set_value(28.2).run()
    assert [r[-1] for r in _table(app, trial)] == ["Only DCF", "Both met"]
    _widget(app.number_input, entry).set_value(65.).run()
    assert [r[-1] for r in _table(app, trial)] == ["Both met", "Both met"]
    context["incomplete"].add(key)
    app.run()
    assert not _table(app, trial) and not app.number_input
    assert _table(app, "Earnings gaps by stock weight")[-1][-1] == "100.00%"
