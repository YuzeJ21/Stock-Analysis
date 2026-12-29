"""Two independent demand shocks can hit some of the same sales."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from src import holdings_demand_history as history, holdings_portfolio_tests as journal
from src.holdings_event_demand import Demand
from src.holdings_joint_demand import endpoints
from test_holdings_business_review import _table, _widget
from test_holdings_demand_history import _open, _setup, basket as basket, plans as plans
from test_holdings_valuation import PEER_NOW


def _change():
    return SimpleNamespace(plan=SimpleNamespace(operating=(100, 18, 10)),
                           updated=((15, Decimal(2), 0), (30, Decimal(1), 0)))


def test_exposures_above_one_hundred_percent_force_overlap_and_order_matters_only_for_earnings():
    a, b = Demand(-50, 80, 20), Demand(25, 70, 40)
    cases = endpoints(_change(), a, b)
    assert [r.overlap for r in cases] == [50, 50, 70, 70]
    low_ab, low_ba, high_ab, high_ba = (r.point for r in cases)
    assert low_ab.sales == low_ba.sales == Decimal("71.25")
    assert high_ab.sales == high_ba.sales == Decimal("68.75")
    assert low_ab.eps == Decimal("1.45") and low_ba.eps == Decimal("1.575")
    assert high_ab.eps == Decimal("1.35") and high_ba.eps == Decimal("1.525")
    assert {r.point.eps for r in cases} == {r.point.eps for r in endpoints(_change(), b, a)}


def test_zero_and_destructive_cases_do_not_create_a_false_earnings_range():
    a, b = Demand(-100, 50, 30), Demand(-100, 50, 40)
    with pytest.raises(ValueError, match="removes all sales"):
        endpoints(_change(), a, b)
    single, = endpoints(_change(), a, Demand(30, 0, -20))
    assert single.point.sales == 50 and single.point.eps == Decimal("0.30")
    full, = endpoints(_change(), Demand(-50, 100, 20), Demand(-50, 100, 20))
    assert full.point.sales == 25 and full.point.eps == Decimal("0.30")


def test_saved_shocks_reveal_a_joint_shortfall_without_double_counting_or_changing_records(
        tmp_path, plans, monkeypatch):
    data, records, _ = _setup(tmp_path, plans, monkeypatch)
    profile = data["profile"]
    previous, _, version = journal.load_tests(tmp_path, profile, PEER_NOW)
    parent, = previous.values()
    monkeypatch.setattr(journal, "_now", lambda: PEER_NOW.replace(month=8) + timedelta(minutes=1))
    second = journal.save_plan(tmp_path, profile.revision, version, "Pricing pressure", "Do prices also fall?",
                               (parent.links[0], parent.links[2]), parent.review_by)
    original = journal.load_tests(tmp_path, profile, PEER_NOW)

    def save(plan, stamp):
        monkeypatch.setattr(history, "_now", lambda: stamp)
        app = _open(tmp_path, dict(data, now=stamp))
        _widget(app.selectbox, "Shared event to model").select(journal.reference(plan)).run()
        control = _widget(app.checkbox, "Save or replay a demand scenario")
        if not control.value:
            control.check().run()
        _widget(app.checkbox, "Model one demand change through exposed sales").check().run()
        _widget(app.number_input, "Demand change from plan (%)").set_value(-30.)
        for name in (["AAA", "BBB"] if plan == parent else ["AAA"]):
            _widget(app.number_input, name+" sales exposed (%)").set_value(50. if name == "AAA" else 0.)
            _widget(app.number_input, name+" earnings per changed sales dollar (cents)").set_value(30.)
        app.run()
        _widget(app.checkbox, "Can exit earnings and reinvestment both hold up?").check().run()
        _widget(app.number_input, "AAA operating cash margin (%)").set_value(20.)
        _widget(app.number_input, "AAA exit PP&E (USD millions)").set_value(14.5).run()
        _widget(app.checkbox, "I reviewed these inputs and missing companies").check().run()
        _widget(app.button, "Save demand scenario").click().run()
        assert not app.exception
        assert history.load(tmp_path, stamp)[0][-1].matches(plan)

    save(parent, PEER_NOW)
    now = PEER_NOW + timedelta(seconds=1)
    save(second, now)
    history_before = history.load(tmp_path, now)
    assert len(history_before[0]) == 2
    app = _open(tmp_path, dict(data, now=now))
    _widget(app.selectbox, "Replay an earlier demand change").select(0).run()
    _widget(app.checkbox, "What if two demand shocks overlap?").check().run()
    title = "Two events at the same close"
    assert not _table(app, title)
    _widget(app.checkbox, "Treat these as distinct events that can compound").check().run()
    aaa, bbb = _table(app, title)
    assert aaa[2:] == ["$1.35", "$1.35", "$0.90", "$1.04", "Some cases", "Some cases", "Some cases"]
    assert bbb[2:4] == ["—", "$0.50"] and bbb[-1] == "None"
    joint = _table(app, "Joint exposure across all stocks")
    assert joint[0][1:] == ["20.00%", "15.00%", "65.00%", "100.00%"]
    assert joint[-1][1:] == ["0.00%", "15.00%", "15.00%", "30.00%"]
    assert [r[-1] for r in _table(app, "Joint sales and earnings endpoints")] == ["−$0.50", "+$0.40"]
    records[0] = replace(records[0], margin_pct=21.)
    app.run()
    assert [r[0] for r in _table(app, title)] == ["BBB"]
    assert history.load(tmp_path, now) == history_before
    assert journal.load_tests(tmp_path, profile, PEER_NOW) == original
