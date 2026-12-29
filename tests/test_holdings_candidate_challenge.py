"""Fictional unheld issuers, local fixtures and an explicitly stubbed Mac selector."""
from dataclasses import asdict, replace
import json

import pytest

from src import holdings_passage_review as local, holdings_research_priority as memory
from src.holdings_profile import load_position_profile, save_positions
from test_holdings_business_review import _widget
from test_holdings_candidate_changes import _priority
from test_holdings_fundamentals import _context
from test_holdings_review_ui import _DAYS, _NOW, _open, _section, portfolio as portfolio
from test_holdings_watchlist_fit import _linked_quarters, _open_shortlist, _research, _shared_filing_setup


def test_counterargument_needs_a_separate_observed_lead_and_resolves_only_with_new_filings():
    old = _priority(("SAMP", "0000009876"), ("FICT", "0000001234"))
    fields = dict(vars(old), origin="b"*64, alternative="Premium mix could persist.", counter_metric="Operating margin")
    with pytest.raises(ValueError):
        memory.ChallengedLinkedPriority(**fields)  # tie
    fields["candidate"] = replace(old.candidate, values=("10.00", None, None, "11.00"))
    row = memory.ChallengedLinkedPriority(**fields)
    for override in (dict(focus="Undecided"), dict(focus="SAMP"), dict(alternative=row.why),
                     dict(counter_metric="Cash margin change"), dict(metric=row.counter_metric)):
        with pytest.raises(ValueError):
            replace(row, **override)
    assert memory._decode(**json.loads(json.dumps(asdict(row)))) == row
    assert isinstance(row, memory.LinkedPriority)
    assert memory._schema((old, row)) == "research-priorities-v3"
    changed = replace(row.candidate, values=("25.00", None, None, "6.00"))
    assert "saved period changed" in memory.counter_outcome(row, (changed, row.holding))
    dates = dict(start="2025-07-01", end="2025-09-30", prior_start="2024-07-01", prior_end="2024-09-30",
                 accepted="2025-11-03T22:11:00Z")
    pair = replace(changed, **dates), replace(row.holding, **dates)
    assert memory.outcome(row, pair) == "Revisit condition met"
    assert "FICT is now higher by 2.50 pp" in memory.counter_outcome(row, pair)
    for value, expected in ((None, "unavailable"), ("8.50", "tied"), ("9.50", "SAMP is still higher")):
        current = replace(pair[0], values=("25.00", None, None, value)), pair[1]
        assert expected in memory.counter_outcome(row, current)


def test_shortlist_challenge_is_manual_by_default_and_saves_only_owner_reasoning(tmp_path, portfolio, monkeypatch):
    whole, _, first, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    tracked, checks = portfolio
    sheet = save_positions("local", tracked, whole.positions[:2], project_root=tmp_path, as_of=_DAYS[0])
    candidate = whole.positions[2].identity

    def different_mix(facts, filings):
        _linked_quarters(facts, filings)
        facts["Revenues"]["units"]["USD"][2]["val"] = 120
        facts["OperatingIncomeLoss"]["units"]["USD"][2]["val"] = 18

    records[candidate] = _research(candidate, _context(different_mix), stamp)
    checks[candidate].update(last_split=None, filing_success_at=stamp, price_status="stale")
    monkeypatch.setattr(memory, "_now", lambda: _NOW)
    monkeypatch.setattr(memory, "list_research_contexts", lambda ticker, sec_cik, **kw: [records[ticker, sec_cik][0]])
    calls = []
    monkeypatch.setattr(local, "_run_swift", lambda payload: calls.append(json.loads(payload)) or "A timing")
    app = _open(tmp_path)
    _section(app, "Financials")
    _open_shortlist(app)
    _widget(app.selectbox, "Unheld company to compare").select(candidate)
    _open_shortlist(app)
    _widget(app.selectbox, "Compare research priority against a holding").select(first)
    _open_shortlist(app)
    _widget(app.checkbox, "Record where to spend research time").check()
    _open_shortlist(app)
    why = "Contract renewals may explain stronger sales."
    alt = "Product mix may protect margins."
    _widget(app.selectbox, "Research first").select(first[0])
    _widget(app.text_input, "Why this priority?").input(why)
    _widget(app.selectbox, "Measure to revisit").select("Revenue growth")
    _widget(app.selectbox, f"Revisit if {candidate[0]} is").select("Below "+first[0])
    _widget(app.date_input, "Revisit research priority on (ET)").set_value(_NOW.date())
    _open_shortlist(app)
    _widget(app.checkbox, f"What could favor researching {candidate[0]} first?").check()
    _open_shortlist(app)
    field = f"Why might {candidate[0]} deserve more research?"
    _widget(app.text_input, field).input(alt)
    _open_shortlist(app)
    select = f"Check whether {candidate[0]} stays higher on"
    assert not calls and _widget(app.selectbox, select).options == ["Operating margin"]
    _widget(app.button, "Ask this Mac what to question").click()
    _open_shortlist(app)
    packet, = calls
    assert packet["assumption"] == why and packet["alternative"] == alt
    reading, = packet["passages"]
    assert reading["date"] == "2025-11-03" and "15.00%" in reading["text"] and "10.00%" in reading["text"]
    assert all(x not in str(packet) for x in ("Private role", first[0], candidate[0], "https", "000000"))
    assert any("Question for A" in x.value for x in app.text) and _widget(app.selectbox, select).value is None
    _widget(app.selectbox, select).select("Operating margin")
    _open_shortlist(app)
    confirm = "I checked the pair, evidence and revisit condition"
    _widget(app.checkbox, confirm).check()
    _open_shortlist(app)
    _widget(app.text_input, field).input(alt+" Check discounting.")
    _open_shortlist(app)
    assert _widget(app.button, "Save research priority").disabled and not any("Question for" in x.value for x in app.text)
    _widget(app.checkbox, confirm).check()
    _open_shortlist(app)
    _widget(app.button, "Save research priority").click()
    _open_shortlist(app)
    row, = memory.load_priorities(tmp_path, _NOW)[0]
    assert row.alternative == alt+" Check discounting." and row.metric == "Revenue growth"
    assert row.counter_metric == "Operating margin" and row.focus == first[0] and len(calls) == 1
    _open_shortlist(app)
    assert any(row.alternative in t.value and "higher by 5.00 pp" in t.value for t in app.text)
    assert load_position_profile("local", tracked, project_root=tmp_path) == sheet
