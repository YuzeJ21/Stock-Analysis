"""Owner research choices never alter holdings. All issuers and evidence here are fictional."""
from dataclasses import replace

from streamlit.testing.v1 import AppTest

from src import holdings_research_priority as memory, holdings_review_ui
from src.holdings_profile import load_position_profile, save_positions
from test_holdings_business_review import _table, _widget
from test_holdings_fundamentals import _context
from test_holdings_portfolio_valuation import basket as basket
from test_holdings_review_ui import _DAYS, _NOW, _open, _section, portfolio as portfolio
from test_holdings_watchlist_fit import _open_shortlist, _research


def test_record_and_reopen_a_watchlist_priority_without_prices_or_position_changes(tmp_path, portfolio, monkeypatch):
    tracked, checks = portfolio
    start = load_position_profile("local", tracked, project_root=tmp_path)
    profile = save_positions("local", tracked, start.positions[:2], project_root=tmp_path, as_of=_DAYS[0])
    holding, _, candidate, other = (p.identity for p in start.positions)
    data = {k: _research(k, _context(), _NOW.isoformat()) for k in (holding, candidate)}
    for check in checks.values():
        check.update(filing_success_at=_NOW.isoformat(), price_status="stale")

    def research(warn, issuers, scope, *, history=None):
        selected = {(i.ticker, i.sec_cik) for i in issuers} & data.keys()
        if history is not None:
            history.update({k: [data[k][0]] for k in selected})
        return {k: data[k][0] for k in selected}, {k: data[k][1] for k in selected}, set()

    monkeypatch.setattr(holdings_review_ui, "_saved_research", research)
    monkeypatch.setattr(holdings_review_ui, "load_disclosures", lambda *a, **kw: ({}, []))
    monkeypatch.setattr(memory, "_now", lambda: _NOW)
    monkeypatch.setattr(memory, "list_research_contexts", lambda ticker, sec_cik, **kw: [data[ticker, sec_cik][0]])
    app = _open(tmp_path)
    _section(app, "Financials")
    _open_shortlist(app)
    _widget(app.selectbox, "Unheld company to compare").select(candidate)
    _open_shortlist(app)
    label = "Compare research priority against a holding"
    _widget(app.selectbox, label).select(holding)
    _open_shortlist(app)
    assert len(_table(app, "Research priority comparison")) == 4, [c.value for c in app.caption][-12:]
    _widget(app.checkbox, "Record where to spend research time").check()
    _open_shortlist(app)
    note = "Understand the incumbent's contract mix before comparing reported sales."
    _widget(app.selectbox, "Research first").select(holding[0])
    _widget(app.text_input, "Why this priority?").input(note)
    _widget(app.selectbox, "Measure to revisit").select("Revenue growth")
    _widget(app.selectbox, f"Revisit if {candidate[0]} is").select("Above "+holding[0])
    _widget(app.date_input, "Revisit research priority on (ET)").set_value(_NOW.date())
    _open_shortlist(app)
    assert _widget(app.button, "Save research priority").disabled
    _widget(app.checkbox, "I checked the pair, evidence and revisit condition").check()
    _open_shortlist(app)
    _widget(app.button, "Save research priority").click()
    _open_shortlist(app)
    stored, = memory.load_priorities(tmp_path, _NOW)[0]
    assert stored.pair == (candidate, holding) and stored.why == note
    assert load_position_profile("local", tracked, project_root=tmp_path) == profile
    _section(app, "Overview")
    assert not any(note in x.proto.body for x in app.get("html"))
    checks[candidate]["filing_comparison_incomplete"] = True
    next(b for b in app.button if b.label.startswith("Revisit SAMP vs FICT")).click().run()
    assert not app.exception and _widget(app.selectbox, label).value == holding
    assert any(note in x.value for x in app.text) and any("question stays open" in x.value for x in app.text)
    assert not any(w.label == "Record where to spend research time" for w in app.checkbox)
    _widget(app.selectbox, "Unheld company to compare").select(other)
    _open_shortlist(app)
    assert not any(note in x.value for x in app.text)
    assert memory.outcome(stored, (stored.candidate, stored.holding)) == "No new filing pair yet."
    revised = replace(stored.candidate, values=("35.00", *stored.candidate.values[1:]))
    assert "saved period changed" in memory.outcome(stored, (revised, stored.holding))
    dates = dict(start="2027-01-01", end="2027-12-31", prior_start="2026-01-01", prior_end="2026-12-31",
                 accepted="2028-02-01T13:00:00Z")
    assert memory.outcome(stored, (replace(revised, **dates), replace(stored.holding, **dates))) == "Revisit condition met"
    held = save_positions("local", tracked, start.positions[:3], project_root=tmp_path, as_of=_DAYS[0])
    assert not memory.due_priorities(tmp_path, held, set(checks), _NOW)


def _valuation():
    import streamlit as st
    from src.holdings_research_priority_ui import _price
    from src.holdings_watchlist_fit import WatchlistResearch

    data = st.session_state.data
    pair = tuple(data["history"])[:2]
    watchlist = {k: (i,) for k, i in zip(pair, data["issuers"])}
    records = tuple(WatchlistResearch(None, "", tuple(data["history"][k]), data["inventories"][k]) for k in pair)
    _price(st, pair, watchlist, records, data["checks"], data["profile"], st.session_state.now, "paired")


def test_identical_exit_assumptions_show_both_requirements_and_withhold_divergent_closes(basket):
    from copy import deepcopy
    from test_holdings_valuation import PEER_NOW

    app = AppTest.from_function(_valuation)
    app.session_state.data = deepcopy(basket)
    app.session_state.now = PEER_NOW
    app.run()
    app.checkbox[0].check().run()
    for field, value in (("years", 3), ("rate", 0.), ("low", 15.), ("high", 30.)):
        next(box for box in app.number_input if box.key.endswith("-"+field)).set_value(value)
    app.run()
    title = "Research alternatives at a common exit"
    rows = _table(app, title)
    assert len(rows) == 4 and len({r[3] for r in rows}) == 1 and rows[0][-1] != rows[2][-1]
    next(iter(app.session_state.data["checks"].values()))["close_date"] = "2026-10-29"
    app.run()
    assert not _table(app, title)
