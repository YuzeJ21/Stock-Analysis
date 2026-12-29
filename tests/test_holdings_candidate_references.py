"""A single synthetic research alternative compared with a changing stock portfolio."""
from decimal import Decimal

from streamlit.testing.v1 import AppTest

from src import holdings_candidate_criteria as store
from src.holdings_candidate_references import exposure
from src.holdings_profile import load_position_profile, save_positions
from test_holdings_business_review import _table, _widget
from test_holdings_fundamentals import _context
from test_holdings_portfolio_valuation import basket as basket
from test_holdings_review_ui import _DAYS, _open, _section, portfolio as portfolio
from test_holdings_valuation import PEER_NOW
from test_holdings_watchlist_fit import _linked_quarters, _open_shortlist, _research, _shared_filing_setup


def test_fixed_portfolio_weight_checks_each_overlapping_group_and_never_borrows_a_shortfall():
    values = {"A": Decimal(50), "B": Decimal(20), "C": Decimal(30)}
    groups = ({"A", "B"}, {"B", "C"})
    assert exposure(values, "B", Decimal("20.01"), groups, (False, True), 60) == ("Insufficient weight", ())
    assert exposure(values, "B", 20, groups, (False, True), 50)[0] == "Within limit"
    assert exposure(values, "A", 20, groups, (False, True), 60)[0] == "Over limit"
    status, rows = exposure(values, "B", 20, groups, (None, None), 60)
    assert status == "Depends on link" and rows == [(70, 50, 70, "Depends on link"), (50, 30, 50, "Within limit")]


def _growth_panel():
    import streamlit as st
    from src.holdings_candidate_references import _growth
    from src.holdings_watchlist_fit import WatchlistResearch
    data = st.session_state.data
    records = {k: WatchlistResearch(None, "", tuple(v), data["inventories"][k]) for k, v in data["history"].items()}
    watchlist = {k: (company,) for k, company in zip(records, data["issuers"], strict=True)}
    _growth(st, next(iter(records)), records, watchlist, data["checks"], data["profile"], st.session_state.now, "many")


def test_common_earnings_hurdles_isolate_an_unverified_reference(basket):
    from copy import deepcopy
    data = deepcopy(basket)
    data["checks"][list(data["checks"])[-1]]["price_status"] = "stale"
    app = AppTest.from_function(_growth_panel)
    app.session_state.data = data
    app.session_state.now = PEER_NOW
    app.run().checkbox[0].check().run()
    for field, amount in (("years", 3), ("rate", 0.), ("low", 15.), ("high", 30.)):
        next(w for w in app.number_input if w.key.endswith("-"+field)).set_value(amount)
    app.run()
    rows = _table(app, "Earnings needed under common exit assumptions")
    assert [r[0] for r in rows] == ["BBB", "BBB", "CCC", "CCC"]
    assert [r[-1] for r in rows] == ["45.00×", "90.00×"] * 2
    assert any("DDD · Growth unknown" in c.value for c in app.caption)


