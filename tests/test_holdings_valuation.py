"""Private valuation screens use captured observations and explicit owner inputs only."""

from copy import deepcopy
import json

import pytest
from streamlit.testing.v1 import AppTest

from src.holdings_valuation import valuation_row
from src.online_filing_context import build_filing_inventory
from src.online_research_context_store import _snapshot
from src.online_research_tools import build_online_research_context, run_online_scenario
from src.personal_research_list import TrackedIssuer
from test_online_peer_valuation import NOW as PEER_NOW, collection
from test_online_research_tools import CIK, NOW, financial, parameters, reseal_inventory
from test_verified_workbench_evidence import _annual_and_quarterly_context


FICT = TrackedIssuer("FICT", CIK, "Fictional company", "sec_directory")


def _source():
    return dict(_annual_and_quarterly_context(), profile_key="local")


def _row(context):
    return valuation_row(FICT, _snapshot(context), profile_key="local", today=NOW.date())


def _reference_inputs():
    packet = collection()
    subject = packet["issuers"][0]
    cik = "0000001001"
    # Rebind both provider fixtures to the same filing version, issuer and date.
    raw = json.dumps(financial()).replace(CIK, cik).replace("1234/", "1001/")
    for stamp in (NOW.isoformat(), "2026-10-30T18:00:00Z", "2026-10-30T12:00:00Z"):
        raw = raw.replace(stamp, PEER_NOW.isoformat())
    view = json.loads(raw)
    for period in view["annual_history"]["periods"]:
        period["filed"] = "2026-02-01"
    profile = subject["profile"]
    profile["payload"]["filings"]["recent"]["acceptanceDateTime"] = ["2026-02-01T12:00:00Z"]
    view["filing_inventory"] = build_filing_inventory(profile, ticker="FICT", expected_cik=cik, as_of=PEER_NOW)
    return view, packet, cik


def _with_references():
    view, packet, cik = _reference_inputs()
    subject = packet["issuers"][0]
    context = build_online_research_context(view, subject["prices"], packet, ticker="FICT",
                                            expected_cik=cik, profile_key="local", as_of=PEER_NOW)
    return TrackedIssuer("FICT", cik, "Fictional company", "sec_directory"), context


@pytest.mark.parametrize("issue", ["price", "issuer", "date", "duplicate", "median", "period", "none"])
def test_historical_multiple_requires_matching_saved_price_filing_and_distinct_issuers(issue):
    issuer, context = _with_references()
    peers = context["peer_read_through"]
    if issue == "price":
        context["price_context"]["close"] += 1
    elif issue == "issuer":
        peers["subject"]["sec_cik"] = CIK
    elif issue == "date":
        peers["peers"][0]["price_date"] = "2026-10-29"
    elif issue == "duplicate":
        peers["peers"][0]["sec_cik"] = peers["subject"]["sec_cik"]
    elif issue == "median":
        peers["peer_median"] *= 2
    elif issue == "period":
        peers["peers"][0]["period_start"] = "2024-01-01"
    row = valuation_row(issuer, _snapshot(context), profile_key="local", today=PEER_NOW.date())
    if issue == "none":
        assert row["peer"]["subject"]["multiple"] == 30
        assert row["peer"]["peer_median"] == 25
        assert row["peer"]["premium_fraction"] == pytest.approx(.2)
    else:
        assert not row["peer"] and row["peer_reason"]


