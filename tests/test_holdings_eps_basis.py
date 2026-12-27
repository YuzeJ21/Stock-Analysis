"""A 10-K can support revenue even when two verified views disagree on diluted EPS."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from src.holdings_fundamentals import QuarterSources, _review
from src.holdings_valuation import valuation_row
from src.holdings_valuation_history import valuation_comparison
from src.holdings_valuation_monitor import _monitor_data
from src.holdings_watchlist_valuation import _observations
from src.online_research_context_store import _digest, _snapshot
from test_holdings_growth_review import _dated
from test_holdings_pe_alerts import TODAY, _inputs, _read, _save
from test_holdings_valuation import PEER_NOW, _with_references
from test_holdings_valuation_bridge import pair as pair


def _with_eps(context, value):
    source = deepcopy(context)
    fields = next(p["fields"] for p in source["business_trend"]["periods"] if p["kind"] == "annual" and p["current"])
    base = fields["revenue"]
    receipt = next(r for r in source["source_receipts"] if r["source"] == "companyfacts_identity")
    provenance = {k: base[k] for k in ("period_start", "period_end", "filed", "accession", "form", "source_ref")}
    provenance.update(observed_at=receipt["observed_at"], payload_sha256=receipt["payload_sha256"],
                      rights_status="personal_inspection_only")
    metric = dict(value=value, unit="USD/shares", concept="EarningsPerShareDiluted", taxonomy="us-gaap")
    source["earnings_components"] = {"fields": {"diluted_eps": dict(field="diluted_eps", **provenance, **metric)}}
    source["business_trend"]["reported_earnings"] = {
        "annual:" + base["period_end"]: dict(**provenance, ticker=source["ticker"], sec_cik=source["sec_cik"],
                                            fields={"diluted_eps": metric})}
    return source


@pytest.fixture(scope="module")
def sample():
    return _with_references()


def _statement(context, eps, *, peers=False):
    source = _with_eps(context, eps)
    if not peers:
        source["peer_read_through"] = {"status": "not_requested"}
    return _dated(_snapshot(source))


def _previous_statement(before, after):
    # Use the previous report's disclosure window and receipt, retaining no prices.
    raw = json.dumps(after).replace("2025-", "2024-").replace("2026-02-01", "2025-02-03")
    raw = raw.replace("0000001001-26-000001", "0000001001-25-000001")
    raw = raw.replace("000000100126000001", "000000100125000001")
    statement = json.loads(raw.replace(after["observed_at"], before["observed_at"]))
    statement["filing_inventory"] = before["filing_inventory"]
    trend = statement["business_trend"]
    trend["periods"] = [p for p in trend["periods"] if p["current"]]
    return _statement(statement, 1.25)


def test_dispute_about_previous_year_holds_attribution_but_preserves_latest_pe(pair):
    issuer, before, after = pair
    statement = _previous_statement(before, after)
    periods, _, _ = _review(issuer, statement, "local", TODAY, before["filing_inventory"])
    assert periods[0].diluted_eps == 1.25
    saves = [_dated(_snapshot(after)), _dated(_snapshot(before)), statement]
    inventory = after["filing_inventory"]
    row, points = _monitor_data(issuer, saves, today=TODAY, inventory=inventory)
    assert row["Annual P/E"] == "30.00×" and "diluted EPS" in row["Review"] and not points
    comparison = valuation_comparison(issuer, saves[1], saves[0], today=TODAY, inventory=inventory, saves=saves)
    assert comparison["annual_change"] is None and "diluted EPS" in comparison["pe_reason"]
    assert comparison["latest"]["peer"] and not comparison["earlier"]["peer"]


def test_same_save_disagreement_holds_only_affected_figures(sample):
    data = _inputs(sample)
    issuer, inventory = data["issuer"], data["inventory"]
    save = _statement(data["saves"][0]["context"], 1.00000001, peers=True)
    data["saves"] = [save]
    original = deepcopy(data)
    row = valuation_row(issuer, save, profile_key="local", today=TODAY, inventory=inventory)
    assert row["peer"] is None and "diluted EPS" in row["peer_reason"]
    assert row["annual"] and row["annual"].facts["revenue"].value > 0
    periods, _, reason = _review(issuer, save, "local", TODAY, inventory)
    assert periods[0].diluted_eps is None and "diluted eps" in reason.lower()
    assert periods[0].revenue == row["annual"].facts["revenue"].value
    hit, reason, url = _read(**data)
    assert hit is url is None and "diluted EPS" in reason
    assert data == original


def test_retained_statement_without_peers_beyond_ten_prices_holds_the_same_filing(sample):
    data = _inputs(sample)
    issuer, inventory = data["issuer"], data["inventory"]
    current = _dated(data["saves"][0])
    earlier = _dated(_save(sample[1], 29, day="2026-10-29"))
    other = _statement(current["context"], 1.25)
    data["saves"] = [current, *[earlier] * 9, other]
    monitor, points = _monitor_data(issuer, data["saves"], today=TODAY, inventory=inventory)
    assert monitor["Annual P/E"] == "—" and "diluted EPS" in monitor["Review"] and not points
    hit, reason, url = _read(**data)
    assert hit is url is None and "diluted EPS" in reason
    comparison = valuation_comparison(issuer, earlier, current, today=TODAY, inventory=inventory, saves=data["saves"])
    assert comparison["pe_change"] is None and "diluted EPS" in comparison["pe_reason"]
    assert comparison["earlier"]["annual"] and comparison["latest"]["annual"]
    periods, _, _ = _review(issuer, QuarterSources(other, (current,)), "local", TODAY, inventory)
    assert periods[0].diluted_eps is None and periods[0].revenue
    data["check"]["filing_success_at"] = inventory["observed_at"]
    research = SimpleNamespace(saves=data["saves"], inventory=inventory)
    points, reason = _observations(issuer, research, data["check"], PEER_NOW)
    assert not points and "diluted EPS" in reason


def test_matching_and_invalid_industry_earnings_do_not_erase_verified_statement(sample):
    data = _inputs(sample)
    context = data["saves"][0]["context"]
    latest = _statement(context, 1, peers=True)
    other = _with_eps(context, 1)
    other["peer_read_through"]["subject"]["eps"] = 1.25  # Does not reconcile to the saved P/E.
    other = _dated(_snapshot(other))
    source = QuarterSources(latest, (other,))
    periods, _, _ = _review(data["issuer"], source, "local", TODAY, data["inventory"])
    assert periods[0].diluted_eps == 1
    data["saves"] = [latest, other]
    assert _read(**data)[0] is True


@pytest.mark.parametrize("issue", ["agrees", "damaged", "future", "unqualified"])
def test_only_qualified_disagreement_can_veto_annual_pe(sample, issue):
    data = _inputs(sample)
    latest = _dated(data["saves"][0])
    statement = _statement(latest["context"], 1 if issue == "agrees" else 1.25)
    if issue == "damaged":
        statement["snapshot_sha256"] = "f" * 64
    elif issue == "future":
        statement["saved_at"] = "2026-11-02T00:00:00+00:00"
        statement.pop("snapshot_sha256")
        statement["snapshot_sha256"] = _digest(statement)
    elif issue == "unqualified":
        statement["context"]["earnings_components"]["fields"] = {}
        statement = _dated(_snapshot(statement["context"]))
    data["saves"].append(statement)
    assert _read(**data)[0] is True
    periods, _, _ = _review(data["issuer"], QuarterSources(latest, (statement,)), "local", TODAY, data["inventory"])
    assert periods[0].diluted_eps is None  # A retained copy cannot supply a missing fact.