def test_changing_reference_exposes_a_reversal_and_retains_filings_when_weights_disappear(
        tmp_path, portfolio, monkeypatch):
    all_names, original, first, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="checked")
    tracked, checks = portfolio
    sheet = save_positions("local", tracked, all_names.positions[:3], project_root=tmp_path, as_of=_DAYS[0])
    _, second, third, candidate = (p.identity for p in all_names.positions)

    def improved(facts, filings):
        _linked_quarters(facts, filings)
        facts["Revenues"]["units"]["USD"][2]["val"] = 170

    records[second] = _research(second, _context(improved), stamp)
    records[candidate] = _research(candidate, _context(_linked_quarters), stamp)
    for key in (candidate, third):
        checks[key].update(last_split=None, filing_success_at=stamp)
    app = _open(tmp_path)
    _section(app, "Financials")
    _open_shortlist(app)
    _widget(app.selectbox, "Unheld company to compare").select(candidate)
    _open_shortlist(app)
    for label in ("Check my research criteria against a holding", "Compare one candidate with every holding"):
        _widget(app.checkbox, label).check()
        _open_shortlist(app)
    _widget(app.text_input, "Minimum gap · Revenue growth").input("0")
    _widget(app.text_input, "Maximum shared exposure (% of stock value, optional)").input("45")
    _open_shortlist(app)
    title = "TEST against each holding"
    business = [r[1] for r in _table(app, title)]
    assert business == ["Meets criteria", "Below minimum", "Unknown"]
    assert any("conclusion changes" in c.value for c in app.caption)
    _widget(app.checkbox, "Test the same portfolio weight against shared dependencies").check()
    _open_shortlist(app)
    _widget(app.multiselect, "Focus on a shared business assumption").set_value([original[0][0].saved_at])
    _open_shortlist(app)
    _widget(app.checkbox, "I reviewed the business links and current disclosures").check()
    _open_shortlist(app)
    _widget(app.number_input, "Hypothetical TEST weight (% of all stock value)").set_value(10.)
    _open_shortlist(app)
    assert [r[-2] for r in _table(app, title)] == ["Depends on link", "Depends on link", "Over limit"]
    _widget(app.checkbox, "Could two holdings together meet the same limits?").check()
    _open_shortlist(app)
    split_table = "Two holdings for TEST at 10%"
    pairs = _table(app, split_table)
    assert len(pairs) == 3 and pairs[0] == ["FICT + MOCK", "Meets criteria", "Below minimum",
                                           "Both possible", "None", "Depends on links"]
    _widget(app.selectbox, "Inspect a pair against all limits").select("FICT + MOCK")
    _open_shortlist(app)
    bounds = "Common ranges across dependencies"
    assert _table(app, bounds)[1][1:3] == ["None", "None"]
    _widget(app.number_input, "From FICT (% of all stock value)").set_value(4.)
    _open_shortlist(app)
    details = "My split against each limit"
    assert _table(app, details)[0][-1] == "Depends on link"
    checks[candidate]["closes"][8] = (_DAYS[8], 600)
    _widget(app.checkbox, "Would the same split meet the limits across 22 closes?").check()
    _open_shortlist(app)
    history, review = "Common split across 22 closes", "My split across 22 closes"
    assert _table(app, history)[1][1:4] == ["None", "None", "None"]
    unlinked, linked = _table(app, review)
    assert linked[4] == _DAYS[8] and linked[1] == "Linked" and unlinked[1] == "Unlinked"
    assert int(unlinked[-1]) > 0 and linked[-1] == "0"
    checks[candidate]["closes"].pop(8)
    _open_shortlist(app)
    assert not _table(app, history) and not _table(app, review) and _table(app, details)
    assert any("22 matching closes" in c.value for c in app.caption)
    _widget(app.selectbox, "TEST · 1. Check equipment demand.").select("Assume unlinked")
    _open_shortlist(app)
    assert [r[-2] for r in _table(app, title)] == ["Within limit", "Within limit", "Over limit"]
    assert _table(app, split_table)[0][-1] == "Within limit" and not _table(app, details)
    _widget(app.selectbox, "Inspect a pair against all limits").select("FICT + SAMP")
    _open_shortlist(app)
    _widget(app.number_input, "From FICT (% of all stock value)").set_value(0.)
    _open_shortlist(app)
    assert _table(app, details)[0][-1] == "Over limit"
    checks[first]["price_status"] = "stale"
    _open_shortlist(app)
    assert not any(_table(app, name) for name in (bounds, split_table, details))
    assert [r[1] for r in _table(app, title)] == business and all(r[-2] == "—" for r in _table(app, title))
    _widget(app.selectbox, "Investigate this comparison").select(second)
    _open_shortlist(app)
    _widget(app.button, "Investigate TEST vs MOCK").click()
    _open_shortlist(app)
    assert _widget(app.selectbox, "Compare research priority against a holding").value == second
    assert store.latest(tmp_path) == (None, None) and load_position_profile("local", tracked, project_root=tmp_path) == sheet
