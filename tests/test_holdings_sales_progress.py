"""Two synthetic original 10-Ks with a later comparative and a matched diluted EPS basis."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from src.holdings_sales_progress import sales_base, sales_progress
from src.online_research_context_store import _snapshot
from src.online_research_tools import _scenario_base
from test_holdings_valuation_bridge import pair as pair
from test_online_research_tools import reseal_inventory


@pytest.fixture
def sales_pair(pair):
    """Bind the earlier sales and operating income to the old filing and its own receipt."""
    issuer, before, after = pair
    inventory = before["filing_inventory"]
    anchor = inventory["latest"]["annual"]
    period = next(p for p in before["business_trend"]["periods"] if p["period_end"] == anchor["period_end"])
    period.update(current=True, filed=anchor["filed"], accession=anchor["accession"])
    period["fields"] = {name: dict(period["fields"][name], filed=anchor["filed"],
                                   accession=anchor["accession"], observed_at_utc=before["observed_at"])
                        for name in ("revenue", "operating_income")}
    before["business_trend"]["periods"] = [period]
    coverage = before["filing_coverage"]
    coverage["periods"]["annual"] = {anchor["period_end"]: coverage["current"]["annual"]}
    receipt = next(r for r in before["source_receipts"] if r["source"] == "companyfacts_identity")
    receipt["observed_at"] = before["observed_at"]
    before["scenario_base"] = _scenario_base(before["business_trend"], coverage, inventory)
    return issuer, before, after


@pytest.mark.parametrize("damage", ["revenue", "duplicate", "income", "other-source", "none"])
def test_inspected_comparative_disagreement_holds_only_the_affected_annual_comparison(sales_pair, damage):
    from hashlib import sha256

    from src.sec_operating_drivers import _extract
    from test_sec_inline_filing import _xml
    from test_sec_operating_drivers import _context, _fact

    issuer, before, after = sales_pair
    anchor = after["filing_inventory"]["latest"]["annual"]
    source = anchor["source_url"] if damage != "other-source" else "https://example.org/other"
    prior = _context("prior", None, "2024-01-01", "2024-12-31", issuer.sec_cik)
    earlier = "0.127" if damage in {"revenue", "other-source"} else "0.120"
    facts = (_fact("g:Revenues", "cur", "0.150", "latest-sales")
             + _fact("g:Revenues", "prior", earlier, "prior-sales")
             + _fact("g:OperatingIncomeLoss", "cur", "0.020", "latest-income"))
    if damage == "duplicate":
        facts += _fact("g:Revenues", "prior", "0.123", "different-sales")
    if damage == "income":
        facts += _fact("g:OperatingIncomeLoss", "prior", "0.008", "prior-income")
    xml = (_xml(annual=True).replace("0000001234", issuer.sec_cik).replace("20-F", "10-K").replace("TWD", "USD")
           .replace("</head>", prior + "</head>").replace("</body>", facts + "</body>")).encode()
    packet = dict(sec_cik=issuer.sec_cik, period_kind="annual", unit="USD", source_url=source,
                  observed_at=after["observed_at"], payload_sha256=sha256(xml).hexdigest(),
                  periods=[dict(kind="annual", period_start="2025-01-01", period_end="2025-12-31")])
    inspected = _extract(xml, packet)
    assert any(row.concept[1] == "Revenues" and row.value == 150 for row, _ in inspected.rows)
    assert sales_base(after, inspected=inspected) == 150
    progress = sales_progress(before, after, after["filing_inventory"], inspected=inspected)
    if damage in {"revenue", "duplicate"}:
        assert progress is None
    else:
        assert progress.growth_pct == 25
        assert (progress.current_margin_pct is None) == (damage == "income")


def test_sales_progress_requires_both_originals_and_an_unchanged_comparative(sales_pair):
    _, before, after = sales_pair
    original = deepcopy(sales_pair)
    result = sales_progress(before, after, after["filing_inventory"])
    assert (result.prior_usd, result.current_usd, result.growth_pct) == (Decimal("120"), Decimal("150"), Decimal("25"))
    assert all(isinstance(n, Decimal) for n in (result.prior_usd, result.current_usd, result.growth_pct))
    assert round(result.prior_margin_pct, 2) == Decimal("-4.17")
    assert round(result.current_margin_pct, 2) == Decimal("13.33")
    assert result.current_margin_pct - result.prior_margin_pct == Decimal("17.5")
    assert sales_pair == original


def _annual_row(context, end):
    return next(p for p in context["business_trend"]["periods"] if p["kind"] == "annual" and p["period_end"] == end)


def _capture_dcf(context, margin=None):
    from src.online_research_context_store import _digest
    from src.online_research_tools import run_online_scenario
    from test_holdings_valuation import parameters

    context = deepcopy(context)
    if margin is not None:
        result = run_online_scenario(context, parameters() | {"fcf_margin": margin})
        context.update(scenario=result, assumptions=result["assumptions"])
    saved = _snapshot(context)
    saved["saved_at"] = saved["observed_at"]
    saved.pop("snapshot_sha256")
    saved["snapshot_sha256"] = _digest(saved)
    return saved


@pytest.mark.parametrize("location", ["selected", "retained", "reverse"])
def test_dcf_withholds_cross_year_effects_when_a_later_10k_disputes_the_earlier_revenue(sales_pair, location):
    from src.holdings_valuation_history import valuation_comparison
    from test_holdings_valuation_history import TODAY

    issuer, before, after = sales_pair
    a, b = _capture_dcf(before, .20), _capture_dcf(after, .30)
    changed = deepcopy(after)
    _annual_row(changed, "2024-12-31")["fields"]["revenue"]["value"] += 1
    retained = []
    if location == "retained":
        changed.update(source_revision="another-copy", peer_read_through={"status": "not_requested"})
        retained.append(_capture_dcf(changed))
    else:
        b = _capture_dcf(changed, .30)
    if location == "reverse":
        a, b = b, a
    report = valuation_comparison(issuer, a, b, today=TODAY, saves=retained)
    assert report["enterprise_change"] is None and "input_effect" not in report
    assert "2024-12-31" in report["enterprise_reason"]
    assert all(report[side]["annual"] and report[side]["peer"] for side in ("earlier", "latest"))


def test_dcf_revenue_effect_needs_distinct_filings_and_a_consistent_annual_base(sales_pair):
    from src.holdings_valuation_history import valuation_comparison
    from test_holdings_valuation_history import TODAY

    issuer, before, after = sales_pair
    a, b = _capture_dcf(before, .20), _capture_dcf(after, .30)
    assert a["context"]["scenario_base"]["revenue"] == 120 and b["context"]["scenario_base"]["revenue"] == 150
    report = valuation_comparison(issuer, a, b, today=TODAY)
    assert report["revenue_effect"] == pytest.approx(.25 * report["before_ev"])
    assert report["input_effect"] == pytest.approx(.625 * report["before_ev"])
    assert report["after_ev"] == pytest.approx(1.875 * report["before_ev"])
    middle = deepcopy(after)
    middle.update(source_revision="intermediate", peer_read_through={"status": "not_requested"})
    fields = _annual_row(middle, "2025-12-31")["fields"]
    fields["operating_income"]["value"] += 1
    unchanged = valuation_comparison(issuer, a, b, today=TODAY, saves=[_capture_dcf(middle)])
    assert unchanged["enterprise_change"] == report["enterprise_change"]
    fields["revenue"]["value"] += 1
    conflict = valuation_comparison(issuer, a, b, today=TODAY, saves=[_capture_dcf(middle)])
    assert conflict["enterprise_change"] is None and conflict["earlier"]["annual"]
    assert not conflict["latest"]["annual"] and not conflict["latest"]["inputs"]
    assert conflict["latest"]["peer"] == report["latest"]["peer"] and report["latest"]["peer"]
    assert "conflicting annual revenue" in conflict["latest"]["annual_reason"]


def test_required_margin_at_fixed_ev_separates_more_revenue_from_a_changed_owner_margin(sales_pair):
    from streamlit.testing.v1 import AppTest
    from test_holdings_valuation_history import _panel

    issuer, before, after = sales_pair
    first, last = _capture_dcf(before, .20), _capture_dcf(after, .30)
    app = AppTest.from_function(_panel, default_timeout=15)
    app.session_state["issuer"] = issuer
    app.session_state["saved"] = [last, first]
    app.run()
    assert not app.exception
    next(c for c in app.checkbox if "Compare required FCFF margins" in c.label).check().run()
    field = next(w for w in app.number_input if w.label == "Enterprise value to test (full USD)")
    assert field.value is None
    field.set_value(first["context"]["scenario"]["enterprise_value"]).run()
    assert not app.exception
    table = next(m.value for m in app.markdown if "FCFF margins required at" in m.value)
    assert all(value in table for value in ("20%", "16%", "30%", "−14.00 pp"))
    assert any("Required margin change · −4.00 pp" in c.value and "Revenue effect · −4.00 pp" in c.value
               and "Other inputs · 0.00 pp" in c.value for c in app.caption)


def test_disputed_sales_in_a_different_original_hold_only_the_year_ago_comparison(sales_pair):
    from src.holdings_fundamentals import financial_periods
    from src.holdings_kpi_review import threshold_evidence
    from test_holdings_earnings_review import _retained
    from test_holdings_valuation import PEER_NOW

    issuer, before, after = sales_pair
    inventory = after["filing_inventory"]

    def compare():
        source = _retained(_snapshot(after), before)
        reading, prior = threshold_evidence(issuer, "revenue", ("Year above", "125"),
                                            source, inventory, PEER_NOW.date())
        rows = financial_periods(issuer, source, today=PEER_NOW.date(), inventory=inventory)
        return reading, prior, next(row for row in rows if row.kind == "annual")

    reading, prior, row = compare()
    assert reading[0] and prior[0] == "2024-12-31" and row.revenue_yoy_pct == 25
    _annual_row(before, "2024-12-31")["fields"]["revenue"]["value"] += 1
    reading, prior, row = compare()
    assert reading[0] and prior is None and row.revenue == 150 and row.revenue_yoy_pct is None
    assert row.operating_margin_pct == pytest.approx(100 * 20 / 150)


@pytest.mark.parametrize("damage", ["missing", "comparative", "definition", "units", "zero"])
def test_margin_needs_independent_matching_operating_income_without_losing_sales(sales_pair, damage):
    _, before, after = sales_pair
    comparative = _annual_row(after, "2024-12-31")["fields"]["operating_income"]
    current = _annual_row(after, "2025-12-31")["fields"]["operating_income"]
    if damage == "missing":
        del before["business_trend"]["periods"][0]["fields"]["operating_income"]
    elif damage == "comparative":
        comparative["value"] = -6
    elif damage == "definition":
        current["concept"] = "NetIncomeLoss"
    elif damage == "units":
        comparative["unit"] = "CAD"
    else:
        current["value"] = 0
    progress = sales_progress(before, after, after["filing_inventory"])
    assert progress.growth_pct == 25
    if damage == "zero":
        assert progress.current_margin_pct == 0 and progress.prior_margin_pct < 0
    else:
        assert progress.prior_margin_pct is progress.current_margin_pct is None


@pytest.mark.parametrize("source,end", [("before", "2024-12-31"), ("after", "2024-12-31"), ("after", "2025-12-31")])
@pytest.mark.parametrize("field", ["revenue", "operating_income"])
def test_another_save_of_either_filing_can_conflict_even_without_peer_coverage(sales_pair, source, end, field):
    _, before, after = sales_pair
    middle = deepcopy(before if source == "before" else after)
    middle.update(source_revision="intermediate", peer_read_through={"status": "not_requested"})
    _annual_row(middle, end)["fields"][field]["value"] += 1
    saves = [_snapshot(context) for context in (after, middle, before)]
    result = sales_progress(before, after, after["filing_inventory"], saves=saves, now=datetime.now(timezone.utc))
    if field == "revenue":
        assert result is None
    else:
        assert result.growth_pct == 25
        assert result.prior_margin_pct is result.current_margin_pct is None


@pytest.mark.parametrize("reason", ["later", "other issuer", "damaged", "missing"])
def test_unqualified_saves_do_not_override_the_verified_pair(sales_pair, reason):
    _, before, after = sales_pair
    middle = deepcopy(after)
    fields = _annual_row(middle, "2024-12-31")["fields"]
    if reason == "missing":
        del fields["operating_income"]
    else:
        fields["operating_income"]["value"] = 88
    if reason == "other issuer":
        middle["ticker"] = "MOCK"
    save = _snapshot(middle)
    if reason == "damaged":
        save["snapshot_sha256"] = "0" * 64
    cutoff = datetime.fromisoformat(save["saved_at"]) - timedelta(seconds=int(reason == "later"))
    assert sales_progress(before, after, after["filing_inventory"], saves=[save], now=cutoff) == sales_progress(
        before, after, after["filing_inventory"])


@pytest.mark.parametrize("damage", ["amount", "definition", "start", "missing", "duplicate", "amendment", "inventory"])
def test_unsupported_growth_keeps_each_independent_sales_base(sales_pair, damage):
    _, before, after = sales_pair
    periods = after["business_trend"]["periods"]
    comparative = next(p for p in periods if p["period_end"] == "2024-12-31")
    fact = comparative["fields"]["revenue"]
    inventory = deepcopy(after["filing_inventory"])
    if damage == "amount":
        fact["value"] = 125.
    elif damage == "definition":
        fact["concept"] = "SalesRevenueNet"
    elif damage == "start":
        comparative["period_start"] = fact["period_start"] = "2024-01-02"
    elif damage == "missing":
        del comparative["fields"]["revenue"]
    elif damage == "duplicate":
        periods.insert(0, deepcopy(comparative))
    elif damage == "amendment":
        rows = inventory["periods"]["annual"]
        rows.insert(1, dict(rows[0], form="10-K/A", filed="2026-07-01", accepted_at="2026-07-01T12:00:00Z",
                           accession="0000001001-26-000077", amendment=True,
                           source_url="https://www.sec.gov/Archives/edgar/data/1001/000000100126000077/annual.htm"))
        inventory = reseal_inventory(inventory)
    else:
        inventory["packet_digest"] = "0" * 64
    assert sales_progress(before, after, inventory) is None
    assert sales_base(before) == 120 and sales_base(after) == 150


def test_newer_comparative_cannot_supply_missing_sales_in_original_snapshot(pair):
    _, before, after = pair
    assert sales_base(before) is None and sales_base(after) == 150
    assert sales_progress(before, after, after["filing_inventory"]) is None