@pytest.mark.parametrize("target,field,value", [
    ("subject", "price_history_last_date", "2026-10-29"),
    ("reference", "price_history_last_date", "2026-10-31"),
    ("reference", "price_history_first_date", "2026-11-01"),
    ("subject", "price_observed_at", "2026-10-29T19:00:00Z"),
    ("subject", "price_observed_at", "2026-10-30T19:59:59Z"),
    ("reference", "price_observed_at", "2026-10-30T19:59:59Z"),
    ("price", "observed_at", "2026-10-30T19:59:59Z"),
    ("reference", "price_observed_at", "2026-11-01T04:00:01Z"),
    ("reference", "concept", "EarningsPerShareBasic"),
    ("subject", "unit", "CAD/shares"),
    ("subject", "filing_ref", "https://example.org/wrong-filing"),
    ("reference", "period_start", "2025-02-15"),
])
def test_price_window_and_annual_eps_must_agree_in_every_valuation_view(target, field, value):
    from src.holdings_valuation_history import valuation_comparison
    from src.holdings_valuation_monitor import _monitor_row

    issuer, context = _with_references()
    verified = _snapshot(deepcopy(context))
    peers = context["peer_read_through"]
    item = peers["subject"] if target == "subject" else peers["peers"][0]
    if target == "price":
        item = context["price_context"]
    item[field] = value
    changed = _snapshot(context)
    today = PEER_NOW.date()
    row = valuation_row(issuer, changed, profile_key="local", today=today)
    assert row["peer"] is None and row["peer_reason"]
    comparison = valuation_comparison(issuer, verified, changed, today=today)
    assert comparison["earlier"]["peer"] and comparison["latest"]["peer"] is None
    assert row["annual"] and row["annual"] == comparison["earlier"]["annual"]
    assert _monitor_row(issuer, [changed, verified], today=today, inventory=None)["Annual P/E"] == "—"


def test_a_supplied_but_unverified_or_ambiguous_check_cannot_reinstate_a_valuation():
    from src.online_filing_context import validated_filing_inventory

    issuer, context = _with_references()
    saved = _snapshot(context)
    inventory = deepcopy(context["filing_inventory"])
    annual = inventory["latest"]["annual"]
    inventory["earnings_reports"].append(dict(annual, form="8-K", period_end=None))
    conflict = reseal_inventory(inventory)
    assert validated_filing_inventory(conflict, ticker=issuer.ticker, expected_cik=issuer.sec_cik, as_of=PEER_NOW)
    for packet in ({}, conflict):
        row = valuation_row(issuer, saved, profile_key="local", today=PEER_NOW.date(), inventory=packet)
        assert not row["annual"] and not row["peer"] and "filing" in row["peer_reason"]


@pytest.mark.parametrize("document", ["earlier.htm", ""])
def test_current_valuation_rechecks_the_whole_annual_filing_period_even_when_latest_is_unchanged(document):
    from src.holdings_valuation_monitor import _monitor_row
    from src.online_filing_context import validated_filing_inventory
    from test_online_filing_context import _filing, _profile
    from test_online_peer_valuation import sec_receipt

    issuer, context = _with_references()
    saved = _snapshot(context)
    anchor = context["filing_inventory"]["latest"]["annual"]
    latest = dict(_filing(anchor["period_end"], anchor["filed"], anchor["accession"]),
                  primaryDocument=anchor["primary_document"], acceptanceDateTime=anchor["accepted_at"])
    earlier = dict(_filing(anchor["period_end"], "2026-01-30", "0000001001-26-000047"), primaryDocument=document)

    def read(rows):
        raw = dict(_profile(rows), cik=int(issuer.sec_cik))
        receipt = sec_receipt(issuer.sec_cik, "profile", raw)
        receipt["observed_at"] = context["observed_at"]
        check = build_filing_inventory(receipt, ticker=issuer.ticker, expected_cik=issuer.sec_cik, as_of=PEER_NOW)
        assert validated_filing_inventory(check, ticker=issuer.ticker, expected_cik=issuer.sec_cik, as_of=PEER_NOW)
        assert check["latest"]["annual"] == anchor
        return (valuation_row(issuer, saved, today=PEER_NOW.date(), profile_key="local", inventory=check),
                _monitor_row(issuer, [saved], today=PEER_NOW.date(), inventory=check))

    row, monitor = read([latest, earlier])
    assert not row["peer"] and not row["annual"] and "filing" in row["peer_reason"]
    assert monitor["Annual P/E"] == "—"
    other_year = dict(_filing("2024-12-31", "2025-01-30", "0000001001-25-000047"), primaryDocument=document)
    row, monitor = read([latest, other_year])
    assert row["peer"] and row["annual"] and monitor["Annual P/E"] == "30.00×"


def test_exact_saved_scenario_binds_revenue_and_owner_inputs():
    context = _source()
    result = run_online_scenario(context, parameters())
    context.update(assumptions=result["assumptions"], scenario=result)
    row = _row(context)
    assert row["annual"].end == "2025-12-31" and row["inputs"]["fcf_margin"] == .2
    assert not row["peer"] and row["peer_reason"]
    context["source_revision"] = "f" * 64
    assert _row(context)["inputs"] is None
    context["scenario_base"]["revenue"] += 1
    assert _row(context)["annual"] is None


