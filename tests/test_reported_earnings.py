"""Exercise the live adapters with synthetic SEC responses, and replay offline."""

import json
from datetime import timedelta

import pytest
from streamlit.testing.v1 import AppTest

from src.online_research_context_store import load_research_context, save_research_context
from src.reported_earnings import reported_earnings_html
from src.sec_annual_history import fetch_sec_online_research_view
from test_online_filing_context import _filing, _profile
from test_online_research_tools import NOW, context
from test_sec_annual_history import _payload
from test_sec_quarterly_history import _quarter_payload


def _fetch(change=None):
    payload = _quarter_payload()
    facts = payload["facts"]["us-gaap"]
    for concept, field in _payload()["facts"]["us-gaap"].items():
        facts[concept]["units"]["USD"].extend(field["units"]["USD"])
    revenue = facts["Revenues"]["units"]["USD"]
    facts["EarningsPerShareDiluted"] = {"units": {"USD/shares": [
        dict(row, val=v) for row, v in zip(revenue, [-0.45, 0, 0.89, 8.1, 8.2, 0.55, 0.34, 0.66], strict=True)
    ]}}
    facts["NetIncomeLoss"] = {"units": {"USD": [
        dict(row, val=v) for row, v in zip(revenue, [-12, 0, 13, 83, 97, 5, 12, 24], strict=True)
    ]}}
    filings = [_filing()] + [_filing(r["end"], r["filed"], r["accn"], r["form"]) for r in revenue[:3]]
    filings += [
        _filing("2025-10-26", "2025-10-28", "0000001234-25-000019", "8-K", items="2.02,9.01"),
        _filing("2025-11-27", "2025-11-28", "0000001234-25-000020", "8-K", items="9.01"),
    ]
    if change:
        change(facts, filings)
    calls = []

    def fetch(url, agent):
        calls.append(url)
        if "company_tickers" in url:
            value = {"0": {"ticker": "FICT", "cik_str": 1234, "title": "Fictional"}}
        elif "submissions" in url:
            value = _profile(filings)
        else:
            value = payload
        return json.dumps(value).encode(), {}, url

    view = fetch_sec_online_research_view("FICT", user_agent="Research contact@example.com",
                                         source_fetcher=fetch, observed_at=NOW)
    assert len(calls) == 3
    return view


def test_earnings_use_direct_duration_and_filing_evidence_without_promoting_forecasts(tmp_path):
    current = context(_fetch())
    report = reported_earnings_html(current, as_of=NOW)
    assert "Direct quarters" in report and "Fiscal years" in report
    assert "<td>-12</td><td>-12.00%</td><td>—</td><td>-0.45</td>" in report
    assert "<td>0</td><td>0.00%</td><td>—</td><td>0</td>" in report
    assert "<td>16.00%</td><td>+6.00 pp</td><td>0.66</td>" in report
    assert ">8.1<" not in report and ">8.2<" not in report
    assert "2025-12-31" not in report.split("Fiscal years")[0]
    assert "000000123425000003/report.htm" in report
    assert "8-K filed 2025-10-28" in report and "8-K filed 2025-11-28" not in report
    assert current["saved_readiness_promoted"] is False and current["commercial_eligible"] is False
    assert "surprise" not in report.lower() and "consensus" not in report.lower()
    scope = {k: current[k] for k in ("ticker", "sec_cik", "profile_key")}
    saved = save_research_context(current, project_root=tmp_path, **scope)
    snapshot = load_research_context(saved["snapshot_id"], project_root=tmp_path, **scope)
    assert reported_earnings_html(snapshot["context"], as_of=NOW + timedelta(days=120)) == report


@pytest.mark.parametrize("issue", ["missing", "conflict", "revision", "period", "unit", "boolean", "form"])
def test_quarterly_eps_requires_same_filing_currency_duration_and_consistent_fact(issue):
    def damage(facts, filings):
        units = facts["EarningsPerShareDiluted"]["units"]
        row = units["USD/shares"][2]
        if issue == "missing":
            units["USD/shares"].pop(2)
        elif issue == "conflict":
            units["USD/shares"].append(dict(row, val=3))
        elif issue == "revision":
            units["USD/shares"].append(dict(row, val=3, filed="2026-01-19", accn="0000001234-26-000045"))
        elif issue == "period":
            row.update(start="2025-07-04")
        elif issue == "unit":
            units["CAD/shares"] = [row]
        elif issue == "boolean":
            row.update(val=True)
        elif issue == "form":
            row.update(form="10-K")

    current = context(_fetch(damage))
    fields = current["business_trend"]["reported_earnings"]["quarterly:2025-09-30"]["fields"]
    assert "diluted_eps" not in fields and fields["net_income"]["value"] == 13
    html = reported_earnings_html(current, as_of=NOW)
    assert ">0.89<" not in html and ">-0.45<" in html


@pytest.mark.parametrize("field", ["period_start", "accession", "ticker", "sec_cik", "source_ref",
                                   "payload_sha256", "observed_at", "rights_status"])
