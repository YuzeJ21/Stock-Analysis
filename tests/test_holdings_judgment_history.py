"""Trace the exact owner-selected next 10-Q without assigning a cause or a success rate."""
from dataclasses import replace
from datetime import datetime

from streamlit.testing.v1 import AppTest

from src import holdings_portfolio_tests as journal
from src.holdings_judgment_history import trace
from test_holdings_business_review import _table, _widget
from test_holdings_decision_memory import _inputs, _panel
from test_holdings_fundamentals import KEY
from test_holdings_portfolio_tests import _draft
from test_holdings_review_ui import _NOW, portfolio as portfolio
from test_holdings_watchlist_fit import _shared_filing_setup


def _pair(context, test="Revenue rises QoQ.", *, original="Revenue rises QoQ."):
    link = journal.Link(*KEY, "Company under review", original, "2025-04-01", "2025-06-30")
    plan = journal.Investigation("Orders are slowing.", "New customers offset churn.", (link,), "2025-08-20",
                                 "a"*64, "2025-06-05T12:00:00Z", ("Earlier observation.",))
    result = journal.observe(plan, link, **context)
    decision = journal.Judgment(journal.reference(plan), *KEY, result.evidence, result.reading, "Inspect renewals.",
                                "2025-08-21T12:00:00Z", "Keep my explanation", "Contracts rolled forward.", "",
                                (), (), ("2025-07-01", "2025-09-30", test, "2025-11-05"))
    return plan, decision


def test_only_the_matching_follow_up_and_unchanged_evidence_can_support_a_repeated_challenge():
    context = _inputs()["context"]
    first, kept = _pair(context)
    plans, latest = journal._index((first, kept))
    row = trace(plans, latest, kept, context)
    assert row.status == "Challenged again" and row.before.test.after == row.after.test.before == 120
    assert trace(plans, latest, kept, dict(context, incomplete={KEY})).status == "Recheck original evidence"
    assert trace(plans, latest, kept, dict(context, now=datetime.fromisoformat("2025-09-01T00:00:00Z"))).issue
    _, switched = _pair(context, "Revenue falls QoQ.")
    assert not trace(plans, latest, switched, context)
    assert trace(*journal._index((first, switched)), switched, context).issue == "Different challenge"
    revisited = replace(kept, evidence="c"*64, saved_at="2025-08-22T12:00:00Z", follow_up=())
    assert not trace(*journal._index((first, kept, revisited)), kept, context)
    stale = replace(kept, plan=journal.reference(row.follow), evidence="b"*64,
                    saved_at="2025-11-04T12:00:00Z", follow_up=())
    assert trace(*journal._index((first, kept, stale)), kept, context).issue == "Recheck later evidence"
    assert not trace({kept.plan: first}, latest, kept, context)


def test_replay_compares_both_conditions_on_the_exact_later_filing_with_distinct_baselines():
    context = _inputs()["context"]
    for old, new, expected in (
        ("rises", "rises", "Both"),
        ("rises", "falls", "Original only"),
        ("falls", "rises", "Replacement only"),
        ("falls", "falls", "Neither"),
    ):
        first, decision = _pair(context, f"Revenue {new} YoY.", original=f"Revenue {old} QoQ.")
        plans, latest = journal._index((first, decision))
        row = trace(plans, latest, decision, context)
        assert row.issue == "Different challenge" and row.replay.outcome == expected
        old_test, new_test = row.replay.observation.test, row.after.test
        assert old_test.sources[0][0] == "2025-06-30" and new_test.sources[0][0] == "2024-09-30"
        assert old_test.sources[1] == new_test.sources[1] and old_test.after == new_test.after
        assert old_test.before == row.before.test.after == 120 and new_test.before == 100
        assert datetime.fromisoformat(old_test.prior_accepted_at) < datetime.fromisoformat(decision.saved_at)
        assert plans == {decision.plan: first, journal.reference(row.follow): decision.next_plan(first)}


def test_replay_cannot_restore_a_changed_review_or_score_an_unverified_original_measure(monkeypatch):
    context = _inputs()["context"]
    first, kept = _pair(context, "Revenue falls YoY.")
    follow = kept.next_plan(first)
    stale = replace(kept, plan=journal.reference(follow), evidence="b"*64,
                    saved_at="2025-11-04T12:00:00Z", follow_up=())
    row = trace(*journal._index((first, kept, stale)), kept, context)
    assert row.issue == "Recheck later evidence" and row.replay is None
    plans, latest = journal._index((first, kept))
    observe = journal.observe

    def changed(plan, link, **data):
        if plan in (first, follow):
            return observe(plan, link, **data)
        assert plan.saved_at == kept.saved_at and link.test == first.links[0].test
        original = observe(plan, link, **data)
        return replace(original, test=replace(original.test, revenue_basis="SalesRevenueNet"))

    monkeypatch.setattr(journal, "observe", changed)
    row = trace(plans, latest, kept, context)
    assert row.replay.outcome == "Unknown · definition changed" and row.replay.observation is None
    assert row.after.test.direction == "Opposite direction"


