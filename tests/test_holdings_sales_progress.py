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
