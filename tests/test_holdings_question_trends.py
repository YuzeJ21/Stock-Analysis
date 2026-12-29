"""Business patterns are sequences of checked comparisons, never just a count of matching filings."""
from src.holdings_profile import load_position_profile
from test_holdings_business_question import _ask
from test_holdings_business_review import _widget, _table
from test_holdings_explanation_search import _filed_pair
from test_holdings_post_earnings import review as review
from test_holdings_shared_theses import _shared

pytest_plugins = ("test_holdings_review_ui",)


def test_pattern_history_explains_a_reversal_and_a_different_yearly_answer(tmp_path, portfolio, review):
    def reversed_direction(facts, filings):
        facts["Revenues"]["units"]["USD"][1]["val"] = 145

    other, _, _ = _shared(tmp_path, portfolio, review, change=reversed_direction)
    # First holding rose twice sequentially, yet sales fell from a stronger year-ago quarter.
    _filed_pair(portfolio, review, lambda facts, _: facts["Revenues"]["units"]["USD"][-1].update(val=160))
    original = load_position_profile("local", portfolio[0], project_root=tmp_path)
    app = _ask(tmp_path, "Did revenue rise QoQ?")
    _widget(app.checkbox, "Did this pattern repeat or depend on the comparison period?").check().run()
    title = "Business pattern history"
    assert _table(app, title)[:2] == [
        ["FICT", "Matches", "2", "Repeated", "No direction changed", "Counterexample"],
        ["MOCK", "Counterexample", "0", "Match ended", "Revenue · Rose → Fell", "Counterexample"]]
    assert _table(app, "Stock weight by pattern history") == [
        ["Repeated", "FICT", "8.58%"], ["Match ended", "MOCK", "18.58%"], ["Unknown", "SAMP, TEST", "72.84%"]]
    assert [r[:3] for r in _table(app, "Filed comparisons for FICT")] == [
        ["QoQ", "2025-06-30", "2025-09-30"], ["QoQ", "2025-03-31", "2025-06-30"],
        ["YoY", "2024-09-30", "2025-09-30"]]
    assert len([b for b in app.get("link_button") if "Trend 10-Q" in b.proto.label]) == 4
    _widget(app.selectbox, "Trace a business pattern").select("MOCK").run()
    assert _table(app, "Filed comparisons for MOCK")[0][-1] == "Counterexample"
    portfolio[1][other]["filing_comparison_incomplete"] = True
    app.run()
    assert not _table(app, "Filed comparisons for MOCK")
    assert load_position_profile("local", portfolio[0], project_root=tmp_path) == original


def test_no_missing_year_or_quarter_is_filled_and_one_window_can_stand_alone(tmp_path, portfolio, review):
    def remove_q2(facts, filings):
        filings[:] = [r for r in filings if r["reportDate"] != "2025-06-30"]

    _shared(tmp_path, portfolio, review, change=remove_q2)
    app = _ask(tmp_path, "Did revenue rise YoY?")
    label = "Did this pattern repeat or depend on the comparison period?"
    _widget(app.checkbox, label).check().run()
    title = "Business pattern history"
    assert _table(app, title)[:2] == [
        ["FICT", "Matches", "1", "Only one comparison", "—", "Matches"],
        ["MOCK", "Counterexample", "0", "Only one comparison", "—", "Unknown"]]
    _widget(app.selectbox, "Trace a business pattern").select("MOCK").run()
    assert any("No adjacent" in row.value for row in app.caption)
    assert len(_table(app, "Filed comparisons for MOCK")) == 1
    _widget(app.text_input, "Question about filed quarters").input("Did revenue fall QoQ?").run()
    _widget(app.checkbox, label).check().run()
    assert _table(app, title)[1] == ["MOCK", "Unknown", "—", "Unknown", "—", "Matches"]
