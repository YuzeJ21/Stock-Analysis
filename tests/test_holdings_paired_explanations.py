"""Paired, precommitted ranges from fictional filings. The owner keeps both individual judgments."""
from dataclasses import replace
from datetime import date
import json

import pytest

from src import holdings_passage_review as local, holdings_portfolio_tests as journal
from src.holdings_explanation_ranges import Predictions
from src.holdings_paired_explanations import joint
from test_holdings_business_review import _table, _widget
from test_holdings_expectations import BEFORE, ENTRY
from test_holdings_fundamentals import _context
from test_holdings_review_ui import _NOW, _open, portfolio as portfolio
from test_holdings_watchlist_fit import _linked_quarters, _research, _shared_filing_setup


def test_split_results_are_distinct_from_ambiguous_missing_and_outside_predictions():
    assert joint(("Both", "Original only")).startswith("Only the original")
    assert joint(("Alternative only", "Both")).startswith("Only the alternative")
    assert joint(("Both", "Both")).startswith("Both explanations")
    assert joint(("Original only", "Alternative only")).startswith("The companies point")
    assert joint(("Original only", "Neither")).startswith("At least one")
    assert joint(("Neither", "Unknown · definition changed")) is None


def test_paired_review_requires_both_filings_and_keeps_retest_separate_from_owner_judgments(
        tmp_path, portfolio, monkeypatch):
    profile, _, first, records, stamp = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    second = profile.positions[1].identity
    links = tuple(journal.Link(*k, "Private role", "Revenue falls YoY.", ENTRY.start, ENTRY.end)
                  for k in (first, second))
    bands = (Predictions("Revenues", "125", "140", "100", "110"), Predictions("Revenues", "100", "110", "120", "140"))
    plan = journal.RangeInvestigation("Volume expanded.", "Shipments moved forward.", links, "2025-11-05",
                                      "a"*64, BEFORE.isoformat(), ("Private note.", "Earlier reading."), bands)
    monkeypatch.setattr(journal, "_now", lambda: BEFORE)
    journal._append(tmp_path, profile.revision, None, lambda fd, now: (plan, plan))
    monkeypatch.setattr(journal, "_now", lambda: _NOW)
    saved = {k: [r[0]] for k, r in records.items()}
    monkeypatch.setattr(journal, "list_research_contexts", lambda ticker, sec_cik, **kw: saved[ticker, sec_cik])
    calls = []
    monkeypatch.setattr(local, "_run_swift", lambda raw: calls.append(json.loads(raw)) or "B mix")
    app = _open(tmp_path)
    _widget(app.button, "Review FICT portfolio test · 2025-11-05 ET").click().run()
    assert any("Neither fits both" in t.value for t in app.text)
    assert [r[-1] for r in _table(app, "Competing explanations")] == ["Original only", "Alternative only"]
    _widget(app.checkbox, "Challenge these predictions together").check().run()
    assert not calls
    _widget(app.button, "Ask this Mac which prediction to question").click().run()
    packet, = calls
    assert packet["assumption"] == plan.event and packet["alternative"] == plan.question
    assert len(packet["passages"]) == 2 and all(p["date"] == "2025-11-03" for p in packet["passages"])
    assert all(word not in str(packet) for word in ("Private", "FICT", "MOCK", "https"))
    assert any("Question for B" in t.value for t in app.text) and _widget(app.radio, "My judgment").value is None
    _widget(app.checkbox, "Retest both explanations in a future quarter").check().run()
    _widget(app.date_input, "Retest quarter starts").set_value(date(2027, 1, 1))
    _widget(app.date_input, "Retest quarter ends").set_value(date(2027, 3, 31)).run()
    for name in ("FICT", "MOCK"):
        for field, value in (("Original low", "135"), ("Original high", "155"),
                             ("Alternative low", "120"), ("Alternative high", "130")):
            _widget(app.text_input, f"{name} · {field}").input(value)
    app.run()
    _widget(app.date_input, "Review paired retest on (ET)").set_value(date(2027, 5, 7)).run()
    consent = "I checked both filings and the new ranges"
    _widget(app.checkbox, consent).check().run()
    _widget(app.text_input, "MOCK · Original high").input("160").run()
    assert _widget(app.button, "Save paired retest").disabled
    _widget(app.checkbox, consent).check().run()
    saved[second] = [records[first][0]]
    _widget(app.button, "Save paired retest").click().run()
    assert not app.exception and len(journal.load_tests(tmp_path, profile, _NOW)[0]) == 1
    saved[second] = [records[second][0]]
    _widget(app.button, "Save paired retest").click().run()
    plans, judgments, _ = journal.load_tests(tmp_path, profile, _NOW)
    assert not app.exception and not judgments and len(plans) == 2
    parent, child = plans.values()
    assert parent == plan and isinstance(child, journal.RangeRetest) and child.source == journal.reference(parent)
    assert child.predictions[1].high == "160" and child.event == parent.event and child.question == parent.question
    assert all(row[-1].startswith("Unknown") for row in _table(app, "Competing explanations"))
    assert any("Previous quarter tested" in t.value and "Neither fits both" in t.value for t in app.text)
    with pytest.raises(ValueError):
        journal._index([plan, replace(child, question="A different alternative.")])
    with pytest.raises(ValueError):
        journal._index([plan, replace(child, links=child.links[::-1])])

    def corrected(facts, filings):
        _linked_quarters(facts, filings)
        facts["Revenues"]["units"]["USD"][2]["val"] = 131

    records[second] = _research(second, _context(corrected), stamp)
    app.run()
    assert any("Earlier evidence changed" in w.value for w in app.warning)
    _widget(app.button, "Open previous paired test").click().run()
    assert not app.exception and not any("Question for B" in t.value for t in app.text)
    assert len(calls) == 1 and journal.load_tests(tmp_path, profile, _NOW)[0] == plans
