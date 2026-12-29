"""Interim comparisons never score or overwrite an annual research decision."""
from copy import deepcopy
from dataclasses import replace
import json

from streamlit.testing.v1 import AppTest

from src import holdings_passage_review as local, holdings_research_priority as memory
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_candidate_history import series
from src.holdings_post_earnings import _filing
from src.holdings_priority_interim import after_decision, original
from src.holdings_profile import Position, PositionProfile
from test_holdings_business_review import _table, _widget
from test_holdings_candidate_followthrough import _inputs, _CANDIDATE, OTHER, FICT, KEY, _NOW


def _priority():
    records, _, _ = _inputs()
    statements, checks = [], {}
    for issuer, key in ((OTHER, _CANDIDATE), (FICT, KEY)):
        record = records[key]
        checks[key] = dict(filing_status="checked", filing_success_at=record.inventory["observed_at"])
        period, anchor, issue = _filing(issuer, record.saves[0], record.inventory, "annual", _NOW)
        assert not issue
        statements.append(memory.basis(key, (period, _utc_timestamp(anchor["accepted_at"]))))
    priority = memory.ChallengedPriority(*statements, OTHER.ticker, "Expansion is durable.", "Revenue growth",
                                         False, "2027-01-04", "", "2026-03-30T12:00:00Z",
                                         "Pricing is weak.", "Operating margin change")
    return records, priority, checks


def test_only_strictly_later_reports_and_unchanged_annual_statements_can_inform_the_earlier_priority():
    records, decision, checks = _priority()
    a, b = (series(k, records[k], _NOW) for k in decision.pair)
    assert len(after_decision(decision, a, b)) == 2
    late = replace(decision, saved_at=a[-1].accepted)
    assert after_decision(late, a, b) == ((a[0], b[0]),)
    assert not after_decision(replace(decision, saved_at=a[0].accepted), a, b)
    bad = replace(decision.candidate, values=("49.00", *decision.candidate.values[1:]))
    assert not original(bad, OTHER, records[_CANDIDATE], checks[_CANDIDATE], _NOW, {}, "test")
    assert not original(decision.candidate, OTHER, records[_CANDIDATE], {}, _NOW, {}, "test")
    assert memory.comparison_issue(decision, (a[0], b[0]))


def _panel():
    import streamlit as st
    from src.holdings_research_priority_ui import render_priority

    records, row, checks, profile, companies, now = st.session_state.data
    watchlist = {key: (company, None, lambda key=key: records[key]) for company, key in zip(companies, row.pair)}
    render_priority(st, st.session_state.root, profile, row.candidate.key, records[row.candidate.key],
                    watchlist, checks, now, "private", None, incumbent=row.holding.key)


def test_new_counterevidence_is_qualified_as_interim_recalled_only_on_request_and_removed_after_a_hold(
        tmp_path, monkeypatch):
    records, decision, checks = _priority()
    profile = PositionProfile((Position(*KEY, 1),), "2026-10-29", True, (), "test")
    monkeypatch.setattr(memory, "load_priorities", lambda *a: ((decision,), "initial"))
    calls = []
    monkeypatch.setattr(local, "_run_swift", lambda packet: calls.append(json.loads(packet)) or "B timing")
    app = AppTest.from_function(_panel, default_timeout=12)
    data = records, decision, checks, profile, (OTHER, FICT), _NOW
    saved = deepcopy(data)
    app.session_state.data = data
    app.session_state.root = tmp_path
    app.run()
    title = "Interim evidence for the annual research priority"
    assert not _table(app, title)
    _widget(app.checkbox, "Check interim evidence for this annual priority").check().run()
    rows = _table(app, title)
    assert [r[-1] for r in rows] == ["Opposite", "Same direction", "Same direction", "Opposite"]
    assert any("later comparable filing" in w.value for w in app.text)
    _widget(app.checkbox, "Revisit both explanations with the new reports").check().run()
    assert _widget(app.text_input, "Reason for my earlier focus").value == decision.why
    assert not calls
    _widget(app.button, "Ask this Mac about the interim evidence").click().run()
    assert calls[0]["alternative"] == decision.alternative
    assert all(t not in str(calls[0]) for t in (decision.due, "FICT", "MOCK", "sec.gov"))
    assert any("Question about the quarter ended 2026-06-30" in w.value for w in app.text)
    assert app.session_state.data == saved
    checks[KEY]["filing_status"] = "failed"
    app.run()
    assert not _table(app, title) and len(calls) == 1 and not app.text_input
