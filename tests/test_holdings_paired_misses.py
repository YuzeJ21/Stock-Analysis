"""Compare two verified quarters without copying a model response into a decision."""
from dataclasses import replace
from decimal import Decimal
from fractions import Fraction
import json
from types import SimpleNamespace

from src import holdings_expectations as forecasts, holdings_passage_review as local, holdings_portfolio_tests as journal
from src.holdings_paired_misses import Report, classify
from test_holdings_business_review import _table, _widget
from test_holdings_expectations import ENTRY
from test_holdings_review_ui import _NOW, _open, portfolio as portfolio
from test_holdings_shared_confidence import _shared


def test_band_swap_uses_absolute_loss_basis_and_keeps_boundary_ties():
    row = replace(ENTRY, usd="-10", low_usd="-17", high_usd="0")
    test = SimpleNamespace(before=Decimal(-3), after=Decimal(-17))
    result = Report(row, SimpleNamespace(test=test), _NOW)
    assert result.limits == (Fraction(-7, 3), Fraction(-7, 3), Fraction(10, 3))
    assert classify(Fraction(10, 3), result.limits) == "Inside"
    assert classify(Fraction(-7, 3) - Fraction(1, 10**35), result.limits) == "Below"
    test.before = Decimal(0)
    assert result.limits is None


def test_rule_review_routes_to_the_missed_company_and_withholds_a_stale_question(tmp_path, portfolio, monkeypatch):
    _, ids = _shared(tmp_path, portfolio, monkeypatch)
    calls = []
    monkeypatch.setattr(local, "_run_swift", lambda data: calls.append(json.loads(data)) or "B timing")
    before = forecasts.expectations(tmp_path)
    app = _open(tmp_path)
    _widget(app.button, "Review FICT portfolio test · 2025-11-06 ET").click().run()
    _widget(app.checkbox, "Which forecast rules caught the filed results?").check().run()
    _widget(app.checkbox, "Compare a missed range with another holding").check().run()
    title = "Would the other forecast band change the result?"
    assert [r[-2:] for r in _table(app, title)] == [["Above", "Inside"], ["Inside", "Above"]]
    assert not calls
    _widget(app.button, "Ask this Mac which filing challenges my forecast").click().run()
    assert len(calls) == 1 and list(calls[0]) == ["assumption", "alternative", "passages"]
    assert [r["date"] for r in calls[0]["passages"]] == ["2025-11-03"]*2
    assert all(s not in str(calls) for s in ("FICT", "MOCK", "http", "Supplier", "Confidence", "Check both orders"))
    assert any("Question about B · FICT" in t.value for t in app.text)
    _widget(app.button, "Review my MOCK judgment below").click().run()
    assert _widget(app.selectbox, "Review one company test").value == "MOCK"
    assert _widget(app.text_input, "What should the next MOCK estimate take into account?").value == ""
    portfolio[1][ids[0]]["filing_comparison_incomplete"] = True
    app.run()
    assert not _table(app, title) and not any("Question about B" in t.value for t in app.text)
    assert len(calls) == 1 and forecasts.expectations(tmp_path) == before
    from src.holdings_profile import load_position_profile
    profile = load_position_profile("local", portfolio[0], project_root=tmp_path)
    assert journal.load_tests(tmp_path, profile, _NOW)[1] == {}
