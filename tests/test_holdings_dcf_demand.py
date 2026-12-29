"""Reverse demand stress on synthetic overlapping links and checked rates."""
from decimal import Decimal

from src.holdings_dcf_demand import Crossing, crossing, intervals
from test_holdings_business_review import _table, _widget
from test_holdings_drivers import _summary
from test_holdings_portfolio_valuation import basket as basket
from test_holdings_rate_overlap import _prepare


def test_demand_scales_only_the_value_remaining_after_rate_pressure_and_keeps_ties_exact():
    assert crossing(10, 19, 50) == Crossing(2000, 2000)
    assert crossing(10, 19.00001, 50) == Crossing(2001, 2001)
    assert crossing(10, 19, None) == Crossing(1000, 10000)
    assert crossing(10, 19, 0) == Crossing(10000, 10000)
    assert crossing(10, 10, None) == Crossing(0, 0)
    assert crossing(0, 99.99, 100) == Crossing(9999, 9999)
    values = dict.fromkeys("ABCD", Decimal(1))
    targets = {"A": crossing(10, 19, 50), "B": crossing(0, 19, 95),
               "C": crossing(None, 19, 0), "D": crossing(10, 19, None)}
    rows = list(intervals(values, targets, 25))
    assert [(r.first, r.last, r.lower, r.upper, r.status) for r in rows] == [
        (0, 999, 0, 25, "Within limit"), (1000, 1999, 0, 50, "Uncertain"),
        (2000, 9999, 50, 100, "Over limit")]
    assert rows[-1].flagged == {"A", "B"} and rows[-1].uncertain == {"C", "D"}


def test_profiles_with_overlapping_links_bound_the_crossing_until_a_share_is_entered(
        tmp_path, basket, monkeypatch):
    app, data, _ = _prepare(basket, tmp_path, monkeypatch)
    _widget(app.number_input, "Increase in WACC (bp)").set_value(0)
    _widget(app.number_input, "Cut to terminal growth (bp)").set_value(0).run()
    _widget(app.checkbox, "I reviewed the business links and current disclosures").check().run()
    _widget(app.checkbox, "How much weaker demand would put my portfolio over a limit?").check().run()
    _widget(app.number_input, "Maximum stock weight flagged (%)").set_value(15.)
    _widget(app.number_input, "AAA · Combined share of sales exposed (%)").set_value(50.).run()
    title = "Portfolio exposure as linked demand falls"
    assert [r[-2:] for r in _table(app, title)] == [
        ["65.00%", "Uncertain"], ["85.00%", "Uncertain"], ["100.00%", "Uncertain"]]
    assert _table(app, title)[-1][2] == "BBB, CCC, DDD"
    _widget(app.number_input, "BBB · Combined share of sales exposed (%)").set_value(50.).run()
    assert _table(app, title)[-1] == [
        "20.00% to 99.99%", "AAA, BBB", "CCC, DDD", "35.00%", "100.00%", "Over limit"]
    _widget(app.number_input, "BBB · Combined share of sales exposed (%)").set_value(0.).run()
    assert _table(app, title)[-1][1:] == ["AAA", "CCC, DDD", "15.00%", "80.00%", "Uncertain"]
    data["summaries"][data["profile"].positions[1].identity] = _summary("Capital spending declined.")
    app.run()
    assert not _table(app, title)
