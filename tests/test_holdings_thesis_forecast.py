"""A thesis warning can occur inside a revenue range with a silent dollar rule."""
from dataclasses import replace
from decimal import Decimal
import json

from src import holdings_daily_session as session, holdings_intelligence, holdings_passage_review as local
from src.holdings_expectations import MatchedEstimate
from src.holdings_thesis_filings import FiledTest
from src.holdings_thesis_forecast import Comparison
from test_holdings_business_review import _table, _widget
from test_holdings_daily_session import _questions
from test_holdings_expectations import ENTRY
from test_holdings_post_earnings import review as review
from test_holdings_review_ui import _open, portfolio as portfolio
from test_holdings_shared_theses import _shared


def test_classification_keeps_rule_equality_and_negative_income_separate_from_direction():
    test = FiledTest("net income", False, Decimal("-5"), Decimal("-7"), (), "")
    entry = replace(ENTRY, usd="-5", low_usd="-8", high_usd="-5", review_when="Below", review_usd="-7")
    row = Comparison(test, MatchedEstimate(entry, test.after), "", "", "")
    assert (row.status, row.inside, row.rule) == ("Unexpected trigger", "Part", "Quiet")
    expected = replace(entry, usd="-6", high_usd="-6", review_usd="-6")
    warning = replace(row, estimate=MatchedEstimate(expected, test.after))
    assert (warning.status, warning.inside, warning.rule) == ("Anticipated", "All", "Flagged")
    flat = replace(row, estimate=MatchedEstimate(expected, test.before))
    assert flat.status == "Expected trigger absent"
    positive = replace(row, test=replace(test, expected_up=True))
    assert positive.status == "No trigger" and positive.inside == "None"


def test_daily_reconciles_only_matched_filings_and_opens_related_questions_after_explicit_model_request(
        tmp_path, portfolio, review, monkeypatch):
    key, first, second = _shared(tmp_path, portfolio, review)
    prior = first.read_bytes(), second.read_bytes()
    estimates = [replace(ENTRY, ticker=key[0], sec_cik=key[1], basis="Revenues", usd="190",
                         low_usd="100", high_usd="220", reason="Customer additions accelerated.",
                         alternative="A renewal arrived early.", review_when="Below", review_usd="100")]
    monkeypatch.setattr(holdings_intelligence, "overview_expectations", lambda *a: tuple(estimates))
    packets = []
    monkeypatch.setattr(local, "_run_swift", lambda payload: packets.append(json.loads(payload)) or "B timing")
    app = _open(tmp_path)
    app.button(key="hp-reading-start").click().run()
    _widget(app.checkbox, "Did my forecasts anticipate a thesis warning?").check().run()
    title = "Thesis conditions against locked expectations"
    assert _table(app, title) == [["MOCK", "2025-09-30", "Revenue", "YoY", "Unexpected trigger", "Part", "Quiet"]]
    assert len([b for b in app.get("link_button") if "MOCK · Check 10-Q" in b.label]) == 2
    assert any("quiet dollar rule · MOCK · 18.58%" in t.value for t in app.text)
    assert any("condition did not precede" in c.value for c in app.caption)
    _widget(app.checkbox, "Challenge my two locked explanations on this Mac").check().run()
    assert not packets
    _widget(app.button, "Ask this Mac which comparison to question").click().run()
    assert len(packets) == 1 and len(packets[0]["passages"]) == 2
    assert all(word not in str(packets) for word in ("MOCK", "18.58%", "Check quarterly margin", "Revenue declines"))
    assert any("Question about comparison B" in t.value for t in app.text)
    original = estimates[0]
    estimates[0] = replace(original, basis="SalesRevenueNet")
    app.run()
    assert not _table(app, title) and not any("Question about comparison B" in t.value for t in app.text)
    estimates[0] = replace(original, usd="200")
    app.run()
    assert _table(app, title) and not any("Question about comparison B" in t.value for t in app.text)
    _widget(app.button, "Review these questions for MOCK").click().run()
    assert _table(app, "Current reading plan") and len(_questions(app).options) >= 2
    assert all("MOCK" in s for s in _questions(app).options)
    app.button(key="hp-reading-clear").click().run()
    portfolio[1][key]["filing_comparison_incomplete"] = True
    app.run()
    assert not app.exception and not _table(app, title) and len(packets) == 1
    assert prior == (first.read_bytes(), second.read_bytes()) and not session.bookmarks(tmp_path)[0]
