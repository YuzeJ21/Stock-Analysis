"""Private references cannot silently advance to a new issuer, period or earnings basis."""
from datetime import date
from decimal import Decimal
import json
from types import SimpleNamespace

import pytest

from src.holding_disclosures import disclosure_summary, load_disclosures
from src.holdings_review import disclosures


TODAY = date(2026, 6, 10)
COMPANY = SimpleNamespace(ticker="FICT", sec_cik="0000001234")
URL = "https://www.sec.gov/Archives/edgar/data/1234/000000123426000003/earnings.htm"


def _packet():
    quarters = [
        dict(end=end, eps=eps, effect=effect, reason="Investment gain or loss", source=URL)
        for end, eps, effect in zip(("2025-06-30", "2025-09-30", "2025-12-31", "2026-03-31"),
                                    (1, 2, 3, 4), (0, 1, 2, -0.5))
    ]
    return dict(ticker=COMPANY.ticker, sec_cik=COMPANY.sec_cik, currency="USD",
                accession="0000001234-26-000003", published="2026-05-01", prior_end="2025-03-31",
                basis="Net revenue", revenue_m=1500, prior_revenue_m=1200, operating_income_m=450,
                prior_eps=2.5, quarters=quarters, issuer_adjusted=5.0,
                quote=dict(date="2026-05-15", close=150, source="https://stockanalysis.com/stocks/fict/history/"),
                notes=[dict(date="2026-05-02", source=URL, text="First <script> & second")],
                question="Are margins sustainable?")


def _inventory():
    return dict(ticker=COMPANY.ticker, sec_cik=COMPANY.sec_cik, latest=dict(
        quarterly=dict(period_end="2026-03-31", form="10-Q", accession=_packet()["accession"]),
        annual=dict(period_end="2025-12-31", form="10-K")))


def test_four_quarter_adjustment_uses_after_tax_sign_and_keeps_issuer_definition_separate():
    info = disclosure_summary(COMPANY, _packet(), today=TODAY, inventory=_inventory())
    assert info["growth"] == 25 and info["margin"] == 30 and info["pe"] == 15
    assert info["total"] == 10 and info["adjusted"] == Decimal("7.5") and info["adjusted_pe"] == 20
    assert info["adjusted_q"] == Decimal("4.5") and info["issuer_adjusted"] == 5
    html = disclosures({("FICT", COMPANY.sec_cik): info})
    assert "period and accession match" in html and "First &lt;script&gt; &amp; second" in html
    assert "<script>" not in html and URL in html and 'rel="noopener noreferrer"' in html


def test_conflicting_original_does_not_qualify_as_a_matched_quarter():
    from test_online_filing_context import NOW, _filing, _inventory as build

    duplicate = _filing("2026-03-31", "2026-04-29", "0000001234-26-000002", "10-Q")
    quarter = _filing("2026-03-31", "2026-05-01", _packet()["accession"], "10-Q")
    result = disclosure_summary(COMPANY, _packet(), today=NOW.date(), inventory=build([duplicate, quarter]))
    assert result["pe"] is None and result["adjusted_pe"] is None
    assert "multiples withheld" in result["status"] and result["eps"] == 4


def test_no_assumed_adjustments_or_spurious_multiples():
    packet = _packet()
    packet["quarters"][1].pop("effect")
    packet.update(prior_revenue_m=0, operating_income_m=None)
    result = disclosure_summary(COMPANY, packet, today=TODAY)
    assert result["adjusted"] is result["adjusted_pe"] is result["growth"] is result["margin"] is None
    assert result["pe"] == 15 and "not checked" in result["status"]
    packet["quarters"][0]["eps"] = -20
    assert disclosure_summary(COMPANY, packet, today=TODAY)["pe"] is None
    packet["quarters"].pop(0)
    assert disclosure_summary(COMPANY, packet, today=TODAY)["total"] is None


