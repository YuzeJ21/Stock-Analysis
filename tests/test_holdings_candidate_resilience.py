"""A candidate can help, hurt or have an ambiguous result even at a fixed hypothetical weight."""
from copy import deepcopy
from dataclasses import replace
from datetime import date
from decimal import Decimal
from types import SimpleNamespace as Data

import pytest
from streamlit.testing.v1 import AppTest

from src.holdings_candidate_resilience import exposure, requirements
from src.holdings_staggered_results import Band
from src.holdings_valuation_rule_gaps import Outcome
from src.holdings_watchlist_fit import WatchlistResearch
from test_holdings_business_review import _table, _widget
from test_holdings_portfolio_valuation import PEER_NOW, basket as basket


def test_exact_boundary_inclusion_can_change_the_weight_range():
    span = Band(Decimal(10), Decimal(20), True, False, "Alternative only")
    def run(piece, incumbent=False):
        return exposure(piece, Decimal(80), Decimal(100), incumbent, Decimal(2), Decimal(2),
                        Decimal(40), Decimal(25))
    result = run(span)
    assert result.fit == "None" and result.minimum == result.maximum == result.before == 40
    some = run(replace(span, right=True))
    assert some.fit == "Some" and (some.minimum, some.maximum) == (30, 40)
    risk = run(span, True)
    assert (risk.before, risk.minimum, risk.maximum) == (0, 10, 10)
    equal = run(replace(span, low=Decimal(20), right=True))
    assert equal.fit == "All" and equal.minimum == equal.maximum == 30


def _panel():
    import streamlit as st
    from src.holdings_candidate_resilience import render
    render(st, **st.session_state.data)


def test_only_selected_company_is_loaded_and_stale_or_different_dates_remove_the_comparison(tmp_path, basket):
    data = deepcopy(basket)
    positions = data["profile"].positions
    profile = replace(data["profile"], confirmed=True, positions=positions[:2])
    source, candidate = positions[0].identity, positions[2].identity
    def subject(key):
        return data["history"][key][0]["context"]["peer_read_through"]["subject"]
    plan = Data(rate=0., low=15., high=30., identity=source)
    change = Data(plan=plan, current=subject(source), remaining=1, end=date(2026, 12, 31))
    path = Data(change=change, first=Decimal(100), eps=Decimal(1), case=Data(year=Data(filed=Decimal(60))),
                hurdles=(Data(multiple=15), Data(multiple=30)))
    with pytest.raises(ValueError, match="dates"):
        requirements(path, dict(subject(candidate), price_date="2026-10-29"), 10., PEER_NOW.date())
    with pytest.raises(ValueError, match="above"):
        requirements(path, subject(candidate), -100., PEER_NOW.date())
    loads = []
    def read(k):
        loads.append(k)
        return WatchlistResearch(None, "", tuple(data["history"][k]), data["inventories"][k])
    watchlist = {k: (issuer, None, lambda key=k: read(key)) for k, issuer in
                 zip(data["history"], data["issuers"], strict=True)}
    span = Band(Decimal(10), Decimal(20), True, True, "Alternative only")
    row = Outcome(span, False, (False, False), True, Decimal(0))
    app = AppTest.from_function(_panel)
    app.session_state.data = dict(root=tmp_path, profile=profile, path=path, entry=None, token="test",
                                  values={source[0]: Decimal(40), positions[1].ticker: Decimal(60)},
                                  rows=[(Data(event="Synthetic."), None, row)],
                                  context=dict(checks=data["checks"], incomplete=set(), now=PEER_NOW),
                                  review_sources=lambda **kwargs: ({}, watchlist))
    app.run().checkbox[0].check().run()
    assert not app.exception and not loads
    app.selectbox[0].select(candidate[0]).run()
    assert not app.exception and loads == [candidate]
    _widget(app.number_input, "CCC annual EPS growth before the shock (%)").set_value(0.)
    _widget(app.number_input, "Portion of AAA to compare (%)").set_value(25.).run()
    title = "Earnings exposure under the same shock"
    assert [r[-3:] for r in _table(app, title)] == [["All", "40.00%", "30.00%"]] * 2
    _widget(app.number_input, "CCC annual EPS growth before the shock (%)").set_value(-10.).run()
    assert _table(app, title)[0][-3:] == ["Some", "40.00%", "30.00% to 40.00%"]
    data["checks"][candidate]["price_status"] = "stale"
    app.run()
    assert not _table(app, title) and not app.number_input
    assert set(loads) == {candidate}
