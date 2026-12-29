"""Replay private judgments without supplying a later answer to an earlier model challenge."""
from dataclasses import replace
import json

from src import holdings_passage_review as local, holdings_portfolio_tests as journal
from src.holdings_business_question import parse
from src.holdings_overlap_memory import Decision, at_decision
from test_holdings_business_question import _ask
from test_holdings_business_review import _table, _widget
from test_holdings_decision_memory import _inputs
from test_holdings_fundamentals import KEY
from test_holdings_judgment_history import _pair
from test_holdings_review_ui import _NOW, portfolio as portfolio
from test_holdings_watchlist_fit import _shared_filing_setup

_QUERIES = ("Did revenue rise QoQ?", "Did net income rise QoQ?")


def test_original_judgment_has_its_own_quarter_and_strict_acceptance_cutoff():
    context = _inputs()["context"]
    plan, saved = _pair(context)
    item = Decision(plan, plan.links[0], saved)
    tests = tuple(map(parse, (*_QUERIES, "Did revenue fall YoY?")))
    _, answers = at_decision(item, tests, context)
    assert [r.status for r in answers] == ["Matches", "Matches", "Unknown"]
    assert all("2025-09-30" not in a.text for a in answers)
    tie = answers[0].reports[-1].accepted_at.isoformat()
    assert not at_decision(replace(item, judgment=replace(saved, saved_at=tie)), tests, context)
    assert not at_decision(replace(item, judgment=replace(saved, evidence="f"*64)), tests, context)
    assert not at_decision(item, tests, dict(context, incomplete={KEY}))


def test_earlier_and_later_challenges_have_disjoint_packets_and_private_decision_stays_local(
        tmp_path, portfolio, monkeypatch):
    profile, _, _, _, _ = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    plan, decision = _pair(_inputs()["context"])
    decision = replace(decision, forecasts=("Private forecast.",), valuation=("Private valuation.",))
    monkeypatch.setattr(journal, "_now", lambda: _NOW)
    journal._append(tmp_path, profile.revision, None, lambda fd, now: (plan, plan))
    revision = journal.load_tests(tmp_path, profile, _NOW)[2]
    journal._append(tmp_path, profile.revision, revision, lambda fd, now: (plan, decision))
    original = journal.load_tests(tmp_path, profile, _NOW)
    sent = []
    monkeypatch.setattr(local, "_run_swift", lambda raw: sent.append(json.loads(raw)) or "A timing")
    app = _ask(tmp_path, _QUERIES[0])
    for query in _QUERIES:
        _widget(app.text_input, "Question about filed quarters").input(query).run()
        _widget(app.button, "Follow this question privately").click().run()
    _widget(app.checkbox, "Where do my followed questions overlap?").check().run()
    _widget(app.multiselect, "Followed questions to compare").set_value(list(_QUERIES)).run()
    _widget(app.checkbox, "What was public when I made an earlier judgment?").check().run()
    assert not any(decision.note in t.value for t in app.text)
    _widget(app.selectbox, "Revisit a decision about this holding").select_index(0).run()
    assert _table(app, "Revisiting my original decision")[0] == ["A", "Matches", "Matches", "No direction changed"]
    assert any(decision.note in t.value for t in app.text)
    choose = "Facts to use from this window"
    ask = "Ask this Mac using just this window"
    _widget(app.multiselect, choose).set_value(["A", "B"]).run()
    assert not sent
    _widget(app.button, ask).click().run()
    assert len(sent[0]["passages"]) == 2 and sent[0]["assumption"] == plan.event
    assert "2025-03-31" in str(sent[0]) and "2025-09-30" not in str(sent[0])
    assert any("Question about fact A" in t.value for t in app.text)
    _widget(app.radio, "Evidence window for the challenge").set_value("Filed afterward").run()
    assert not _widget(app.multiselect, choose).value and not any("Question about fact A" in t.value for t in app.text)
    _widget(app.multiselect, choose).set_value(["A"]).run()
    _widget(app.button, ask).click().run()
    assert len(sent[1]["passages"]) == 1 and "2025-09-30" in str(sent[1]) and "2025-03-31" not in str(sent[1])
    assert all(s not in str(sent) for s in ("Private", decision.note, decision.reason, "FICT", "https://"))
    assert journal.load_tests(tmp_path, profile, _NOW) == original
    monkeypatch.setattr(journal, "observe", lambda *a, **kw: None)
    app.run()
    assert not _table(app, "Revisiting my original decision") and _table(app, "Overlapping business questions")
    assert not any(decision.note in t.value or "Question about fact A" in t.value for t in app.text)
    assert len(sent) == 2