@pytest.mark.parametrize("change", ["amendment", "newer_annual", "accession", "missing", "period"])
def test_superseded_disclosures_keep_original_earnings_but_hold_multiples(change):
    inventory = _inventory()
    latest = inventory["latest"]
    if change == "amendment":
        latest["quarterly"]["form"] = "10-Q/A"
    elif change == "newer_annual":
        latest["annual"]["period_end"] = "2026-05-31"
    elif change == "accession":
        latest["quarterly"]["accession"] = "0000001234-26-000005"
    elif change == "period":
        latest["quarterly"]["period_end"] = "2025-12-31"
    else:
        latest["quarterly"] = None
    result = disclosure_summary(COMPANY, _packet(), today=TODAY, inventory=inventory)
    assert result["total"] == 10 and result["pe"] is result["adjusted_pe"] is result["close"] is None
    assert "multiples withheld" in result["status"]


@pytest.mark.parametrize("annual_end, held", [("2025-12-31", False), ("2026-03-31", True), ("2026-06-30", True)])
def test_tied_annual_filings_do_not_restore_superseded_quarter_multiples(annual_end, held):
    from test_online_filing_context import NOW, _filing, _inventory as build

    quarter = _filing("2026-03-31", "2026-05-01", _packet()["accession"], "10-Q")
    annuals = [_filing(annual_end, "2026-08-01", f"0000001234-26-00000{i}") for i in (4, 5)]
    inventory = build([quarter, *annuals])
    assert inventory["status"] == "inspection_only" and inventory["latest"]["annual"] is None
    result = disclosure_summary(COMPANY, _packet(), today=NOW.date(), inventory=inventory)
    assert result["total"] == 10 and result["adjusted"] == Decimal("7.5")
    assert (result["pe"], result["adjusted_pe"]) == ((None, None) if held else (15, 20))
    assert ("multiples withheld" in result["status"]) == held


@pytest.mark.parametrize("field,value", [
    ("published", "2026-02-01"), ("published", "2026-06-11"), ("prior_end", "2024-03-31"),
    ("currency", "CAD"), ("revenue_m", False), ("revenue_m", float("nan")), ("prior_eps", float("inf")),
    ("ticker", "OTHER"), ("sec_cik", "0000002222"), ("accession", ""), ("basis", "Estimated revenue"),
])
def test_bad_data_rejected(field, value):
    with pytest.raises(ValueError):
        disclosure_summary(COMPANY, dict(_packet(), **{field: value}), today=TODAY)


@pytest.mark.parametrize("source", [URL.replace("/1234/", "/4567/"), "https://site.test/%2e%2e/fake",
                                    "https://bad@site.test", "javascript:alert(0)", "http://site.test"])
def test_unsafe_or_unrelated_citations_rejected(source):
    packet = _packet()
    packet["quarters"][0]["source"] = source
    with pytest.raises(ValueError):
        disclosure_summary(COMPANY, packet, today=TODAY)


def test_no_cross_period_or_lookahead_comparison():
    packet = _packet()
    packet["quote"]["date"] = "2026-04-30"
    with pytest.raises(ValueError):
        disclosure_summary(COMPANY, packet, today=TODAY)
    packet = _packet()
    packet["quarters"].pop(1)
    with pytest.raises(ValueError):
        disclosure_summary(COMPANY, packet, today=TODAY)


def test_private_loader_isolates_broken_row_and_rejects_shared_file(tmp_path):
    other = SimpleNamespace(ticker="SAMP", sec_cik="0000001000")
    path = tmp_path / "data/local/holding_disclosures.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({COMPANY.sec_cik: _packet(), other.sec_cik: _packet()}))
    path.chmod(0o600)
    kwargs = dict(issuers=(COMPANY, other), today=TODAY, project_root=tmp_path, inventories={})
    assert load_disclosures(**kwargs, profile_key="default") == ({}, ())
    summaries, warnings = load_disclosures(**kwargs, profile_key="local")
    assert list(summaries) == [(COMPANY.ticker, COMPANY.sec_cik)] and len(warnings) == 1
    path.chmod(0o644)
    summaries, warnings = load_disclosures(**kwargs, profile_key="local")
    assert not summaries and warnings