@pytest.mark.parametrize("issue", ["absent", "profile", "issuer", "digest", "future", "amendment", "financial"])
def test_no_substitution_for_missing_or_ineligible_evidence(issue):
    context = _source()
    if issue == "profile":
        context["profile_key"] = "default"
    if issue == "issuer":
        context["sec_cik"] = "0000009999"
    if issue == "future":
        context["observed_at"] = PEER_NOW.isoformat()
    if issue == "amendment":
        context["filing_coverage"]["current"]["annual"]["status"] = "amendment_unresolved"
    if issue == "financial":
        context["scenario_base"].update(status="excluded", reason="financial_sector_operating_company_dcf_excluded")
    snapshot = _snapshot(context) if issue != "absent" else None
    if issue == "digest":
        snapshot["context"]["scenario_base"]["revenue"] += 1
    row = valuation_row(FICT, snapshot, today=NOW.date(), profile_key="local")
    assert not row["annual"] and row["annual_reason"]
    assert not row["inputs"] and not row["peer"]


def _app():
    import streamlit as st
    from src.holdings_valuation import render_holdings_valuation
    from datetime import date
    render_holdings_valuation(st, st.session_state["issuers"], st.session_state["snapshots"],
                              today=date(2026, 10, 30))


def _open(snapshot=None):
    app = AppTest.from_function(_app, default_timeout=12)
    app.session_state["issuers"] = (FICT, TrackedIssuer("MOCK", "0000003333", "Mock co", "sec_directory"))
    app.session_state["snapshots"] = {("FICT", CIK): snapshot}
    app.run()
    assert not app.exception
    return app


def test_owner_earnings_cases_work_without_a_snapshot_and_never_leak_to_next_company():
    app = _open()
    assert all(n.value is None for n in app.number_input)
    assert len(app.number_input) == 6
    app.number_input[0].set_value(1.25)
    app.number_input[1].set_value(10.).run()
    assert not app.exception and any("12.50" in n.value for n in app.markdown)
    app.selectbox[0].select("MOCK").run()
    assert not app.exception and all(n.value is None for n in app.number_input)
    assert not any("12.50" in n.value for n in app.markdown)


def test_verified_enterprise_cases_require_complete_assumptions_and_reset_on_source_change():
    app = _open(_snapshot(_source()))
    assert all(n.value is None for n in app.number_input)
    for key, value in (("Discount rate", 10.), ("Terminal growth", 2.), ("Forecast years", 5),
                       ("Base growth", 10.), ("Base FCFF margin", 20.)):
        next(n for n in app.number_input if n.label.startswith(key)).set_value(value)
    app.run()
    expected = run_online_scenario(_source(), parameters())["enterprise_value"]
    assert not app.exception and any(f"{expected:,.2f}" in n.value for n in app.markdown)
    app.session_state["snapshots"] = {("FICT", CIK): _snapshot(dict(_source(), source_revision="c" * 64))}
    app.run()
    assert not app.exception and all(n.value is None for n in app.number_input)


def test_protected_view_has_no_private_cases(monkeypatch):
    monkeypatch.setenv("COMMERCIAL_RESEARCH_MODE", "true")
    app = _open()
    assert not app.number_input and not app.selectbox


def test_monitor_filing_change_blocks_superseded_annual_evidence():
    inventory = financial()["filing_inventory"]
    anchor = dict(inventory["latest"]["annual"], period_end="2026-06-30", report_date="2026-06-30",
                  accession="0000001234-26-000010", filed="2026-09-01", accepted_at="2026-09-01T12:00:00Z",
                  source_url="https://www.sec.gov/Archives/edgar/data/1234/000000123426000010/annual.htm")
    inventory["periods"]["annual"].append(anchor)
    inventory["latest"]["annual"] = anchor
    row = valuation_row(FICT, _snapshot(_source()), profile_key="local", today=NOW.date(),
                        inventory=reseal_inventory(inventory))
    assert not row["annual"] and "filing changed" in row["annual_reason"]
    assert not row["peer"] and "filing changed" in row["peer_reason"]


def test_no_default_profile_access():
    row = valuation_row(FICT, _snapshot(dict(_source(), profile_key="default")),
                        profile_key="default", today=NOW.date())
    assert row["observed"] is None