def test_changed_test_replay_in_history_and_draft_stays_separate_from_saved_repeat_counts(
        tmp_path, portfolio, monkeypatch):
    profile, *_ = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    inputs = _inputs()
    context = inputs["context"]
    first, decision = _pair(context, "Revenue falls QoQ.")
    monkeypatch.setattr(journal, "_now", lambda: _NOW)
    journal._append(tmp_path, profile.revision, None, lambda fd, now: (first, first))
    revision = journal.load_tests(tmp_path, profile, _NOW)[2]
    journal._append(tmp_path, profile.revision, revision, lambda fd, now: (first, decision))
    original = journal.load_tests(tmp_path, profile, _NOW)
    app = AppTest.from_function(_draft, default_timeout=15)
    app.session_state.data = dict(root=tmp_path, profile=profile, **context)
    app.run().checkbox[0].check().run()
    _widget(app.selectbox, "Portfolio test").select(decision.plan).run()
    _widget(app.checkbox, "What happened after I kept or revised a view?").check().run()
    assert not app.exception
    assert _table(app, "What followed my judgments") == [["Keep my explanation", "0", "0", "0", "0", "1"]]
    assert _table(app, "Changed tests on the later filing") == [
        [KEY[0], decision.position, "2025-09-30", "Revenue rises QoQ.", "Revenue falls QoQ.", "Original only"]]
    assert len([w for w in app.get("link_button") if "Replay · 10-Q" in w.label]) == 2
    _widget(app.button, "Open the follow-up test").click().run()
    assert _table(app, "Portfolio thesis tests")[0][3:5] == ["2025-07-01", "2025-09-30"]
    assert _widget(app.radio, "My judgment").value is None
    inputs.update(plans=original[0], history=original[1])
    recall = AppTest.from_function(_panel)
    recall.session_state.inputs = inputs
    recall.run().checkbox[0].check().run()
    _widget(recall.checkbox, "Check the follow-up before reusing this judgment").check().run()
    assert not recall.exception and any("Original only" in t.value for t in recall.text)
    assert journal.load_tests(tmp_path, profile, _NOW) == original


def test_owner_can_reopen_the_follow_up_and_inspect_it_again_before_reusing_the_lesson(
        tmp_path, portfolio, monkeypatch):
    profile, _, key, records, _ = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    inputs = _inputs()
    context = inputs["context"]
    first, kept = _pair(context)
    monkeypatch.setattr(journal, "_now", lambda: _NOW)
    journal._append(tmp_path, profile.revision, None, lambda fd, now: (first, first))
    revision = journal.load_tests(tmp_path, profile, _NOW)[2]
    journal._append(tmp_path, profile.revision, revision, lambda fd, now: (first, kept))
    original = journal.load_tests(tmp_path, profile, _NOW)
    assert key == KEY and records[key][0] == context["snapshots"][key]
    app = AppTest.from_function(_draft, default_timeout=15)
    app.session_state.data = dict(root=tmp_path, profile=profile, **context)
    app.run()
    app.checkbox[0].check().run()
    _widget(app.selectbox, "Portfolio test").select(kept.plan).run()
    _widget(app.checkbox, "What happened after I kept or revised a view?").check().run()
    assert _table(app, "What followed my judgments") == [["Keep my explanation", "1", "1", "1", "1", "0"]]
    assert _table(app, "Filing results after my decisions")[0][-1] == "Challenged again"
    assert len([w for w in app.get("link_button") if "test · 10-Q" in w.label]) == 4
    _widget(app.button, "Open the follow-up test").click().run()
    assert _table(app, "Portfolio thesis tests")[0][3:5] == ["2025-07-01", "2025-09-30"]
    assert _widget(app.radio, "My judgment").value is None
    inputs.update(plans=original[0], history=original[1])
    recall = AppTest.from_function(_panel)
    recall.session_state.inputs = inputs
    recall.run().checkbox[0].check().run()
    _widget(recall.checkbox, "Check the follow-up before reusing this judgment").check().run()
    assert not recall.exception and any("challenge occurred twice" in t.value for t in recall.text)
    assert journal.load_tests(tmp_path, profile, _NOW) == original
