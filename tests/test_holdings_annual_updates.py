"""An update-only benchmark never uses later forecasts or compares different accounting bases."""
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from src import holdings_annual_updates as updates
from src.holdings_annual_learning import Estimate, trajectory
from src.holdings_dcf_outcomes import review
from src.holdings_valuation import valuation_row
from test_holdings_annual_learning import _change
from test_holdings_business_review import _table
from test_holdings_dcf_outcomes import _case
from test_holdings_dcf_surprises import _example
from test_holdings_sales_progress import pair as pair, sales_pair as sales_pair


def _fixture(sales_pair, monkeypatch):
    company, old, latest, entries, context, saves = _example(sales_pair)
    reports = {day: q for day, q, _ in company.reports}
    monkeypatch.setattr(updates.forecasts, "_direct_quarter", lambda *args: (reports.get(args[-1]), ""))
    monkeypatch.setattr(updates.forecasts, "expectations", lambda _: (entries, None))
    item = SimpleNamespace(old=dict(period_end="2025-12-31"), current=dict(period_end="2026-12-31"),
                           progress=SimpleNamespace(current_usd=Decimal(159), definition=("us-gaap", "Revenues")))
    a = Estimate(old.saved, 0, 0, Decimal(150), Decimal(".2"))
    b = Estimate(latest.saved, .1, .088, Decimal("163.20"), Decimal(".2"))
    now = datetime(2027, 2, 10, tzinfo=timezone.utc)
    return (context["issuers"][company.key], item, a, b, saves, latest.inventory, now, entries), reports


def test_revision_helps_overall_but_loses_to_replacing_only_new_quarterly_results(sales_pair, monkeypatch):
    args, _ = _fixture(sales_pair, monkeypatch)
    result = updates.replay(*args)
    assert result.already_public == 45 and result.surprise == 8 and result.updated == 158
    assert result.adjustment == Decimal("5.20") and result.saved == Decimal("-3.20")
    for value in (replace(args[-1][0], saved_at=args[2].saved), replace(args[-1][0], basis="SalesRevenueNet")):
        with pytest.raises(ValueError, match="matching"):
            updates.replay(*args[:-1], (value, args[-1][1]))
    with pytest.raises(ValueError, match="order"):
        first = replace(args[2], saved=result.observations[0][0].accepted_at.isoformat())
        updates.replay(*args[:2], first, *args[3:])


def _panel():
    import streamlit as st
    from src.holdings_annual_updates import render
    issuer, item, a, b, saves, inv, now, _ = st.session_state.args
    render(st, issuer, item, (a, b), st.session_state.root, now, saves, inv, "test")


def test_each_intervening_filing_remains_traceable_and_missing_quarter_withholds_credit(
        tmp_path, sales_pair, monkeypatch):
    args, reports = _fixture(sales_pair, monkeypatch)
    app = AppTest.from_function(_panel)
    app.session_state.root, app.session_state.args = tmp_path, args
    app.run()
    title = "What did changing the rest of the year add?"
    rows = _table(app, title)
    assert rows[1][1:] == ["$158.00", "$1.00", "+$8.00"]
    assert rows[2][1:] == ["$163.20", "$4.20", "−$3.20"]
    assert len(app.get("link_button")) == 2
    reports.pop("2026-06-30")
    app.run()
    assert not _table(app, title) and not app.get("link_button")


def test_an_earlier_model_with_a_different_acceptance_instant_cannot_enter_the_score(sales_pair):
    issuer, saves, inventory, check, status, now = _case(sales_pair)
    saves.append(_change(sales_pair, .2))
    result, issue = review(issuer, saves, inventory, check, status, now)
    assert not issue
    candidates = [(datetime.fromisoformat(s["saved_at"]), s, valuation_row(issuer, s, profile_key="local",
                   today=now.date())) for s in saves[1:]]
    annual = candidates[0][2]["annual"]
    assert len(trajectory(candidates, annual, result, inventory)) == 2
    first = saves[1]["context"]["filing_inventory"]["periods"]["annual"][0]
    first["accepted_at"] = "2025-02-03T14:00:00Z"
    assert not trajectory(candidates, annual, result, inventory)
