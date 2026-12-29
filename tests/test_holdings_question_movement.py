"""A stable number of matching tests can hide a change of the underlying drivers."""
from src import holdings_question_history as store
from test_holdings_business_question import _ask
from test_holdings_business_review import _table, _widget
from test_holdings_fundamentals import KEY
from test_holdings_post_earnings import review as review
from test_holdings_shared_theses import _shared

pytest_plugins = ("test_holdings_review_ui",)


def test_question_overlap_tracks_replaced_drivers_exits_and_unknown_weight(tmp_path, portfolio, review):
    def reversal(facts, filings):
        facts["Revenues"]["units"]["USD"][1]["val"] = 145

    other, _, _ = _shared(tmp_path, portfolio, review, change=reversal)
    selected = ["Did revenue rise QoQ?", "Did net income rise QoQ?", "Did revenue fall QoQ?",
                "Did net income rise and revenue rise QoQ?"]
    app = _ask(tmp_path, selected[0])
    for q in selected:
        _widget(app.text_input, "Question about filed quarters").input(q).run()
        _widget(app.button, "Follow this question privately").click().run()
    saved = store.history(tmp_path)
    _widget(app.checkbox, "Where do my followed questions overlap?").check().run()
    pick = "Followed questions to compare"
    _widget(app.multiselect, pick).set_value(selected).run()
    enable = "Which holdings entered or left the overlap?"
    _widget(app.checkbox, enable).check().run()
    title = "Overlap between adjacent quarters"
    assert _table(app, title)[:2] == [
        ["FICT", "2025-06-30", "A + B", "2025-09-30", "A + B", "Repeated group"],
        ["MOCK", "2025-06-30", "A + B", "2025-09-30", "B + C", "Different group"]]
    assert _widget(app.selectbox, "Minimum matches without reusing a measure").options == ["1", "2"]
    weights = "Current stock weight by overlap change"
    assert _table(app, weights)[3] == ["Different group", "MOCK", "18.58%"]
    assert _table(app, weights)[-1] == ["Unknown", "SAMP, TEST", "72.84%"]
    _widget(app.selectbox, "Explain the overlap change for").select("MOCK").run()
    assert _table(app, "Directions behind the overlap change")[0][-1] == "Revenue · Rose → Fell"
    assert len([b for b in app.get("link_button") if "Overlap history" in b.proto.label]) == 3
    _widget(app.multiselect, pick).set_value(selected[:2]).run()
    _widget(app.checkbox, enable).check().run()
    assert _table(app, weights)[1] == ["Left", "MOCK", "18.58%"]
    assert any("27.16% → 8.58%" in w.value for w in app.text)
    portfolio[1][KEY]["price_status"] = "stale"
    app.run()
    assert not _table(app, weights) and _table(app, title)[1][-1] == "Left"
    portfolio[1][other]["filing_comparison_incomplete"] = True
    app.run()
    assert _table(app, title)[1][-1] == "Unknown"
    assert store.history(tmp_path) == saved
