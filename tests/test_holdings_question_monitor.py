"""A followed question changes only on evidence or membership changes, never a price tick."""
from dataclasses import replace

from src import holdings_question_history as store
from src.holdings_profile import load_position_profile, save_positions
from src.holdings_question_monitor import compare
from test_holdings_business_question import _ask
from test_holdings_business_review import _table, _widget
from test_holdings_dcf_progress import _sample, pair as pair, sales_pair as sales_pair
from test_holdings_daily_session import _button, _questions, _select
from test_holdings_post_earnings import review as review
from test_holdings_profile import _path
from test_holdings_review_ui import _open, _section
from test_holdings_shared_theses import _shared

pytest_plugins = ("test_holdings_review_ui",)
_QUESTION = "Did revenue rise YoY?"
_TITLE = "Changes since following this question"


def test_follow_from_business_review_then_inspect_changed_evidence_and_stop_without_losing_history(
        tmp_path, portfolio, review):
    other, first, second = _shared(tmp_path, portfolio, review)
    original = first.read_bytes(), second.read_bytes()
    app = _ask(tmp_path, "Where did revenue grow year-over-year?")
    assert store.active(tmp_path)[0] == {}
    _button(app, "Follow this question privately").click().run()
    assert not app.exception
    saved, rev = store.active(tmp_path)
    assert set(saved) == {_QUESTION}
    rows = saved[_QUESTION].results
    assert [r.status for r in rows] == ["Matches", "Counterexample", "Unknown", "Unknown"]
    path = _path(tmp_path).with_name(store._FILE)
    assert all(s not in path.read_text() for s in ("Where did", "Check quarterly", "180.00", "https://"))
    portfolio[1][other]["price_status"] = "stale"
    app = _open(tmp_path)
    link = "Review changes · " + _QUESTION
    assert not any(b.label == link for b in app.button)
    portfolio[1][other]["filing_comparison_incomplete"] = True
    app.run()
    assert any(b.label == link for b in app.button)
    assert store.active(tmp_path) == (saved, rev)
    app.button(key="hp-reading-start").click().run()
    topic = _select(app, "Business changes · " + _QUESTION)
    _button(app, "Compare with my saved answers").click().run()
    assert _table(app, _TITLE) == [["MOCK", "Counterexample · 2025-09-30", "Unknown · No pair",
                                    "Counterexample → Unknown"]]
    app.button(key="hp-reading-back").click().run()
    assert _questions(app).value == topic
    assert store.active(tmp_path) == (saved, rev)
    _button(app, "Compare with my saved answers").click().run()
    _button(app, "Use current answers as comparison").click().run()
    assert not _table(app, _TITLE)
    assert store.active(tmp_path)[0][_QUESTION].results[1].status == "Unknown"
    portfolio[1][other]["filing_comparison_incomplete"] = False
    fresh = _open(tmp_path)
    _button(fresh, link).click().run()
    assert _table(fresh, _TITLE)[0][-1] == "Unknown → Counterexample"
    _button(fresh, "Stop following this question").click().run()
    assert not fresh.exception and store.active(tmp_path)[0] == {}
    assert len(store.history(tmp_path)[0]) == 3
    assert original == (first.read_bytes(), second.read_bytes())


def test_new_and_removed_positions_are_separate_from_evidence_and_old_links_cannot_substitute_results(
        tmp_path, portfolio, review):
    other, _, _ = _shared(tmp_path, portfolio, review)
    app = _ask(tmp_path, _QUESTION)
    _button(app, "Follow this question privately").click().run()
    tracked, checks = portfolio
    sheet = load_position_profile("local", tracked, project_root=tmp_path)
    keep = tuple(p for p in sheet.positions if p.identity != other)
    save_positions("local", tracked, keep, project_root=tmp_path, as_of=sheet.as_of)
    app = _open(tmp_path)
    action = "Review changes · " + _QUESTION
    link = _button(app, action)
    checks[keep[0].identity]["filing_comparison_incomplete"] = True
    link.click().run()
    assert not _table(app, _TITLE)
    assert any("That comparison changed" in w.value for w in app.warning)
    checks[keep[0].identity]["filing_comparison_incomplete"] = False
    _section(app, "Overview")
    _button(app, action).click().run()
    assert _table(app, _TITLE)[0][-1] == "No longer held"
    _button(app, "Use current answers as comparison").click().run()
    save_positions("local", tracked, sheet.positions, project_root=tmp_path, as_of=sheet.as_of)
    fresh = _open(tmp_path)
    fresh.button(key="hp-daily-business").click().run()
    _widget(fresh.checkbox, "Ask one question across holdings").check().run()
    _button(fresh, _QUESTION).click().run()
    assert _table(fresh, _TITLE)[0][-1] == "Added holding"


def test_new_period_and_changed_measure_are_distinct_even_with_unchanged_direction():
    a = store.Result("FICT", "0000001234", "Matches", "2025-03-31", "a"*64)
    baseline = store.Follow(_QUESTION, (a,), "2025-10-01T00:00:00Z")
    assert not compare(baseline, (a,)).rows
    b = replace(a, evidence="b"*64)
    assert compare(baseline, (b,)).rows[0][-1] == "Evidence changed"
    assert compare(baseline, (replace(b, end="2025-06-30"),)).rows[0][-1] == "New quarter"


def test_two_unknown_answers_still_reveal_a_new_checked_quarter_and_disallow_superseded_peers(sales_pair):
    from src.holdings_business_question import answer, parse
    from src.holdings_question_candidates import _latest
    from src.holdings_question_monitor import snapshot

    records = []
    for count in (2, 3):
        company, _, context = _sample(sales_pair, count=count)
        inv = context["inventories"][company.key]
        found = answer(company, parse(_QUESTION), inv, set())
        assert found.status == "Unknown" and not found.facts and len(found.reports) == 1
        records.append(snapshot({company.key: found}))
    original = store.Follow(_QUESTION, records[0], "2026-08-20T00:00:00Z")
    assert compare(original, records[1]).rows[0][-1] == "New quarter"
    sequential = answer(company, parse("Did revenue fall QoQ?"), inv, set())
    assert sequential.status == "Counterexample" and sequential.facts[0].direction == "Flat"
    assert _latest(sequential, inv) == sequential
    newer = dict(inv, metadata_gaps=[{"period_end": "2026-12-31"}])
    assert _latest(sequential, newer).issue
    assert not answer(company, parse(_QUESTION), inv, {company.key}).reports
