"""A private, reusable business comparison on synthetic issuers and hypothetical shared exposure."""
from decimal import Decimal

import pytest

from src import holdings_candidate_criteria as store
from src.holdings_profile import load_position_profile, save_positions
from test_holdings_business_review import _table, _widget
from test_holdings_fundamentals import _context
from test_holdings_portfolio_valuation import basket as basket
from test_holdings_review_ui import _DAYS, _NOW, _open, _section, portfolio as portfolio
from test_holdings_watchlist_fit import _linked_quarters, _open_shortlist, _research, _shared_filing_setup


def test_reuse_criteria_check_hypothetical_risk_and_open_pair_without_changing_positions(tmp_path, portfolio, monkeypatch):
    all_names, _, _, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="checked")
    tracked, checks = portfolio
    sheet = save_positions("local", tracked, all_names.positions[:2], project_root=tmp_path, as_of=_DAYS[0])
    _, holding, candidate, other = (p.identity for p in all_names.positions)
    records[candidate] = _research(candidate, _context(_linked_quarters), stamp)
    records[other] = _research(other, _context(), stamp)
    for check in checks.values():
        check.update(last_split=None, filing_success_at=stamp)
    monkeypatch.setattr(store, "_now", lambda: _NOW)

    def open_screen():
        app = _open(tmp_path)
        _section(app, "Financials")
        _open_shortlist(app)
        _widget(app.multiselect, "Unheld companies to review together").set_value([candidate, other])
        _open_shortlist(app)
        _widget(app.checkbox, "Check my research criteria against a holding").check()
        _open_shortlist(app)
        _widget(app.selectbox, "Holding to use as the reference").select(holding)
        _open_shortlist(app)
        return app

    app = open_screen()
    metric = "Minimum gap · Revenue growth"
    _widget(app.text_input, metric).input("0")
    _widget(app.text_input, "Maximum shared exposure (% of stock value, optional)").input("90")
    _open_shortlist(app)
    title = "Research criteria relative to MOCK"
    assert [r[1] for r in _table(app, title)] == ["Meets criteria", "Unknown"]
    assert store.latest(tmp_path) == (None, None)
    _widget(app.button, "Save these criteria privately").click()
    _open_shortlist(app)
    criteria, version = store.latest(tmp_path)
    assert criteria.minimums == ("0", "", "", "") and criteria.cap == "90"
    with pytest.raises(ValueError):
        store.save(tmp_path, sheet.revision, None, ("5", "", "", ""), "50")
    app = open_screen()
    assert _widget(app.text_input, metric).value == "0"
    _widget(app.selectbox, "Which dependency could change the comparison?").select_index(0)
    _open_shortlist(app)
    _widget(app.checkbox, "I reviewed the business links and current disclosures").check()
    _open_shortlist(app)
    _widget(app.number_input, "Model replacing this percentage of MOCK (%)").set_value(50.)
    _open_shortlist(app)
    tradeoffs = "Candidate research and dependency trade-offs"
    assert _table(app, tradeoffs)[0][-2:] == ["100.00%", "Depends on link"]
    _widget(app.selectbox, "Possible link for SAMP").select("Assume linked")
    _widget(app.selectbox, "Possible link for TEST").select("Assume unlinked")
    _open_shortlist(app)
    assert [r[-1] for r in _table(app, tradeoffs)] == ["Over limit", "Within limit"]
    _widget(app.button, "Investigate SAMP vs MOCK").click()
    _open_shortlist(app)
    assert _widget(app.selectbox, "Unheld company to compare").value == candidate
    assert _widget(app.selectbox, "Compare research priority against a holding").value == holding
    assert _table(app, "Research priority comparison")
    checks[holding]["price_status"] = "stale"
    _open_shortlist(app)
    assert not _table(app, tradeoffs) and _table(app, title)[0][1] == "Meets criteria"
    _widget(app.text_input, metric).input("1")
    _open_shortlist(app)
    assert _table(app, title)[0][1] == "Below minimum"
    assert store.latest(tmp_path) == (criteria, version)
    assert load_position_profile("local", tracked, project_root=tmp_path) == sheet


def test_only_one_holding_funds_the_scenario_and_equality_is_within_limit():
    values = {"ONE": Decimal(200), "TWO": Decimal(300), "THREE": Decimal(500)}
    weights, verdict = store.dependency(values, ["ONE", "TWO", "TWO"], "THREE", Decimal(50), Decimal(75))
    assert weights == (25, 50, 50, 75) and verdict == "Within either way"
    assert store.dependency(values, {"ONE", "TWO"}, "TWO", Decimal(50), Decimal(34))[1] == "Over either way"
    with pytest.raises(ValueError):
        store.dependency(values, {"ONE"}, "TWO", Decimal(101), Decimal(75))


def _growth():
    from dataclasses import replace
    import streamlit as st
    from src.holdings_candidate_growth import compare
    from src.holdings_watchlist_fit import WatchlistResearch

    data = st.session_state.data
    keys = list(data["history"])
    watchlist = {key: (company,) for key, company in zip(keys, data["issuers"], strict=True)}
    portfolio = replace(data["profile"], confirmed=True, positions=(data["profile"].positions[1],))
    records = {k: WatchlistResearch(None, "", tuple(data["history"][k]), data["inventories"][k]) for k in keys}
    incumbent = records.pop(keys[1])
    outcomes = {keys[0]: "Meets criteria", keys[2]: "Unknown", keys[3]: "Below minimum"}
    compare(st, watchlist, keys[1], incumbent, records, outcomes, portfolio, data["checks"], st.session_state.now,
            "common-exit")


def test_compare_growth_requirements_isolates_missing_candidates_and_solves_equal_growth(basket):
    from streamlit.testing.v1 import AppTest
    from test_holdings_valuation import PEER_NOW

    app = AppTest.from_function(_growth)
    app.session_state.data = basket
    app.session_state.now = PEER_NOW
    _, holding, _, stale = basket["checks"].values()
    stale["price_status"] = "stale"
    app.run()
    for field, value in (("years", 3), ("rate", 0.), ("low", 15.), ("high", 30.), ("cap", 0.)):
        next(w for w in app.number_input if w.key.endswith("-"+field)).set_value(value)
    app.run()
    summary = "Business results and required annual EPS growth"
    title = "What the valuation difference requires"
    reference, expensive, same = _table(app, summary)
    assert reference[0] == "BBB" and reference[-1] == "2 of 2 · 10.00× needed"
    assert expensive[:2] == ["AAA", "Meets criteria"] and expensive[-1] == "1 of 2 · 30.00× needed"
    assert same[:2] == ["CCC", "Unknown"] and same[4:] == reference[4:]
    assert any("DDD · Growth requirement unknown" in c.value for c in app.caption)
    rows = _table(app, title)
    assert [r[-1] for r in rows] == ["45.00×", "90.00×", "15.00×", "30.00×"]
    assert rows[0][-2].startswith("+") and rows[-1][-2] == "0.00 pp"
    _widget(app.number_input, "Highest annual EPS growth I want to assume (%, optional)").set_value(-100.).run()
    assert not _table(app, summary) and any("above −100%" in c.value for c in app.caption)
    holding["last_split"] = "2026-10-29"
    app.run()
    assert not _table(app, title) and not app.number_input
