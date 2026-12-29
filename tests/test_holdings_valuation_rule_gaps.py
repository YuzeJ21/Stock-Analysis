"""Synthetic alternative outcomes through exact cash flow and two EPS boundaries."""
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

from streamlit.testing.v1 import AppTest

from src import holdings_expectations as forecasts, holdings_portfolio_tests as journal
from src.holdings_common_sales import reconcile
from src.holdings_explanation_ranges import Predictions
from src.holdings_valuation_rule_gaps import outcomes
from test_holdings_business_review import _table, _widget
from test_holdings_common_sales import _panel, _plan, pair as pair, sales_pair as sales_pair
from test_holdings_dcf_progress import _sample
from test_holdings_prediction_alignment import _plan as investigation


def _data(sales_pair):
    company, history, context = _sample(sales_pair)
    plan = _plan(company, history)
    updated = ((Decimal(15), Decimal(4), 0), (Decimal(20), Decimal(3), 0))
    change = replace(plan, plan=replace(plan.plan, high=20.), updated=updated)
    path, issue = reconcile(company, history, change, context, {}, "r")
    assert path and not issue
    entry = forecasts.Expectation(*company.key, "2026-10-01", "2026-12-31", "Revenues", "45",
                                  "2026-10-02T13:00:00Z", low_usd="39", high_usd="50",
                                  review_when="Below", review_usd="10")
    return company, history, context, change, path, entry


def test_unflagged_alternative_is_partitioned_on_all_thresholds_and_ties(sales_pair):
    *_, path, entry = _data(sales_pair)
    pair = Predictions("Revenues", "70", "90", "5", "75")
    result = list(outcomes(path, pair, entry, Decimal(0)))
    assert ([(r.span.low, r.span.high, r.span.left, r.span.right) for r in result] == [
            (10, 15, True, False), (15, Decimal("28.20"), True, False),
            (Decimal("28.20"), 65, True, False), (65, 70, True, False)])
    assert [r.gaps for r in result] == [3, 2, 1, 0]
    assert [r.within for r in result] == [False, False, True, False]
    exact = replace(entry, review_when="Above", review_usd="65")
    rows = list(outcomes(path, pair, exact, Decimal(0)))
    assert rows[-1].span.low == rows[-1].span.high == 65 and not rows[-1].gaps
    # A target at an excluded endpoint is unreachable.
    up_to = list(outcomes(path, replace(pair, low="65"), entry, Decimal(0)))
    assert up_to[-1].gaps == 1
    assert max(r.gaps for r in outcomes(path, pair, entry, Decimal(5))) == 2


def test_exposure_counts_each_holding_once_and_preserves_missing_estimate_weight(sales_pair, tmp_path, monkeypatch):
    company, history, context, change, _, entry = _data(sales_pair)
    key, other = company.key, ("OTHER", "0000004934")
    predictions = Predictions("Revenues", "70", "90", "5", "75")
    first = replace(investigation(key, entry.start, entry.end, datetime(2026, 9, 28, tzinfo=timezone.utc)),
                    predictions=(predictions,))
    later = replace(first, event="Sales fell.", saved_at="2026-10-05T13:00:00Z")
    plans, latest = journal._index((first, later))
    locks = [entry]
    monkeypatch.setattr(forecasts, "expectations", lambda root: (tuple(locks), None))
    monkeypatch.setattr(journal, "load_tests", lambda *a: (plans, latest, None))
    app = AppTest.from_function(_panel)
    app.session_state.data = dict(companies={key: company, other: None}, available={key: (change,)},
                                  issues={other: "No plan"}, values={key[0]: Decimal(30), other[0]: Decimal(70)},
                                  history={key: history}, context=context, root=tmp_path,
                                  profile=SimpleNamespace(revision="r"), review_sources=None)
    app.run()
    _widget(app.checkbox, "Which alternative sales outcomes could miss valuation targets without review?").check().run()
    summary = "Valuation exposure outside review rules"
    detail = f"{key[0]} · Valuation gaps without review"
    assert _table(app, summary)[0] == ["All three can miss", key[0], "30.00%"]
    assert _table(app, summary)[-1] == ["Unknown", "OTHER", "70.00%"]
    rows = _table(app, detail)
    assert len(rows) == 8 and rows[0][-3:] == ["Miss"] * 3 and rows[3][-3:] == ["Met"] * 3
    assert any("At or after lock" in t.value for t in app.text)
    locks[0] = replace(entry, review_usd="70")
    app.run()
    assert not _table(app, detail) and _table(app, summary)[3][-1] == "30.00%"
    locks.clear()
    app.run()
    assert _table(app, summary)[-1][-1] == "100.00%" and _table(app, "One sales path for both models")
