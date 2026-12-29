"""Test a complete fiscal tail and optional local question with synthetic direct quarters."""
from dataclasses import replace
from decimal import Decimal
import json

import pytest

from src import holdings_expectations as forecasts, holdings_passage_review as local
from src.holdings_dcf_progress import progress
from src.holdings_sales_coverage import coverage
from test_holdings_business_review import _table, _widget
from test_holdings_dcf_progress import _open, _sample
from test_holdings_sales_progress import pair as pair, sales_pair as sales_pair


def _drafts(data):
    key = data[0].key
    first = forecasts.Expectation(*key, "2026-07-01", "2026-09-30", "Revenues", "33", "2026-07-18T12:00:00Z",
                                  reason="Renewals slipped.", alternative="Volume fell.",
                                  low_usd="30", high_usd="36", review_when="Below", review_usd="32")
    last = forecasts.Expectation(*key, "2026-10-01", "2026-12-31", "Revenues", "35", "2026-10-12T12:00:00Z",
                                 low_usd="31", high_usd="38", review_when="Below", review_usd="34")
    return first, last


def test_exact_bounds_minimum_number_of_beats_and_quiet_miss(sales_pair):
    data = _sample(sales_pair, count=2)
    model, _ = progress(*data, {}, "v1")
    first, last = _drafts(data)

    def check(rows, value="163.20"):
        return coverage(model.year, rows, Decimal(value), data[2]["now"])

    result = check((last, first))
    assert result.highs == 74 and result.points == 68 and result.lows == 61
    assert result.quiet == 66 and result.finding == "At least 2 quarters must beat estimates"
    assert check((first, last), "164.00").finding == result.finding
    assert check((first, last), "164.01").finding == "Even all upper bounds fall short"
    assert "One quarter" in check((first, last), "161").finding
    assert check((first, replace(last, review_when="Above", review_usd="30"))).quiet is None
    assert check((first, replace(last, low_usd="", high_usd=""))).highs is None
    assert check((first, last, replace(first, ticker="OTHER"))).points == 68
    for broken in ((first,), (first, first, last), (first, replace(last, basis="SalesRevenueNet")),
                   (replace(first, low_usd="-1"), last), (first, replace(last, start="2026-10-02"))):
        with pytest.raises(ValueError):
            check(broken)


def test_dcf_forecast_coverage_and_owner_controlled_question_never_include_private_model_inputs(
        sales_pair, tmp_path, monkeypatch):
    data = _sample(sales_pair, count=2)
    entries = _drafts(data)
    calls = []
    monkeypatch.setattr(forecasts, "expectations", lambda root: (entries, None))
    monkeypatch.setattr(local, "_run_swift", lambda payload: calls.append(json.loads(payload)) or "B timing")
    app = _open(data, tmp_path)
    _widget(app.checkbox, "Can all my remaining forecasts support this annual target?").check().run()
    assert [r[-2:] for r in _table(app, "Which quarter could close the gap?")] == [
        ["$38.20", "Above my high"], ["$40.20", "Above my high"]]
    assert [r[1] for r in _table(app, "DCF using all remaining estimates")] == ["$151.00", "$158.00", "$164.00"]
    assert any("Largest annual miss without a sales trigger · $7.20" in w.value for w in app.text)
    _widget(app.checkbox, "Challenge the reasoning behind a remaining quarter").check().run()
    assert _widget(app.text_input, "My explanation for the remaining sales").value == entries[0].reason
    assert not calls
    _widget(app.button, "Ask this Mac which filing challenges my reasoning").click().run()
    assert any("Question about 2026-06-30" in w.value for w in app.text)
    assert calls == [dict(assumption="Renewals slipped.", alternative="Volume fell.", passages=[
        dict(id="A", date="2026-04-30", text="Reported sales for 2026-01-01 to 2026-03-31 were $45.00 under Revenues."),
        dict(id="B", date="2026-07-30", text="Reported sales for 2026-04-01 to 2026-06-30 were $45.00 under Revenues.")])]
    _widget(app.selectbox, "Forecast to challenge").select(entries[1].end).run()
    assert not any("Question about" in w.value for w in app.text) and len(calls) == 1
    entries = (replace(entries[0], saved_at=data[0].latest.accepted_at.isoformat()), entries[1])
    app.run()
    _widget(app.checkbox, "Challenge the reasoning behind a remaining quarter").check().run()
    assert any("Same timestamp · order unknown" in w.value for w in app.text)
    entries = entries[:1]
    app.run()
    assert not _table(app, "Which quarter could close the gap?") and any(
        "Need consecutive personal" in c.value for c in app.caption)
