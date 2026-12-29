"""An observed annual error applied to a different, subsequent model on the same sales basis."""
from copy import deepcopy
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest
from streamlit.testing.v1 import AppTest

from src.holdings_dcf_outcomes import review
from src.holdings_dcf_progress import verified_dcf
from src.holdings_profile import Position, PositionProfile
from src.holdings_remaining_sales import PartialYear
from src.holdings_repeat_scenario import replay, _interim
from src.online_company_prices import price_source_url
from test_holdings_annual_learning import _change
from test_holdings_business_review import _table, _widget
from test_holdings_dcf_outcomes import _case
from test_holdings_sales_progress import _capture_dcf, pair as pair, sales_pair as sales_pair


def _case_and_outcome(sales_pair):
    args = _case(sales_pair)
    issuer, saves, inv, check, status, now = args
    saves[0] = _capture_dcf(sales_pair[2], .2)
    key = issuer.ticker, issuer.sec_cik
    context = dict(issuers={key: issuer}, checks={key: check}, inventories={key: inv},
                   coverage={key: status}, now=now, incomplete=set())
    case, issue = verified_dcf(key, saves, context, {}, "test")
    assert case and not issue
    item, issue = review(*args)
    assert item and not issue
    return case, item, key, context, saves


def test_one_time_moves_only_first_flow_and_lasting_moves_terminal_by_the_same_factor(sales_pair):
    case, item, *_ = _case_and_outcome(sales_pair)
    result = replay(item, case)
    assert (result.error_pp, result.previous, result.target, result.revised) == tuple(
        map(Decimal, ("16.20", "130.56", "163.20", "187.50")))
    ratio = 187.50 / 163.20
    assert float(result.temporary) == pytest.approx(float(result.original) + (187.50 - 163.20)*.2/1.1)
    assert float(result.persistent) == pytest.approx(float(result.original)*ratio)
    equal = replay(replace(item, growth=(.25,)), case)
    assert equal.temporary == equal.persistent == equal.original


def test_nonpositive_sales_invalid_dates_unverified_quarters_and_different_bases_are_withheld(sales_pair):
    case, item, key, context, saves = _case_and_outcome(sales_pair)
    for changed in (replace(item, growth=(2.,)), replace(item, current=dict(item.current, accession="other")),
                    replace(item, progress=replace(item.progress, definition=("us-gaap", "Other")))):
        with pytest.raises(ValueError):
            replay(changed, case)
    year = PartialYear((), Decimal(158), date(2026, 12, 31))
    with pytest.raises(ValueError, match="already reported"):
        replay(replace(item, growth=(.288,)), case, year)
    with pytest.raises(ValueError, match="already reported"):
        replay(item, case, replace(year, filed=Decimal(164)))
    with pytest.raises(ValueError, match="year has ended"):
        _interim(case, key, saves, dict(context, now=context["now"].replace(year=2027)))
    gap = dict(case.inventory, metadata_gaps=[dict(period_end="2026-03-31")])
    with pytest.raises(ValueError, match="incomplete filing"):
        _interim(replace(case, inventory=gap), key, saves, context)


def _panel():
    import streamlit as st
    from src.holdings_dcf_outcomes import render

    issuers, history, profile, context = st.session_state.data
    render(st, issuers, history, revision=profile.revision, profile=profile, **context)


def test_replay_preserves_unmeasured_weights_and_stale_prices_only_remove_exposure(sales_pair):
    _, _, key, context, saves = _case_and_outcome(sales_pair)
    saves[1] = _change(sales_pair, .35)
    issuer = context.pop("issuers")[key]
    other = replace(issuer, ticker="MISSING", sec_cik="0000001011")
    second = other.ticker, other.sec_cik
    profile = PositionProfile((Position(*key, 3), Position(*second, 1)), "2026-10-29", True, (), "test")
    day = "2026-10-30"
    for identity in (key, second):
        check = context["checks"].setdefault(identity, {})
        check.update(price_status="checked", currency="USD", price_url=price_source_url(identity[0]),
                     closes=[(day, 100)], close_date=day, close=100, last_split=None)
    app = AppTest.from_function(_panel, default_timeout=12)
    data = (issuer, other), {key: saves}, profile, context
    original = deepcopy(data)
    app.session_state.data = data
    app.run()
    app.checkbox(key="hp-dcf-outcomes").check().run()
    app.checkbox(key="hp-dcf-repeat").check().run()
    title = "Repeat each holding’s last sales error"
    assert _table(app, title)[0][-5:] == ["−3.80 pp", "$163.20", "$157.50", "−0.22%", "−3.49%"]
    exposure = "Stock weights if prior sales errors repeat"
    assert _table(app, exposure)[-1][1:] == ["MISSING", "25.00%"]
    _widget(app.number_input, "Flag model EV declines of at least (%)").set_value(3.).run()
    assert _table(app, "Exposure if the miss lasts") == [
        ["One year only", "—", "0.00%", "25.00%"], ["Lasting", "FICT", "75.00%", "100.00%"]]
    assert app.session_state.data == original
    context["checks"][second]["price_status"] = "stale"
    app.run()
    assert _table(app, title) and not _table(app, exposure)
    context["incomplete"].add(key)
    app.run()
    assert not _table(app, title)
