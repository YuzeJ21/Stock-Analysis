"""Current fiscal year DCF progress with synthetic annual and direct quarterly evidence."""
from dataclasses import replace
from decimal import Decimal

import pytest
from streamlit.testing.v1 import AppTest

from src import holdings_guidance, holdings_expectations
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_review import Company
from src.holdings_dcf_progress import progress, price
from test_holdings_business_review import _table
from test_holdings_remaining_sales import _quarters
from test_holdings_sales_progress import _capture_dcf, pair as pair, sales_pair as sales_pair
from test_holdings_valuation_bridge import _inventory
from test_online_filing_context import _filing


def _sample(sales_pair, count=3, margin=.2):
    issuer, _, after = sales_pair
    annual = _capture_dcf(after, margin)
    key = issuer.ticker, issuer.sec_cik
    stamp = annual["observed_at"]
    filings = [dict(_filing("2025-12-31", "2026-02-01", "0000001001-26-000001"), primaryDocument="annual.htm"),
               dict(_filing("2024-12-31", "2025-02-03", "0000001001-25-000001"), primaryDocument="annual.htm")]
    for i, (end, report, _) in enumerate(_quarters(key)[:count], start=2):
        filings.insert(0, _filing(end, report.period.filed, f"0000001001-26-{i:06d}", "10-Q"))
    inv = _inventory(issuer, stamp, filings)
    reports = []
    for end, report, _ in _quarters(key)[:count]:
        anchor = next(r for r in inv["periods"]["quarterly"] if r["period_end"] == end)
        fact = replace(report.period.facts["revenue"], value=45)
        q = replace(report.period, accession=anchor["accession"], source_url=anchor["source_url"],
                    facts={"revenue": fact})
        reports.append((end, replace(report, period=q, accepted_at=_utc_timestamp(anchor["accepted_at"]),
                                     figures={"Revenues": Decimal(45)}), ""))
    company = Company(key, tuple(reports), None, "", ())
    context = dict(issuers={key: issuer}, inventories={key: inv}, checks={key: dict(filing_status="checked",
                   filing_success_at=stamp)}, coverage={key: "Checked"}, incomplete=set(), now=_utc_timestamp(stamp))
    return company, [annual], context


def test_progress_is_against_applied_growth_and_never_annualizes_or_counts_an_early_save_as_a_prediction(sales_pair):
    company, history, context = _sample(sales_pair)
    case, issue = progress(company, history, context, {}, "version")
    assert not issue
    assert case.target == Decimal("163.20") and case.remaining == Decimal("28.20")
    assert case.year.filed == 135 and case.known == 3
    assert price(case, case.remaining) == pytest.approx(case.value)
    assert price(case, Decimal("0")) == pytest.approx(case.value * 135 / 163.2)
    negative = _sample(sales_pair, margin=-.1)
    other, issue = progress(*negative, {}, "version")
    assert not issue and price(other, Decimal("10")) > price(other, Decimal("20"))


def test_progress_withholds_gaps_wrong_receipts_and_changed_figures(sales_pair):
    company, history, context = _sample(sales_pair)
    a, b, c = company.reports
    for records in ((a, c), (a, b), (a, b, (c[0], replace(c[1], conflicts={"Revenues"}), "")),
                    (a, b, (c[0], replace(c[1], period=replace(c[1].period, source_url="https://example.org/other")), ""))):
        assert not progress(replace(company, reports=records), history, context, {}, "version")[0]
    context["incomplete"].add(company.key)
    assert not progress(company, history, context, {}, "version")[0]


def _panel():
    import streamlit as st
    from src.holdings_dcf_progress import render_progress
    company, history, context = st.session_state.data
    key = company.key
    render_progress(st, {key: company}, key, {key: history}, st.session_state.root, "version", context)


def _open(data, tmp_path):
    app = AppTest.from_function(_panel, default_timeout=12)
    app.session_state.data = data
    app.session_state.root = tmp_path
    app.run()
    assert not app.exception
    return app


def test_final_quarter_ranges_reprice_under_saved_terms_and_expose_condition_gap(tmp_path, sales_pair, monkeypatch):
    data = _sample(sales_pair)
    args = (*data[0].key, "2026-10-01", "2026-12-31", "Revenues")
    lock = holdings_expectations.Expectation(*args, "28", "2026-10-20T00:00:00Z", low_usd="25", high_usd="30",
                                            review_when="Below", review_usd="26")
    guide = holdings_guidance.Guidance(*args, "2026-10-10", "27", "28", False, "Revenue outlook.",
                                      "https://example.org/release", "2026-10-11T00:00:00Z")
    monkeypatch.setattr(holdings_expectations, "expectations", lambda _: ((lock,), None))
    monkeypatch.setattr(holdings_guidance, "saved_guidance", lambda _: ((guide,), None))
    app = _open(data, tmp_path)
    assert _table(app, "Sales progress against saved DCF")[0][-1] == "$28.20"
    rows = _table(app, "Quarterly ranges against remaining sales")
    assert rows[1][1:] == ["$28.20", "My range", "Part", "Yes"]
    assert rows[-1][-2:] == ["None", "Yes"]
    scenarios = _table(app, "Annual DCF at next-quarter endpoints")
    assert [r[1:3] for r in scenarios] == [["$163.00", "$163.00"], ["$160.00", "$165.00"], ["$162.00", "$163.00"]]
    data[2]["coverage"][data[0].key] = "Incomplete"
    app.run()
    assert not _table(app, "Annual DCF at next-quarter endpoints")


def test_two_remaining_periods_require_explicit_tail_before_repricing(tmp_path, sales_pair, monkeypatch):
    data = _sample(sales_pair, count=2)
    lock = holdings_expectations.Expectation(*data[0].key, "2026-07-01", "2026-09-30", "Revenues", "35", "2026-08-01T00:00:00Z")
    monkeypatch.setattr(holdings_expectations, "expectations", lambda _: ((lock,), None))
    monkeypatch.setattr(holdings_guidance, "saved_guidance", lambda _: ((), None))
    app = _open(data, tmp_path)
    assert not _table(app, "Annual DCF at next-quarter endpoints")
    app.number_input[0].set_value(42.).run()
    assert _table(app, "Annual DCF at next-quarter endpoints")[0][1:3] == ["$167.00", "$167.00"]
