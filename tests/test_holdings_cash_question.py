"""Cash after investment under exact direct quarterly comparisons."""
from dataclasses import replace
import json

from src import holdings_passage_review as local, holdings_question_history as store
from src.holdings_business_question import _cash_fact, parse
from src.holdings_expectations import _direct_quarter
from test_holdings_business_question import _ask
from test_holdings_business_review import _table, _widget
from test_holdings_explanation_search import _filed_pair, _NOW
from test_holdings_fundamentals import FICT
from test_holdings_post_earnings import review as review
from test_holdings_shared_theses import _shared

pytest_plugins = ("test_holdings_review_ui",)


def _cash_rows(facts, filings):
    sales = facts["Revenues"]["units"]["USD"]
    for field, values in (("NetCashProvidedByUsedInOperatingActivities", (18, 39, 36)),
                          ("PaymentsToAcquirePropertyPlantAndEquipment", (6, 26, 9))):
        rows = facts[field]["units"]["USD"]
        rows.extend(dict(sales[i], val=v) for i, v in zip((1, 2, -1), values, strict=True))


def test_cash_question_decomposes_divergence_follows_it_and_never_subtracts_cumulative_cash(
        tmp_path, portfolio, review, monkeypatch):
    _shared(tmp_path, portfolio, review, change=_cash_rows)
    calls = []
    monkeypatch.setattr(local, "_run_swift", lambda data: calls.append(json.loads(data)) or "A alternative")
    app = _ask(tmp_path, "Did operating margin rise while cash margin fell YoY?")
    table = "Question across holdings"
    assert _table(app, table)[:2] == [["FICT", "2025-09-30", "Fell", "—", "Unknown"],
                                    ["MOCK", "2025-09-30", "Rose", "Fell", "Matches"]]
    assert _table(app, "What changed cash margin?") == [["MOCK", "2025-09-30", "+10.00 pp", "−15.00 pp", "−5.00 pp"]]
    assert any("cover only operating margin" in w.value for w in app.caption)
    _widget(app.button, "Follow this question privately").click().run()
    name = "Did operating margin rise and cash margin fall YoY?"
    assert store.active(tmp_path)[0][name].results[1].status == "Matches"
    picker = _widget(app.multiselect, "Results to challenge on this Mac")
    assert picker.options == ["MOCK"]
    picker.select("MOCK").run()
    _widget(app.text_input, "My explanation for these results").input("Collection weakened.").run()
    _widget(app.text_input, "Competing explanation").input("Spending rose.").run()
    assert not calls
    _widget(app.button, "Ask this Mac which result to question").click().run()
    text = calls[0]["passages"][0]["text"]
    assert "Cash margin after PP&E · Fell · 15.0000% → 10.0000%" in text
    assert "PP&E spending / sales · 5.0000% → 20.0000%" in text
    assert all(s not in str(calls) for s in ("MOCK", "FICT", "18.58%", "https://", "Did operating"))
    _widget(app.text_input, "Question about filed quarters").input("Did cash margin fall QoQ?").run()
    assert _table(app, table)[1][-2:] == ["Flat", "Counterexample"]
    assert not any("active thesis conditions" in w.label or "explanations I kept" in w.label for w in app.checkbox)
    assert not app.exception


def test_cash_margin_uses_the_same_direct_components_and_ignores_disputed_cash(portfolio, review):
    assert parse("Did cash flow rise YoY?") is None and parse("Did free cash margin rise YoY?") is None
    saved, checked = _filed_pair(portfolio, review, _cash_rows)
    left, right = [_direct_quarter(FICT, saved, checked, _NOW, day)[0] for day in ("2025-06-30", "2025-09-30")]
    assert _cash_fact(left, right, True).direction == "Flat"
    for field in ("cash_from_operations", "capital_expenditures", "Revenues"):
        assert _cash_fact(replace(left, conflicts=frozenset({field})), right, True) is None
    assert _cash_fact(left, replace(right, figures={}), False) is None
