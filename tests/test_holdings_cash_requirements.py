"""No conversion assumption is inferred from reported PP&E or an unentered interest amount."""
from decimal import Decimal
from types import SimpleNamespace as Data

import pytest
from streamlit.testing.v1 import AppTest

from src.holdings_cash_requirements import matched_history, reference, required
from src.holdings_fundamentals import QuarterSources
from src.holdings_reinvestment import compare
from test_holdings_business_review import _table, _widget
from test_holdings_fundamentals import FICT, KEY, _context
from test_holdings_review_ui import _NOW
from test_holdings_watchlist_fit import _research


def _inputs():
    saved, inventory = _research(KEY, _context(), _NOW.isoformat())
    check = dict(filing_success_at=_NOW.isoformat(), filing_status="checked")
    case, _ = compare({}, FICT, saved, inventory, check, "Checked", "r", _NOW)
    period = case.current.period
    anchor = inventory["latest"]["annual"]
    context = dict(issuers={KEY: FICT}, snapshots={KEY: saved}, inventories={KEY: inventory}, checks={KEY: check},
                   coverage={KEY: "Checked"}, now=_NOW, incomplete=set())
    case = Data(margin=.15, base=Decimal(str(period.facts["revenue"].value)), filing=anchor,
                year=Data(reports=(Data(period=period),)))
    subject = dict(anchor, ticker=KEY[0], sec_cik=KEY[1], filing_ref=anchor["source_url"])
    change = Data(plan=Data(identity=KEY, operating=(1., 20., 1.)), end="2028-12-31", current=subject)
    return Data(case=case, change=change), context


def test_cash_bridge_separates_interest_and_investment_and_keeps_exact_ties():
    item = required(*map(Decimal, ("120", "20", "15", "25", "3")))
    assert (item.earnings, item.fcff, item.operations, item.conversion) == (24, 18, 40, 16)
    path, context = _inputs()
    pair, issue = matched_history({}, path, context, "r")
    assert not issue
    year = pair.current
    year = Data(period=Data(facts={"revenue": Data(value=3)}), operations=Decimal(1), spending=year.spending)
    assert reference(year, item)[2:] == (40, 0, "Equal")
    assert reference(year, required(*map(Decimal, ("120", "20", "15", "25", "0"))))[3:] == (3, "Higher")
    with pytest.raises(ValueError):
        required(*map(Decimal, ("120", "20", "15", "-1", "3")))
    path.case.base += 1
    assert matched_history({}, path, context, "r")[0] is None


def _panel():
    import streamlit as st
    from src.holdings_cash_requirements import render_bridge
    render_bridge(st, *st.session_state.inputs, "r", "trial", st.session_state.sales)


def test_owner_must_enter_both_inputs_and_disputed_history_cannot_anchor_the_comparison():
    app = AppTest.from_function(_panel)
    path, context = _inputs()
    app.session_state.inputs = path, context
    app.session_state.sales = Decimal(120)
    app.run().checkbox[0].check().run()
    _widget(app.number_input, "Net investment in fixed capital (USD)").set_value(25.).run()
    assert not _table(app, "Exit cash requirements")
    _widget(app.number_input, "After-tax interest included in operating cash (USD)").set_value(0.).run()
    assert _table(app, "Exit cash requirements")[-2] == ["Operating cash required", "$43.00"]
    history = "Exit cash versus reported margins"
    assert [r[0] for r in _table(app, history)] == ["2024-12-31", "2025-12-31"]
    assert len(app.get("link_button")) == 2
    app.session_state.sales = Decimal(130)
    app.run()
    assert not _table(app, history) and all(w.value is None for w in app.number_input)

    def disagree(facts, filings):
        facts["PaymentsToAcquirePropertyPlantAndEquipment"]["units"]["USD"][-2]["val"] = 9

    disputed = _research(KEY, _context(disagree), _NOW.isoformat())[0]
    context["snapshots"][KEY] = QuarterSources(context["snapshots"][KEY], (disputed,))
    app.run()
    assert not app.get("link_button") and any("disagree" in c.value for c in app.caption)
    app.number_input[0].set_value(0.)
    app.number_input[1].set_value(0.).run()
    assert _table(app, "Exit cash requirements") and not _table(app, history)
