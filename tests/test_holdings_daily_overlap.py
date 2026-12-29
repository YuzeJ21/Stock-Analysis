"""Changed multi-question groups are scoped to one issuer and rechecked at navigation."""
from dataclasses import replace

from src import holdings_question_history as store
from src.holdings_daily_overlap import finding
from test_holdings_business_question import _ask
from test_holdings_business_review import _table, _widget
from test_holdings_daily_session import _button, _questions, _select
from test_holdings_fundamentals import KEY
from test_holdings_post_earnings import review as review
from test_holdings_review_ui import _open
from test_holdings_shared_theses import _shared

pytest_plugins = ("test_holdings_review_ui",)
_A = "Did revenue rise QoQ?"
_B = "Did net income rise QoQ?"
_C = "Did operating margin rise QoQ?"
_D = "Did revenue rise and net income rise QoQ?"


def test_daily_finds_a_maximal_group_containing_a_real_change_even_if_compound_conditions_overlap():
    old = store.Result(*KEY, "Matches", "2025-09-30", "a"*64)
    active = {q: store.Follow(q, (old,), "2025-11-15T12:00:00Z") for q in (_A, _B, _C, _D)}
    rows = dict.fromkeys(active, old)
    assert not finding(KEY, active, rows, "sheet")
    rows[_D] = replace(old, evidence="b"*64)
    item = finding(KEY, active, rows, "sheet")
    assert set(item.questions) == {_D, _C} and item.changed == 1
    rows[_A] = replace(old, evidence="c"*64)
    better = finding(KEY, active, rows, "sheet")
    assert set(better.questions) == {_A, _B, _C} and better.changed == 1
    assert finding(KEY, active, rows, "other") != better
    rows[_A] = rows[_D] = replace(old, end="2025-06-30")
    assert not finding(KEY, active, rows, "sheet")


def test_daily_opens_the_changed_issuer_and_exact_group_and_rejects_a_stale_click(tmp_path, portfolio, review):
    other, _, _ = _shared(tmp_path, portfolio, review)
    portfolio[1][other]["filing_comparison_incomplete"] = True
    app = _ask(tmp_path, _A)
    for q in (_A, _B):
        _widget(app.text_input, "Question about filed quarters").input(q).run()
        _widget(app.button, "Follow this question privately").click().run()
    history = store.history(tmp_path)
    portfolio[1][other]["filing_comparison_incomplete"] = False
    app = _open(tmp_path)
    label = "Check overlapping results · MOCK"
    assert _button(app, label) and not any(b.label == label.replace("MOCK", "FICT") for b in app.button)
    app.button(key="hp-reading-start").click().run()
    topic = _select(app, label)
    _button(app, "Inspect the matching questions").click().run()
    assert not app.exception
    assert _widget(app.selectbox, "Trace overlapping results for").value == "MOCK"
    assert set(_widget(app.multiselect, "Followed questions to compare").value) == {_A, _B}
    assert _table(app, "Overlapping business questions")[1][-3:] == ["2", "2", "2"]
    app.button(key="hp-reading-back").click().run()
    assert _questions(app).value == topic
    app = _open(tmp_path)
    stale = _button(app, label)
    portfolio[1][other]["filing_comparison_incomplete"] = True
    stale.click().run()
    assert not _table(app, "Overlapping business questions")
    assert any("overlapping results changed" in w.value for w in app.warning)
    assert store.history(tmp_path) == history
