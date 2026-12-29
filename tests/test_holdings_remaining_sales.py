"""Trace checked, consecutive direct revenue into an owner's dated exit requirements."""
from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from src.holdings_business_review import Company
from src.holdings_expectations import ReportedQuarter
from src.holdings_remaining_sales import _reported, _targets
from src.holdings_sales_progress import _sales_period
from src.verified_workbench_evidence import FilingFact, FilingPeriod
from test_holdings_business_review import _table, _widget
from test_holdings_growth_review import _business_plan, basket as basket, plans as plans


def _quarters(key):
    rows = []
    for month, amount in ((3, 10), (6, 15), (9, 20)):
        accepted = datetime(2026, month+1, 30, 14, tzinfo=timezone.utc)
        start, end = f"2026-{month-2:02}-01", f"2026-{month:02}-" + ("31" if month == 3 else "30")
        fact = FilingFact(amount * 1_000_000, ("us-gaap", "Revenues"))
        period = FilingPeriod("quarterly", start, end, "USD", "10-Q", str(month), str(accepted.date()),
                              f"https://example.org/{month}", accepted.isoformat(), {"revenue": fact})
        rows.append((end, ReportedQuarter(key, period, accepted, {"Revenues": Decimal(fact.value)}), ""))
    return tuple(rows)


def _panel():
    import streamlit as st
    from src.holdings_business_prices import render_business_prices

    data = st.session_state.data
    companies = st.session_state.companies
    render_business_prices(st, companies, next(iter(companies)), **data)


def test_business_review_solves_remainder_without_annualizing_sales_or_replacing_the_saved_plan(tmp_path, plans):
    data, records = plans
    data.pop("profile_key")
    first = _business_plan(replace(records[0], saved_at="2026-10-29T23:00:00Z"), 20.)
    records[:] = [first]
    companies = {p.identity: Company(p.identity, _quarters(p.identity), None, "", ())
                 for p in data["profile"].positions}
    key = first.identity
    app = AppTest.from_function(_panel, default_timeout=15)
    app.session_state.data = dict(data, root=tmp_path)
    app.session_state.companies = companies
    app.run()
    assert not app.exception
    _widget(app.checkbox, "What sales are still needed this fiscal year?").check().run()
    title = "Remaining sales against the plan and price"
    trial = "Earnings with my remaining sales estimate"
    assert not _table(app, title) and any("Filed so far · $45,000,000.00" in t.value for t in app.text)
    _widget(app.number_input, "Annual sales growth after this fiscal year (%)").set_value(25.).run()
    assert _table(app, title) == [
        ["Saved sales plan", "$100.00", "$64.00", "$19.00"],
        ["15.00×", "$100.00", "$64.00", "$19.00"],
        ["30.00×", "$50.00", "$32.00", "Exceeded by $13.00"],
    ]
    assert not _table(app, trial)
    rest = "My sales estimate for the rest of this fiscal year ($M)"
    _widget(app.number_input, rest).set_value(19.).run()
    assert _table(app, trial)[0][1:] == ["$2.00", "$2.00", "Near · $0.00", "20.00%"]
    assert _table(app, trial)[1][-1] == "10.00%"
    rows = companies[key].reports
    companies[key] = replace(companies[key], reports=(rows[0], rows[2]))
    app.run()
    assert not _table(app, trial) and not _table(app, title)
    assert any("Need consecutive" in c.value for c in app.caption)
    corrected = replace(rows[1][1], period=replace(rows[1][1].period, accession="updated"))
    companies[key] = replace(companies[key], reports=(rows[0], (rows[1][0], corrected, ""), rows[2]))
    app.run()
    assert _widget(app.number_input, "Annual sales growth after this fiscal year (%)").value is None
    assert not _table(app, title) and records == [first]


def test_final_year_and_failed_definition_or_timing_checks(plans):
    data, records = plans
    plan = _business_plan(replace(records[0], years=1), -2.)
    annual = _sales_period(data["history"][plan.identity][0]["context"])
    change = SimpleNamespace(plan=plan, remaining=1, end=date(2026, 12, 31),
                             current=dict(period_end=annual.end, accession=annual.accession),
                             updated=((15, Decimal(2), 0), (30, Decimal(1), 0)))
    company = Company(plan.identity, _quarters(plan.identity), None, "", ())
    today = data["now"].date()
    period = _reported(change, company, annual, today)
    rows, factor, gaps = _targets(change, period.filed, 0)
    assert factor == 1 and rows[0][-1] == "$55.00"
    assert gaps[0][1] == 55_000_000 and gaps[1][1] is None
    assert rows[1][1:] == rows[2][1:] == ("—", "—", "—")
    with pytest.raises(ValueError, match="has ended"):
        _reported(change, company, annual, change.end)
    q = company.latest
    other = FilingFact(20_000_000, ("us-gaap", "SalesRevenueNet"))
    for bad in (replace(q, period=replace(q.period, facts={"revenue": other})),
                replace(q, conflicts=frozenset({"Revenues"})),
                replace(q, period=replace(q.period, start="2026-06-30")),
                replace(q, period=replace(q.period, form="10-Q/A")),
                replace(q, identity=records[1].identity)):
        invalid = company.reports[:-1] + ((bad.period.end, bad, ""),)
        with pytest.raises(ValueError, match="consecutive"):
            _reported(change, replace(company, reports=invalid), annual, today)


