"""Independent review of current patterns, with repeated directions and partial evidence."""
from decimal import Decimal
import json

from src import holdings_passage_review as local, holdings_question_history as store
from src.holdings_business_question import Answer, Fact, parse
from src.holdings_question_overlap import Overlap, interaction, score
from test_holdings_business_question import _ask
from test_holdings_business_review import _table, _widget
from test_holdings_fundamentals import KEY
from test_holdings_post_earnings import review as review
from test_holdings_shared_theses import _shared

pytest_plugins = ("test_holdings_review_ui",)
_A = "Did revenue rise YoY?"
_B = "Did operating margin fall and revenue rise YoY?"
_C = "Did net income fall YoY?"
_D = "Did revenue fall YoY?"


def test_unknown_directions_are_bounded_by_known_components_flat_values_and_mutual_exclusion():
    tests = tuple(map(parse, (_A, _B, _C, _D)))
    unknown = Answer(KEY, (), (), "No pair")
    assert score(tests, [unknown]*4) == Overlap(0, 0, 3, 4)
    assert interaction(tests[0], tests[1]) == "Same direction reused"
    assert interaction(tests[0], tests[3]) == "Opposite directions"
    assert interaction(tests[0], parse("Did revenue drop QoQ?")) == "Separate comparisons"
    assert interaction(tests[0], parse("Did net sales drop YoY?")) == "Opposite directions"
    flat = Fact("revenue", "Revenues", Decimal(1), Decimal(1), True)
    partial = Answer(KEY, (), (None, flat), "Missing margin")
    assert score(tests, [unknown, partial, unknown, unknown]) == Overlap(0, 0, 1, 4)
    matching = Fact("revenue", "Revenues", Decimal(1), Decimal(2), True)
    both = (Answer(KEY, (), (matching,)),)*2
    assert score((tests[0], parse("Did revenue rise QoQ?")), both) == Overlap(2, 1, 2, 0)


def test_overlap_keeps_separate_baselines_and_challenges_checked_results_without_hidden_questions(
        tmp_path, portfolio, review, monkeypatch):
    other, _, _ = _shared(tmp_path, portfolio, review)
    calls = []
    monkeypatch.setattr(local, "_run_swift", lambda data: calls.append(json.loads(data)) or "B alternative")
    app = _ask(tmp_path, _A)
    for q in (_A, _B, _C, _D):
        if q != _A:
            _widget(app.text_input, "Question about filed quarters").input(q).run()
        _widget(app.button, "Follow this question privately").click().run()
        assert not app.exception
    saved = store.history(tmp_path)
    _widget(app.checkbox, "Where do my followed questions overlap?").check().run()
    _widget(app.multiselect, "Followed questions to compare").set_value([_A, _B, _C, _D]).run()
    title = "Overlapping business questions"
    assert [r[-3:] for r in _table(app, title)] == [["3", "2", "3"], ["2", "2", "2"],
                                                  ["0", "0", "3"], ["0", "0", "3"]]
    weights = "Stock weight across followed questions"
    assert _table(app, weights)[2] == ["At least 3", "FICT", "8.58%", "0.00%", "81.42%"]
    assert _table(app, weights)[3][-1] == "0.00%"
    assert len([b for b in app.get("link_button") if "Overlap 10-Q" in b.proto.label]) == 2
    assert [r[-1] for r in _table(app, "My separate comparison dates")] == ["Same evidence"]*4
    _widget(app.checkbox, "Challenge my explanation across these results").check().run()
    _widget(app.text_input, "Why might these results occur together?").input("Costs grew faster.").run()
    _widget(app.text_input, "Competing explanation").input("Mix changed.").run()
    assert not calls
    _widget(app.button, "Ask this Mac about overlapping results").click().run()
    assert len(calls) == 1 and len(calls[0]["passages"]) == 3
    assert str(calls).count("Revenue · Rose") == 1
    assert all(x not in str(calls) for x in ("FICT", "MOCK", _A, _B, "https://", "8.58%"))
    assert any("Question about observation B · used in B" in t.value for t in app.text)
    _widget(app.selectbox, "Trace overlapping results for").select("MOCK").run()
    portfolio[1][other]["filing_comparison_incomplete"] = True
    portfolio[1][KEY]["price_status"] = "stale"
    app.run()
    assert _table(app, title)[1][1:5] == ["Unknown"]*4
    assert all(r[-1] == "—" for r in _table(app, weights))
    assert not any("Question about observation" in t.value for t in app.text)
    _widget(app.button, _A).click().run()
    assert not _table(app, title) and _widget(app.text_input, "Question about filed quarters").value == _A
    assert not app.exception and len(calls) == 1 and store.history(tmp_path) == saved
