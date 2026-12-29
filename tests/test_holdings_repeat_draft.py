"""Private forecast entry against synthetic quarterly receipts and a dated valuation."""
from copy import deepcopy
from dataclasses import replace
from datetime import date, datetime, timezone
import json

from streamlit.testing.v1 import AppTest

from src import holdings_daily_repeat as daily, holdings_expectations as forecasts, holdings_repeat_draft as draft
from src.holdings_candidate_outcomes import annual
from src.holdings_fundamentals import quarter_sources
from src.holdings_watchlist_fit import WatchlistResearch
from test_holdings_business_review import _table, _widget
from test_holdings_candidate_followthrough import _reported
from test_holdings_candidate_history import KEY, FICT, _context
from test_holdings_repeat_scenario import _case_and_outcome, pair as pair, sales_pair as sales_pair
from test_holdings_review_ui import portfolio as portfolio
from test_holdings_watchlist_fit import _research, _shared_filing_setup


def _panel():
    import streamlit as st
    from src.holdings_expectations import render_expectations

    st.session_state["hp-expectations"] = True
    render_expectations(st, **st.session_state.inputs)


def test_proposed_rule_shows_the_quiet_amount_and_a_model_change_requires_a_new_preview(
        tmp_path, portfolio, monkeypatch, sales_pair):
    profile, *_ = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    now = datetime(2026, 8, 14, 18, tzinfo=timezone.utc)
    monkeypatch.setattr(forecasts, "_now", lambda: now)
    raw = _context(lambda f, r: _reported(f, r, (33, 31)))
    latest, inv = _research(KEY, json.loads(json.dumps(raw).replace("2026-10-30", "2026-08-14")), now.isoformat())
    check = dict(filing_status="checked", filing_success_at=inv["observed_at"])
    record = WatchlistResearch(None, "", (latest,), inv, coverage="Checked")
    business = annual(FICT, record, check, now, {}, "test")
    base, outcome, *_ = _case_and_outcome(sales_pair)
    current = inv["latest"]["annual"]
    case = replace(base, saved="2026-03-25T00:00:00Z", filing=current, annual=business.periods[-1], inventory=inv)
    old = replace(outcome, current=current, growth=(.288,), progress=business.sales)
    saves = [latest, deepcopy(latest)]
    monkeypatch.setattr(draft, "list_research_contexts", lambda **kw: saves)
    monkeypatch.setattr(daily, "verified_dcf", lambda *a, **kw: (case, ""))
    monkeypatch.setattr(daily, "review", lambda *a, **kw: (old, ""))
    stocks = {(i.ticker, i.sec_cik): i for i in portfolio[0]}
    app = AppTest.from_function(_panel, default_timeout=15)
    app.session_state.inputs = dict(issuers=[stocks[p.identity] for p in profile.positions], today=now.date(),
                                    snapshots=quarter_sources({KEY: latest}, {KEY: saves}), checks={KEY: check},
                                    profile_key="local", project_root=tmp_path, confirmed=True, profile=profile,
                                    inventories={KEY: inv}, coverage={KEY: "Checked"})
    app.run()
    _widget(app.selectbox, "US GAAP figure").select("Revenues")
    _widget(app.date_input, "Quarter starts").set_value(date(2026, 7, 1))
    _widget(app.date_input, "Quarter ends").set_value(date(2026, 9, 30))
    app.run()
    _widget(app.text_input, "My expectation in full USD").input("41")
    _widget(app.text_input, "Lowest expected USD").input("39")
    _widget(app.text_input, "Highest expected USD").input("45")
    _widget(app.selectbox, "Revisit if reported amount is").select("Below")
    _widget(app.text_input, "Review threshold in full USD").input("40")
    inspect, save = "Preview before locking", "Save my expectation"
    _widget(app.button, inspect).click().run()
    assert _table(app, draft.TITLE) == [["Draft", "$39.00 to $45.00", "$39.00 to $42.75", "$40.00 to $42.75"]]
    assert not forecasts.expectations(tmp_path)[0]
    case = replace(case, snapshot_sha256="b"*64)
    _widget(app.button, save).click().run()
    assert not forecasts.expectations(tmp_path)[0] and any("Preview" in w.value for w in app.warning)
    _widget(app.text_input, "Review threshold in full USD").input("42.76")
    _widget(app.button, inspect).click().run()
    assert _table(app, draft.TITLE)[0][-1] == "None"
    _widget(app.button, save).click().run()
    assert not app.exception
    saved, = forecasts.expectations(tmp_path)[0]
    assert saved.review_usd == "42.76" and saved.usd == "41"