def test_quarterly_guidance_and_an_exact_review_boundary_against_current_annual_needs(tmp_path, plans, monkeypatch):
    from src import holdings_expectations as forecasts, holdings_guidance as guidance

    data, records = plans
    data.pop("profile_key")
    plan = _business_plan(replace(records[0], saved_at="2026-10-29T23:00:00Z"), 20.)
    records[:] = [plan]
    companies = {p.identity: Company(p.identity, _quarters(p.identity), None, "", ())
                 for p in data["profile"].positions}
    quarter = (*plan.identity, "2026-10-01", "2026-12-31", "Revenues")
    entry = forecasts.Expectation(*quarter, "19000000", "2026-10-10T14:00:00Z", low_usd="16000000",
                                  high_usd="22000000", review_when="Below", review_usd="18000000")
    first = guidance.Guidance(*quarter, "2026-10-02", "18000000", "19000000", False, "October estimate.",
                              "https://example.org/first", "2026-10-04T13:00:00Z")
    versions = [first, replace(first, low="15000000", high="17000000", published="2026-10-15",
                               source="https://example.org/new", saved_at="2026-10-16T13:00:00Z")]
    monkeypatch.setattr(forecasts, "expectations", lambda root: ((entry,), None))
    monkeypatch.setattr(guidance, "saved_guidance", lambda root: (versions, None))
    app = AppTest.from_function(_panel, default_timeout=15)
    app.session_state.data = dict(data, root=tmp_path)
    app.session_state.companies = companies
    app.run()
    _widget(app.checkbox, "What sales are still needed this fiscal year?").check().run()
    _widget(app.number_input, "Annual sales growth after this fiscal year (%)").set_value(25.).run()
    _widget(app.checkbox, "Compare the next quarter with my forecast and guidance").check().run()
    title = "Quarterly ranges against remaining sales"
    rows = _table(app, title)
    assert rows[0] == ["Saved sales plan", "$19,000,000.00", "My estimate", "Meets", "No"]
    assert rows[5][2:] == ["My range", "Part", "Yes"]
    assert rows[6][2:] == ["Guidance at lock", "Part", "Yes"]
    assert rows[7][2:] == ["Latest guidance", "None", "No"]
    assert rows[-1][1:] == ["$0.00", "Latest guidance", "All", "No"]
    assert any("No fourth-quarter actual" in w.value for w in app.caption)
    versions.append(replace(first, withdrawn=True, low="", high="", published="2026-10-20",
                            wording="No current estimate.", saved_at="2026-10-22T13:00:00Z"))
    app.run()
    assert any("Latest guidance · Withdrawn" in t.value for t in app.text)
    assert {r[2] for r in _table(app, title)} == {"My estimate", "My range", "Guidance at lock"}
    versions[:] = [replace(first, end="2026-12-26")]
    app.run()
    assert not _table(app, title) and any("conflicting fiscal dates" in c.value for c in app.caption)
    assert records == [plan]


def test_partial_period_requires_an_explicit_tail_and_holds_changed_definitions(monkeypatch):
    from src import holdings_expectations as forecasts, holdings_guidance as guidance
    from src.holdings_remaining_sales import PartialYear

    def render():
        import streamlit as st
        from src.holdings_quarter_requirements import render_quarter
        render_quarter(st, **st.session_state.arguments)

    key = ("FICT", "0000001234")
    q1 = _quarters(key)[0][1]
    year = PartialYear((q1,), Decimal(10_000_000), date(2026, 12, 31))
    row = guidance.Guidance(*key, "2026-04-01", "2026-06-30", "Revenues", "2026-03-01", "100", "180", False,
                            "Outlook.", "https://example.org/q2", "2026-03-01T18:00:00Z")
    versions = [row]
    monkeypatch.setattr(forecasts, "expectations", lambda root: ((), None))
    monkeypatch.setattr(guidance, "saved_guidance", lambda root: (versions, None))
    app = AppTest.from_function(render, default_timeout=10)
    app.session_state.arguments = dict(root=None, year=year, gaps=[("Plan", Decimal(400)), ("P/E", None)],
                                       plan=SimpleNamespace(ticker="FICT"),
                                       now=datetime(2026, 5, 2, tzinfo=timezone.utc), token="sample")
    app.run()
    title = "Quarterly ranges against remaining sales"
    assert not _table(app, title)
    app.number_input[0].set_value(220.).run()
    assert _table(app, title) == [["Plan", "$180.00", "Latest guidance", "Part", "—"],
                                 ["P/E", "—", "Latest guidance", "—", "—"]]
    versions[:] = [replace(row, basis="SalesRevenueNet")]
    app.run()
    assert not _table(app, title) and any("revenue definition" in c.value for c in app.caption)