def test_evidence_identity_must_survive_cache_and_replay(field):
    view = _fetch()
    key = "quarterly:2025-09-30"
    current = context(view)
    view["reported_earnings"][key][field] = "wrong"
    assert key not in context(view)["business_trend"]["reported_earnings"]
    current["business_trend"]["reported_earnings"][key][field] = "wrong"
    assert ">0.89<" not in reported_earnings_html(current, as_of=NOW)


def test_amendment_without_matching_facts_holds_annual_earnings():
    def amend(facts, filings):
        filings.append(_filing("2025-12-31", "2026-05-01", "0000001234-26-000038", "10-K/A"))

    current = context(_fetch(amend))
    assert "annual:2025-12-31" not in current["business_trend"]["reported_earnings"]
    assert ">0.66<" not in reported_earnings_html(current, as_of=NOW)


def test_private_earnings_do_not_render_without_current_permissions_or_receipts(monkeypatch):
    current = context(_fetch())
    assert not reported_earnings_html(current, as_of=NOW - timedelta(seconds=1))
    assert not reported_earnings_html(dict(current, source_receipts=[]), as_of=NOW)
    monkeypatch.setenv("STOCK_RESEARCH_WORKSPACE_ID", "private")
    assert not reported_earnings_html(current, as_of=NOW)
    assert not _fetch().get("reported_earnings")


def test_earnings_controls_appear_only_with_usable_evidence():
    current = context(_fetch())
    app = AppTest.from_string(f"""
import streamlit as st
from src.reported_earnings import render_reported_earnings
render_reported_earnings(st, {current!r})
render_reported_earnings(st, {{}})
""").run(timeout=30)
    assert not app.exception
    assert [exp.label for exp in app.expander] == ["Reported earnings · filing history"]
    assert "Split comparability is unverified" in app.caption[-1].value


@pytest.mark.parametrize("retained", [True, False])
def test_workbench_replay_keeps_personal_earnings_in_private_view(tmp_path, retained):
    current = context(_fetch())
    scope = {k: current[k] for k in ("ticker", "sec_cik", "profile_key")}
    saved = save_research_context(current, project_root=tmp_path, **scope)
    app = AppTest.from_string(f"""
import streamlit as st
from src.company_workbench_ui import render_saved_company_replay
render_saved_company_replay(st, {saved!r}, retained_only={retained!r})
""")
    app.query_params["section"] = "financials"
    app.run(timeout=30)
    assert not app.exception
    labels = [exp.label for exp in app.expander]
    assert ("Reported earnings · filing history" in labels) is not retained


def test_net_income_changes_link_to_comparable_periods_and_handle_zero_and_loss_bases():
    def add_prior_year(facts, filings):
        for concept, value in (("Revenues", 100), ("NetIncomeLoss", 17)):
            rows = facts[concept]["units"]["USD"]
            rows.append(dict(rows[2], start="2024-07-01", end="2024-09-30", val=value,
                             filed="2024-11-01", fy=2024, accn="0000001234-24-000003"))
        filings.append(_filing("2024-09-30", "2024-11-01", "0000001234-24-000003", "10-Q"))

    report = reported_earnings_html(context(_fetch(add_prior_year)), as_of=NOW)
    quarters, years = report.split("Fiscal years")
    assert "Net income change" in quarters
    q3, q2, *_ = quarters.split("<tbody>")[1].split("</tr>")
    assert "QoQ +13" in q3 and "YoY -4" in q3
    assert "000000123425000002/report.htm" in q3 and ">2025-06-30</a>" in q3
    assert "000000123424000003/report.htm" in q3 and ">2024-09-30</a>" in q3
    assert "QoQ +12" in q2 and "YoY" not in q2
    assert "YoY +12" in years and ">2024-12-31</a>" in years and "QoQ" not in years


@pytest.mark.parametrize("issue", ["missing", "concept", "gap", "duration", "bad_receipt"])
def test_net_income_change_does_not_bridge_missing_or_incompatible_quarters(issue):
    def damage(facts, filings):
        if issue in ("gap", "duration"):
            for field in facts.values():
                for rows in field["units"].values():
                    for row in rows:
                        if row["start"] == "2025-07-01" and issue == "gap":
                            row["start"] = "2025-07-02"
                        if row["start"] == "2025-04-01" and issue == "duration":
                            row["start"] = "2025-04-19"

    current = context(_fetch(damage))
    previous = current["business_trend"]["reported_earnings"]["quarterly:2025-06-30"]
    if issue == "missing":
        previous["fields"].pop("net_income")
    elif issue == "concept":
        previous["fields"]["net_income"]["concept"] = "ProfitLoss"
    elif issue == "bad_receipt":
        previous["payload_sha256"] = "a" * 64
    report = reported_earnings_html(current, as_of=NOW)
    q3 = report.split("<tbody>")[1].split("</tr>")[0]
    assert "2025-09-30" in q3 and "<td>13</td>" in q3
    assert "QoQ" not in q3 and "YoY" not in q3
    assert "YoY +12" in report
