"""Reconcile separate original statements to a saved fictional DCF under explicit owner assumptions."""
from dataclasses import replace
from decimal import Decimal

import pytest
from src.holdings_business_review import _company
from src.holdings_dcf_progress import progress
from src.holdings_interim_cash import review
from test_holdings_dcf_progress import _sample, _open, pair as pair, sales_pair as sales_pair
from test_holdings_fundamentals import _context
from test_holdings_watchlist_fit import _research
from test_online_filing_context import _filing
from src.holdings_dcf_cash import aligned, reconcile, scenario
from test_holdings_business_review import _table, _widget
from test_holdings_portfolio_valuation import basket as basket, PEER_NOW


def _current_year(facts, filings):
    shifts = {}
    for i, (start, end, day) in enumerate((("01-01", "03-31", "04-30"), ("04-01", "06-30", "07-30"),
                                            ("07-01", "09-30", "10-30")), 2):
        old = f"0000001234-25-{i-1:06d}"
        new = f"0000001234-26-{i:06d}"
        shifts[old] = "2026-"+end, "2026-"+day, new
    filings[:] = [_filing(*row, "10-Q") for row in shifts.values()]
    for concept, field in facts.items():
        for rows in field["units"].values():
            rows[:] = [r for r in rows if r["accn"] in shifts]
            for r in rows:
                r["end"], r["filed"], r["accn"] = shifts[r["accn"]]
                r.update(start="2026-"+r["start"][5:], fy=2026)
                if concept == "Revenues":
                    r["val"] = 45 * (int(r["end"][5:7])//3 if r["start"] == "2026-01-01" else 1)
                if concept == "NetCashProvidedByUsedInOperatingActivities":
                    r.update(val=40)


def _data(sales_pair):
    company, saves, context = _sample(sales_pair)
    key = company.key
    snap, _ = _research(key, _context(_current_year), context["now"].isoformat())
    context["snapshots"] = {key: snap}
    company = _company(context["issuers"][key], snap, context["inventories"][key],
                       context["checks"][key], "Checked", (), (), context["now"])
    return company, saves, context

def test_adjustment_is_explicit_and_annual_and_terminal_changes_are_separate(sales_pair):
    company, history, context = _data(sales_pair)
    case, issue = progress(company, history, context, {}, "version")
    assert not issue
    key = company.key
    cash = review(company, context["snapshots"][key], context["inventories"][key], context["now"])[0]
    assert aligned(case, cash)
    for damage in ({"start": "2026-01-02"}, {"end": "2026-06-30"}, {"accession": "other"}, {"kind": "quarterly"}):
        assert not aligned(case, replace(cash, period=replace(cash.period, **damage)))
    bridge = reconcile(case, cash, Decimal(7))
    assert (bridge.adjusted, bridge.annual, bridge.margin) == (27, Decimal("32.64"), 20)
    neutral = scenario(case, bridge, Decimal(20))
    assert neutral.difference == 0 and neutral.temporary == neutral.sustained == pytest.approx(case.value)
    lowered = scenario(case, bridge, Decimal(0))
    assert lowered.temporary == pytest.approx(case.value-5.64/1.1)
    assert lowered.sustained == pytest.approx(case.value * 27 / 32.64)
    assert lowered.sustained < lowered.temporary < case.value
    outside = scenario(case, reconcile(case, cash, Decimal(100)), Decimal(20))
    assert outside.temporary is None and outside.sustained is None
    exceeded = reconcile(replace(case, target=case.year.filed), cash, Decimal(-10))
    assert exceeded.margin is None
    with pytest.raises(ValueError):
        scenario(case, exceeded, Decimal(10))
    with pytest.raises(ValueError):
        scenario(replace(case, value=case.value+1), bridge, Decimal(0))


def test_dcf_cash_workflow_requires_assumptions_and_invalidates_changed_evidence(tmp_path, sales_pair):
    data = _data(sales_pair)
    app = _open(data, tmp_path)
    _widget(app.checkbox, "Can cash generation still support my saved DCF?").check().run()
    needs = "Cash required to meet saved FCFF"
    prices = "Enterprise value under alternative cash margins"
    assert not _table(app, needs) and not _table(app, prices)
    adjustment = "FICT · Add to cash after PP&E for assumed FCFF (USD)"
    _widget(app.number_input, adjustment).set_value(7.).run()
    assert _table(app, needs) == [["FICT", "$32.64", "$27.00", "$5.64", "$28.20", "20.00%"]]
    assert not _table(app, prices)
    _widget(app.number_input, "FICT · My FCFF margin on remaining sales (%)").set_value(0.).run()
    assert _table(app, prices)[0][1:5] == ["−$5.64", "16.54%", "$462.68", "$457.55"]
    assert len([b for b in app.get("link_button") if "Filed quarter" in b.proto.label]) == 3
    _widget(app.number_input, adjustment).set_value(0.).run()
    assert not _table(app, prices) and _table(app, needs)[0][2] == "$20.00"
    data[2]["snapshots"].clear()
    app.run()
    assert not _table(app, needs)
    assert _table(app, "Sales progress against saved DCF")


def _exposure_panel():
    import streamlit as st
    from src.holdings_dcf_cash import _exposure
    _exposure(st, *st.session_state.test_inputs)


def test_modeled_cash_shortfall_uses_all_checked_stocks_and_never_counts_unknown_as_a_pass(basket):
    from copy import deepcopy
    from types import SimpleNamespace
    from streamlit.testing.v1 import AppTest
    profile = replace(basket["profile"], confirmed=True)
    context = {"checks": deepcopy(basket["checks"]), "now": PEER_NOW}
    scenarios = {"AAA": SimpleNamespace(difference=Decimal("-0.001")), "BBB": SimpleNamespace(difference=0)}
    app = AppTest.from_function(_exposure_panel)
    app.session_state.test_inputs = profile, context, scenarios
    title = "Stock weights by modeled cash shortfall"
    assert _table(app.run(), title) == [["Below saved FCFF", "AAA", "15.00%"],
                                       ["Meets or exceeds", "BBB", "20.00%"],
                                       ["Untested", "CCC, DDD", "65.00%"]]
    context["checks"][profile.positions[-1].identity]["price_status"] = "stale"
    assert not _table(app.run(), title)
