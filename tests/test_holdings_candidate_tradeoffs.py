"""The same portion must fit every individual exposure cap under a common EPS change."""
from dataclasses import replace
from decimal import Decimal

from streamlit.testing.v1 import AppTest

from src import holdings_hypothesis_store as store
from src.holdings_candidate_tradeoffs import earnings_limits, _status
from src.holdings_drivers import _displayed_evidence
from test_holdings_business_review import _table, _widget
from test_holdings_drivers import _summary
from test_holdings_linked_shortfalls import _idea
from test_holdings_portfolio_valuation import PEER_NOW, basket as basket


def test_a_single_portion_can_be_forced_or_disappear_at_a_partial_fit():
    amounts = dict(AAA=40, BBB=60)
    opposite = [(15, False, "All"), (30, True, "Some")]
    common, details = earnings_limits(amounts, "AAA", opposite, 20)
    assert common.label == "50.00%"
    assert details[15].label == "50.00% to 100.00%" and details[30].label == "0.01% to 50.00%"
    assert _status(common, Decimal("50")) == "Within" and _status(common, Decimal("50.01")) == "Outside"
    assert not earnings_limits(amounts, "AAA", opposite, Decimal("19.999999"))[0].possible
    assert not earnings_limits(amounts, "AAA", [*opposite, (15, False, "Some")], 20)[0].possible
    assert earnings_limits(amounts, "AAA", [(15, False, "All")], 0)[0].label == "100.00%"


def _panel():
    import streamlit as st
    from src.holdings_candidate_tradeoffs import render_limits
    render_limits(st, **st.session_state.data)


def test_common_range_requires_current_owner_review_and_changes_with_candidate_link(tmp_path, basket, monkeypatch):
    profile = replace(basket["profile"], positions=basket["profile"].positions[:2], confirmed=True)
    notes = {p.identity: _summary("Capital spending grew.") for p in profile.positions}
    digests = _displayed_evidence("Infrastructure spending across holdings", tuple(notes), notes)
    idea = _idea(profile.positions, PEER_NOW, digests)
    monkeypatch.setattr(store, "load_hypotheses", lambda root: ((idea,), (1,)))
    app = AppTest.from_function(_panel)
    app.session_state.data = dict(profile=profile, root=tmp_path, now=PEER_NOW,
                                  values={"AAA": Decimal(40), "BBB": Decimal(60)}, holding="AAA", candidate="CCC",
                                  share=Decimal(25), checks=[(15, False, "All"), (30, True, "Some")],
                                  criteria=None, review_sources=lambda: (notes, {}), token="verified")
    app.run().checkbox[0].check().run()
    app.number_input[0].set_value(30.)
    app.number_input[1].set_value(85.).run()
    _widget(app.multiselect, "Focus on a shared business assumption").set_value([idea.saved_at]).run()
    title = "One portion across both limits"
    assert not _table(app, title)
    _widget(app.checkbox, "I reviewed the business links and current disclosures").check().run()
    rows = _table(app, title)
    assert rows[2][1:] == ["25.00% to 75.00%", "Within"]
    assert rows[-2][1:] == ["37.50% to 75.00%", "Outside"]
    assert rows[-1][1:] == ["None", "Outside"]
    _widget(app.selectbox, "CCC under 1. Demand falls.").select("Assume unlinked").run()
    assert _table(app, title)[-1][1:] == ["37.50% to 75.00%", "Outside"]
    notes[profile.positions[0].identity] = _summary("Capital spending fell.")
    app.run()
    assert not _table(app, title)
