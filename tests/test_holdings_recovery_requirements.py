"""Trace a joint DCF shock back to direct synthetic quarters and owner review thresholds."""
from dataclasses import replace
from decimal import Decimal

import pytest
from streamlit.testing.v1 import AppTest

from src import holdings_business_review, holdings_expectations, holdings_guidance
from src.holdings_dcf_progress import verified_dcf
from src.holdings_dcf_rates import stress
from src.holdings_dcf_recovery import recovery
from src.holdings_profile import Position, PositionProfile
from src.holdings_recovery_requirements import threshold
from test_holdings_business_review import _table, _widget
from test_holdings_dcf_progress import _sample, pair as pair, sales_pair as sales_pair
from test_holdings_dcf_rates import _panel


def test_reverse_annual_sales_preserves_break_even_and_rejects_unmatched_cash_flows(sales_pair):
    company, saves, context = _sample(sales_pair)
    case, issue = verified_dcf(company.key, saves, context, {}, "sheet")
    assert not issue
    none = stress(case, 0, 0)
    steps = recovery(case, none, 20, 5)
    year = threshold(case, none, steps[0], 20)
    assert year.planned == Decimal("163.20")
    assert year.stressed == year.needed == Decimal("130.56")
    assert threshold(case, none, steps[-1], 20).needed > year.needed
    rates = stress(case, 250, 150)
    series = recovery(case, rates, 10, 2.5)
    for step in series:
        result = threshold(case, rates, step, 10)
        assert result.needed > result.planned
        assert float(result.value(result.needed)) == pytest.approx(rates.original)
        assert float(result.value(result.stressed)) == pytest.approx(step.cap_ev)
    with pytest.raises(ValueError):
        threshold(case, rates, replace(series[-1], cap_ev=1), 10)


def test_recovery_from_rates_through_owner_ranges_and_changed_direct_quarter(tmp_path, sales_pair, monkeypatch):
    company, saves, context = _sample(sales_pair)
    key = company.key
    profile = PositionProfile((Position(*key, 1.),), "2026-10-01", True, (), "sheet")
    app = AppTest.from_function(_panel, default_timeout=15)
    data = dict(context, issuers=tuple(context["issuers"].values()), root=tmp_path, profile=profile, history={key: saves})
    app.session_state.data = data
    reports = {d: r for d, r, _ in company.reports}
    monkeypatch.setattr(holdings_business_review, "_direct_quarter",
                        lambda *a: (reports.get(a[-1]), "" if a[-1] in reports else "Missing"))
    monkeypatch.setattr(holdings_business_review, "comparable_year_ago", lambda *a: None)
    args = (*key, "2026-10-01", "2026-12-31", "Revenues")
    lock = holdings_expectations.Expectation(*args, "28", "2026-10-20T00:00:00Z", low_usd="25", high_usd="30",
                                            review_when="Below", review_usd="26")
    guide = holdings_guidance.Guidance(*args, "2026-10-10", "27", "28", False, "Revenue range.",
                                      "https://example.org/release", "2026-10-11T00:00:00Z")
    monkeypatch.setattr(holdings_expectations, "expectations", lambda _: ((lock,), None))
    monkeypatch.setattr(holdings_guidance, "saved_guidance", lambda _: ((guide,), None))
    app.run()
    for label, value in [("Increase in WACC (bp)", 0), ("Cut to terminal growth (bp)", 0),
                         ("Flag EV declines of at least (%)", 10.)]:
        _widget(app.number_input, label).set_value(value)
    app.run()
    _widget(app.checkbox, "Could stronger cash margins offset weaker sales and higher rates?").check().run()
    _widget(app.number_input, "Sales below the saved path (%)").set_value(20.)
    _widget(app.number_input, "Maximum FCFF margin improvement (pp)").set_value(0.).run()
    _widget(app.checkbox, "Check recovery against filed sales and the next quarter").check().run()
    title = "Sales needed after the latest filing"
    assert _table(app, title) == [["Saved sales", "$163.20", "$28.20"],
                                   ["Stressed sales", "$130.56", "$0.00"],
                                   ["Preserve saved EV", "$163.20", "$28.20"]]
    assert any("already exceed" in row.value for row in app.text)
    ranges = "Quarterly ranges against remaining sales"
    assert _table(app, ranges)[-2] == ["Preserve saved EV", "$28.20", "My range", "Part", "Yes"]
    endpoints = "Recovery at next-quarter sales endpoints"
    assert len(_table(app, endpoints)) == 3
    assert len([b for b in app.get("link_button") if "10-Q" in b.proto.label]) == 3
    _widget(app.number_input, "Maximum FCFF margin improvement (pp)").set_value(5.).run()
    assert _table(app, title)[-1] == ["Preserve saved EV", "$130.56", "$0.00"]
    assert _table(app, ranges)[-2][-2:] == ["All", "No"]
    _widget(app.selectbox, "First year at the higher margin").select(5).run()
    assert _table(app, title)[-1][1] != "$130.56"
    reports.pop("2026-06-30")
    app.run()
    assert not _table(app, title) and not _table(app, endpoints)
    assert _table(app, "Restoring saved enterprise value")
