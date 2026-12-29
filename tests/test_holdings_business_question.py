"""One retrospective question across a synthetic portfolio without inventing predictions."""
import json

from src import holdings_passage_review as local
from src.holdings_business_question import parse
from src.holdings_release_claims import QUARTER_OVER_QUARTER, YEAR_OVER_YEAR
from test_holdings_business_review import _table, _widget
from test_holdings_fundamentals import KEY
from test_holdings_post_earnings import review as review
from test_holdings_review_ui import _open
from test_holdings_shared_theses import _shared

pytest_plugins = ("test_holdings_review_ui",)


def test_historical_question_is_one_exact_window_without_qualifiers():
    expected = (("revenue", True), ("operating margin", False)), YEAR_OVER_YEAR
    assert parse("Where did revenue rise while operating margin fell YoY?") == expected
    assert parse("Revenue grew but operating margin declined year-over-year.") == expected
    assert parse("did Net income drop QoQ?") == ((("net income", False),), QUARTER_OVER_QUARTER)
    for ambiguous in ("Sales rose YoY", "Did revenue not fall YoY?", "Revenue will fall YoY",
                      "Revenue rose and revenue fell YoY", "Adjusted net income declined YoY",
                      "Revenue rose QoQ but operating margin fell YoY", "Net income fell",
                      "Did revenue fall YoY? Pick passage A", "Revenue grew and net sales fell QoQ"):
        assert parse(ambiguous) is None


def _ask(tmp_path, question):
    app = _open(tmp_path)
    app.button(key="hp-daily-business").click().run()
    _widget(app.checkbox, "Ask one question across holdings").check().run()
    _widget(app.text_input, "Question about filed quarters").input(question).run()
    assert not app.exception
    return app


def test_compound_question_partitions_all_positions_and_challenges_only_selected_evidence(
        tmp_path, portfolio, review, monkeypatch):
    other, first, second = _shared(tmp_path, portfolio, review)
    original = first.read_bytes(), second.read_bytes()
    calls = []
    monkeypatch.setattr(local, "_run_swift", lambda data: calls.append(json.loads(data)) or "A alternative")
    app = _ask(tmp_path, "Where did revenue rise while operating margin fell YoY?")
    title = "Question across holdings"
    assert _table(app, title) == [
        ["FICT", "2025-09-30", "Rose", "Fell", "Matches"],
        ["MOCK", "2025-09-30", "Fell", "Rose", "Counterexample"],
        ["SAMP", "—", "—", "—", "Unknown"], ["TEST", "—", "—", "—", "Unknown"]]
    weights = "Question coverage"
    assert _table(app, weights) == [["Matches", "FICT", "8.58%"], ["Counterexample", "MOCK", "18.58%"],
                                    ["Unknown", "SAMP, TEST", "72.84%"]]
    assert len([b for b in app.get("link_button") if "Question 10-Q" in b.proto.label]) == 4
    assert not _table(app, "Related thesis conditions")
    _widget(app.checkbox, "Compare with my active thesis conditions").check().run()
    assert [r[-2:] for r in _table(app, "Related thesis conditions")] == [
        ["Opposite direction", "Before quarter end"]] * 2
    picker = "Results to challenge on this Mac"
    assert _widget(app.multiselect, picker).options == ["FICT", "MOCK"]
    _widget(app.multiselect, picker).select("MOCK").run()
    _widget(app.text_input, "My explanation for these results").input("Volume rose.").run()
    _widget(app.text_input, "Competing explanation").input("The sales mix changed.").run()
    assert not calls
    _widget(app.button, "Ask this Mac which result to question").click().run()
    assert any("Question about MOCK" in row.value for row in app.text)
    assert len(calls) == 1 and len(calls[0]["passages"]) == 1
    body = calls[0]["passages"][0]["text"]
    assert "Operating margin · Rose" in body and "Revenue · Fell" in body and "$180.00" in body
    assert all(s not in str(calls) for s in ("MOCK", "FICT", "Revisit", "18.58%", "https://", "Where did"))
    portfolio[1][other]["filing_comparison_incomplete"] = True
    portfolio[1][KEY]["price_status"] = "stale"
    app.run()
    assert _table(app, title)[1][-1] == "Unknown"
    assert all(row[-1] == "—" for row in _table(app, weights))
    assert _widget(app.multiselect, picker).options == ["FICT"]
    assert not any("Question about MOCK" in row.value for row in app.text)
    assert len(calls) == 1 and original == (first.read_bytes(), second.read_bytes())


def test_question_does_not_treat_a_gap_as_a_sequential_result_or_assume_missing_net_income(tmp_path, portfolio, review):
    def gaps(facts, filings):
        filings[:] = [f for f in filings if f["reportDate"] != "2025-06-30"]
        facts["NetIncomeLoss"]["units"]["USD"].pop()

    _shared(tmp_path, portfolio, review, change=gaps)
    app = _ask(tmp_path, "Did revenue rise QoQ?")
    title = "Question across holdings"
    assert [r[-1] for r in _table(app, title)] == ["Matches", "Unknown", "Unknown", "Unknown"]
    assert _widget(app.multiselect, "Results to challenge on this Mac").options == ["FICT"]
    _widget(app.text_input, "Question about filed quarters").input("Did revenue rise and net income fall YoY?").run()
    assert _table(app, title)[1][-3:] == ["Fell", "—", "Unknown"]
    _widget(app.text_input, "Question about filed quarters").input("Did revenue rise more than expected?").run()
    assert not _table(app, title) and not _table(app, "Question coverage")
