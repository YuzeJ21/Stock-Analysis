"""Retrospective questions never become scheduled tests or self-fulfilling forecasts."""
import json
from dataclasses import replace

from src import holdings_passage_review as local, holdings_portfolio_tests as journal
from src.holdings_business_question import compare_reports, parse
from src.holdings_expectations import _direct_quarter
from src.holdings_question_memory import compare
from test_holdings_business_question import _ask
from test_holdings_business_review import _table, _widget
from test_holdings_daily_session import _button, _questions
from test_holdings_decision_memory import _inputs
from test_holdings_fundamentals import KEY
from test_holdings_judgment_history import _pair
from test_holdings_review_ui import _NOW, _open, portfolio as portfolio
from test_holdings_watchlist_fit import _shared_filing_setup


def test_query_direction_does_not_rewrite_the_original_test_and_late_judgments_do_not_count():
    context = _inputs()["context"]
    plan, scheduled = _pair(context)
    kept = replace(scheduled, follow_up=())
    parsed = parse("Did revenue fall QoQ?")
    inventory = context["inventories"][KEY]
    reports = [_direct_quarter(context["issuers"][KEY], context["snapshots"][KEY], inventory, context["now"], end)[0]
               for end in ("2025-06-30", "2025-09-30")]
    answer = compare_reports(KEY, parsed, inventory, *reports, require_latest=True)

    def find(decision=kept, row=answer, question=parsed):
        return compare(*journal._index((plan, decision)), question, {KEY: row}, context)[0]

    assert answer.status == "Counterexample"
    assert find()[0].outcome == "Challenged again"
    assert not find(scheduled) and not find(replace(kept, position="Still uncertain"))
    assert not find(replace(kept, saved_at="2025-09-30T10:00:00Z"))
    assert not find(replace(kept, evidence="c"*64))
    assert not find(row=replace(answer, facts=(replace(answer.facts[0], basis="SalesRevenueNet"),)))
    assert not find(question=parse("Did revenue rise YoY?"))
    flat = replace(answer.facts[0], after=answer.facts[0].before)
    assert find(row=replace(answer, facts=(flat,)))[0].outcome == "Did not recur"


def test_owner_can_challenge_an_unscheduled_view_without_exposing_decision_notes_or_changing_it(
        tmp_path, portfolio, monkeypatch):
    profile, _, _, _, _ = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    plan, kept = _pair(_inputs()["context"])
    kept = replace(kept, follow_up=(), forecasts=("Private estimate.",), valuation=("Private valuation.",))
    monkeypatch.setattr(journal, "_now", lambda: _NOW)
    journal._append(tmp_path, profile.revision, None, lambda fd, now: (plan, plan))
    revision = journal.load_tests(tmp_path, profile, _NOW)[2]
    journal._append(tmp_path, profile.revision, revision, lambda fd, now: (plan, kept))
    original = journal.load_tests(tmp_path, profile, _NOW)
    calls = []
    monkeypatch.setattr(local, "_run_swift", lambda raw: calls.append(json.loads(raw)) or "B timing")
    app = _ask(tmp_path, "Did revenue rise QoQ?")
    _widget(app.checkbox, "Do these filings challenge explanations I kept?").check().run()
    title = "What I kept before this filing"
    assert _table(app, title) == [["FICT", "2025-08-21", "Revenue rises QoQ.", "2025-06-30",
                                   "2025-09-30", "Challenged again"]]
    _widget(app.selectbox, "Inspect an earlier judgment").select_index(0).run()
    assert not calls and any(kept.note in t.value and kept.reason in t.value for t in app.text)
    assert len([w for w in app.get("link_button") if "Judgment 10-Q" in w.proto.label]) == 3
    _widget(app.button, "Challenge my earlier explanation on this Mac").click().run()
    assert not app.exception and len(calls) == 1
    assert calls[0]["assumption"] == plan.event and calls[0]["alternative"] == plan.question
    assert len(calls[0]["passages"]) == 2
    assert all(word not in str(calls) for word in ("Private", kept.note, kept.reason, KEY[0], KEY[1]))
    assert any("Suggested question about B" in t.value for t in app.text)
    assert journal.load_tests(tmp_path, profile, _NOW) == original
    monkeypatch.setattr(journal, "observe", lambda *args, **options: None)
    app.run()
    assert not _table(app, title) and _table(app, "Question across holdings")
    assert not any("Suggested question about" in t.value for t in app.text) and len(calls) == 1


def test_changed_follow_opens_the_exact_kept_view_first_and_a_changed_judgment_invalidates_the_click(
        tmp_path, portfolio, monkeypatch):
    profile, _, _, _, _ = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    plan, decision = _pair(_inputs()["context"])
    kept = replace(decision, follow_up=())
    monkeypatch.setattr(journal, "_now", lambda: _NOW)
    journal._append(tmp_path, profile.revision, None, lambda fd, now: (plan, plan))
    revision = journal.load_tests(tmp_path, profile, _NOW)[2]
    journal._append(tmp_path, profile.revision, revision, lambda fd, now: (plan, kept))
    portfolio[1][KEY]["filing_comparison_incomplete"] = True
    question = "Did revenue rise QoQ?"
    app = _ask(tmp_path, question)
    _button(app, "Follow this question privately").click().run()
    portfolio[1][KEY]["filing_comparison_incomplete"] = False
    app = _open(tmp_path)
    assert any("FICT · Check a challenge" in t.value for t in app.text)
    app.button(key="hp-reading-start").click().run()
    picker = _questions(app)
    assert "Business changes · " + question in picker.options[0]
    assert sum(question in name for name in picker.options) == 1
    assert not any(kept.reason in t.value or kept.note in t.value for t in app.text)
    _button(app, "Compare with my saved answers").click().run()
    assert _table(app, "What I kept before this filing")[0][-1] == "Challenged again"
    assert _widget(app.selectbox, "Inspect an earlier judgment").value == 0
    assert any(kept.reason in t.value for t in app.text)
    app = _open(tmp_path)
    stale = _button(app, "Review changes · " + question)
    monkeypatch.setattr(journal, "load_tests", lambda *args: ({}, {}, None))
    stale.click().run()
    assert not _table(app, "What I kept before this filing")
    assert any("That comparison changed" in w.value for w in app.warning)
    assert not any(kept.note in t.value for t in app.text)
