"""Avoid assuming that a common portfolio sales gap has to land in a particular quarter."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

from streamlit.testing.v1 import AppTest

from src import holdings_expectations as forecasts, holdings_hypothesis_store as store
from src.holdings_dcf_progress import progress
from src.holdings_drivers import _displayed_evidence
from src.holdings_sales_coverage import Coverage
from src.holdings_sales_overlap import options, simultaneous
from test_holdings_business_review import _widget, _table
from test_holdings_dcf_progress import _sample
from test_holdings_dcf_rates import _data
from test_holdings_drivers import _summary
from test_holdings_linked_shortfalls import _idea
from test_holdings_portfolio_valuation import basket as basket
from test_holdings_sales_coverage import _drafts
from test_holdings_sales_progress import pair as pair, sales_pair as sales_pair


def test_peak_solver_keeps_alternatives_with_more_beats_that_can_reduce_overlap(sales_pair):
    a, b = _drafts(_sample(sales_pair))
    c = replace(b, high_usd="41")
    case = Coverage((a, b, c), Decimal(109), Decimal(103), Decimal(92), Decimal(115), None)
    choices = options(case)
    assert choices == ((2,), (0, 1))
    assert options(replace(case, required=Decimal(116))) == ()
    assert options(replace(case, highs=None)) is None
    dates = simultaneous({"A": choices, "B": ((2,),)}, 3, {"A": Decimal(40), "B": Decimal(35)})
    assert dates == (((), ("A",)), ((), ("A",)), (("B",), ("B",)))
    # A beat by two of three companies is unavoidable somewhere but no particular date is forced.
    names = {"A": ((0,), (1,)), "B": ((0,), (1,)), "C": ((0,), (1,))}
    days = simultaneous(names, 2, {"A": Decimal(40), "B": Decimal(18), "C": Decimal(22)})
    assert all(not forced for forced, _ in days) and ("B", "C") in [example for _, example in days]
    assert max(len(example) for _, example in simultaneous(names, 2, {})) == 2


def _panel():
    import streamlit as st
    from src.holdings_sales_overlap import render_overlap
    s = st.session_state
    render_overlap(st, s.models, s.data["profile"], s.root, s.data, lambda: (s.notes, {}))


def test_linked_calendar_checks_revoke_on_revision_and_keep_the_full_stock_denominator(
        basket, sales_pair, tmp_path, monkeypatch):
    data = _data(basket)
    stocks = data["profile"].positions
    notes = {p.identity: _summary("Capital spending increased.") for p in stocks}
    evidence = _displayed_evidence("Infrastructure spending across holdings", notes.keys(), notes)
    groups = tuple(_idea(stocks[i:i+2], data["now"]-timedelta(days=2-i), evidence) for i in range(2))
    monkeypatch.setattr(store, "load_hypotheses", lambda root: (groups, (1,)))
    sample = _sample(sales_pair, count=2)
    prototype, _ = progress(*sample, {}, "v1")
    models, entries = {}, []
    for p in stocks[:2]:
        reports = tuple(replace(r, identity=p.identity) for r in prototype.year.reports)
        models[p.identity] = replace(prototype, year=replace(prototype.year, reports=reports))
        entries.extend(replace(row, ticker=p.ticker, sec_cik=p.sec_cik) for row in _drafts(sample))
    monkeypatch.setattr(forecasts, "expectations", lambda root: (tuple(entries), None))
    app = AppTest.from_function(_panel, default_timeout=15)
    for key, value in dict(root=tmp_path, notes=notes, data=data, models=models).items():
        app.session_state[key] = value
    app.run()
    table = "Annual targets by business dependency"
    detail = "Overlap through 2026-12-31 from 2026-07-01"
    assert _table(app, table)[0][2:] == ["35.00%", "0.00%", "0.00%", "65.00%"]
    _widget(app.checkbox, "Check the overlap within shared business assumptions").check().run()
    _widget(app.multiselect, "Focus on a shared business assumption").set_value([g.saved_at for g in groups]).run()
    assert not _table(app, table)
    review = "I reviewed the business links and current disclosures"
    _widget(app.checkbox, review).check().run()
    assert _table(app, table)[-1] == ["Selected links counted once", "0.00%", "35.00%", "0.00%", "0.00%", "15.00%"]
    assert [row[2:] for row in _table(app, detail)] == [["AAA, BBB", "AAA, BBB", "2", "35.00%"]] * 2
    _widget(app.selectbox, "Trace the estimates and filing dates").select("BBB").run()
    assert _table(app, "DCF using all remaining estimates") and len(app.get("link_button")) == 3
    entries[-1] = replace(entries[-1], high_usd="36")
    app.run()
    assert not _table(app, detail) and not _table(app, table)
    _widget(app.checkbox, review).check().run()
    assert _table(app, table)[-1][2:4] == ["15.00%", "20.00%"] and not _table(app, detail)
    data["checks"][stocks[-1].identity]["price_status"] = "stale"
    app.run()
    assert not _table(app, table)
    _widget(app.checkbox, review).check().run()
    assert _table(app, table)[-1][1:] == ["0", "1", "1", "0", "1"]
