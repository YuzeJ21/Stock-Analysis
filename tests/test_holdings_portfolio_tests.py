"""An owner tests one event before earnings and learns from mixed outcomes, on fictional issuers."""
from datetime import date, datetime, timedelta, timezone

from streamlit.testing.v1 import AppTest

from src import holdings_portfolio_tests as journal
from src.holdings_profile import save_positions
from test_holdings_business_review import _table, _widget
from test_holdings_fundamentals import _context
from test_holdings_review_ui import _NOW, _open, _section, portfolio as portfolio
from test_holdings_watchlist_fit import _linked_quarters, _research, _shared_filing_setup


def _draft():
    import streamlit as st
    from src.holdings_portfolio_test_ui import render_portfolio_tests

    render_portfolio_tests(st, **st.session_state.data)


def _forecast():
    from datetime import date
    import streamlit as st
    from src.holdings_portfolio_test_ui import recall_lesson

    recall_lesson(st, **st.session_state.data, start=date(2027, 1, 1), end=date(2027, 3, 31), basis="Revenues")


def test_precommit_then_review_counterexample_flat_and_unavailable_results(tmp_path, portfolio, monkeypatch):
    profile, _, first, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="checked")
    tracked, checks = portfolio
    for check in checks.values():
        check["last_split"] = None
    second = profile.positions[1].identity
    clock = datetime(2025, 6, 17, tzinfo=timezone.utc)
    monkeypatch.setattr(journal, "_now", lambda: clock)
    draft = AppTest.from_function(_draft, default_timeout=15)
    draft.session_state.data = dict(root=tmp_path, profile=profile, now=clock, checks={}, inventories={},
                                    coverage={}, issuers={}, snapshots={}, incomplete=set())
    draft.run()
    draft.checkbox[0].check().run()
    _widget(draft.text_input, "Shared business event").input("Private spending slowdown")
    draft.multiselect[0].set_value(["FICT", "MOCK", "SAMP"]).run()
    _widget(draft.text_input, "What would you want to know after results?").input("Did suppliers absorb it?")
    _widget(draft.date_input, "Shared quarter starts").set_value(date(2025, 7, 1))
    _widget(draft.date_input, "Shared quarter ends").set_value(date(2025, 9, 30))
    for name, role in zip(("FICT", "MOCK", "SAMP"), ("Buyer", "Supplier", "Distributor"), strict=True):
        _widget(draft.text_input, f"How does the event affect {name}?").input(role)
        _widget(draft.selectbox, f"What would challenge the {name} link?").select(
            "Revenue falls YoY." if name == "FICT" else "Revenue rises YoY.")
    draft.run()
    assert not draft.exception
    _widget(draft.date_input, "Review the group on (ET)").set_value(date(2025, 11, 6)).run()
    assert _widget(draft.button, "Save portfolio test").disabled
    _widget(draft.checkbox, "I checked each role, test and quarter").check().run()
    _widget(draft.button, "Save portfolio test").click().run()
    assert not draft.exception and len(_table(draft, "Portfolio thesis tests")) == 3
    assert not journal.due_tests(tmp_path, profile, dict(now=clock))

    def flat(facts, filings):
        _linked_quarters(facts, filings)
        facts["Revenues"]["units"]["USD"][-1]["val"] = 130

    records[second] = _research(second, _context(flat), stamp)
    retained = [records[first][0]]
    monkeypatch.setattr(journal, "list_research_contexts", lambda **kwargs: retained)
    monkeypatch.setattr(journal, "_now", lambda: _NOW)
    app = _open(tmp_path)
    daily = "Review FICT portfolio test · 2025-11-06 ET"
    assert not any("Private spending" in h.proto.body for h in app.get("html"))
    _widget(app.button, daily).click().run()
    rows = _table(app, "Portfolio thesis tests")
    assert [r[-2] for r in rows] == ["Opposite direction", "No change", "No comparison"]
    _widget(app.checkbox, "Model this event across the portfolio").check().run()
    for name, move in (("FICT", "-10"), ("MOCK", "5"), ("SAMP", "0")):
        _widget(app.text_input, name+" price move (%)").input(move)
    app.run()
    assert not app.exception and any("Hypothetical stock values" in h.proto.body for h in app.get("html"))
    note = "Check the order backlog before revising sales."
    _widget(app.text_input, "What should the next FICT estimate take into account?").input(note).run()
    _widget(app.checkbox, "I reviewed the FICT comparison and my interpretation").check().run()
    retained.append(_research(first, _context(flat), stamp)[0])
    _widget(app.button, "Save FICT lesson").click().run()
    assert not app.exception and not journal.load_tests(tmp_path, profile, _NOW)[1]
    retained.pop()
    _widget(app.button, "Save FICT lesson").click().run()
    assert not app.exception and _table(app, "Portfolio thesis tests")[0][-1] == "Reviewed"
    _section(app, "Overview")
    assert not any(w.label == daily for w in app.button)
    assert any(w.label.startswith("Review MOCK portfolio test") for w in app.button)
    forecast = AppTest.from_function(_forecast)
    forecast.session_state.data = dict(root=tmp_path, profile=profile, key=first, cutoff=_NOW+timedelta(minutes=1))
    forecast.run()
    assert not forecast.text
    forecast.checkbox[0].check().run()
    assert not forecast.exception and any(note in t.value for t in forecast.text)
    records[first] = _research(first, _context(flat), stamp)
    app.run()
    _widget(app.button, daily).click().run()
    assert _table(app, "Portfolio thesis tests")[0][-1] == "Evidence changed"
    new = save_positions("local", tracked, profile.positions[1:], project_root=tmp_path, as_of=profile.as_of)
    assert journal.load_tests(tmp_path, new, _NOW)[:2] == ({}, {})
