"""Exercise the same portfolio measures and source labels in Monitor and the offline review."""
import pytest

from src import holdings_review as view
from src.holdings_analytics import analyze_holdings
from src.holdings_profile import Position, PositionProfile
from src.holdings_review_ui import _inventories, printable_review
from test_holdings_analytics import A, B, DAYS, TODAY, _check, _prices, _review


def _basket(ends, reference):
    positions = [Position(symbol, str(i).zfill(10), 1, 100)
                 for i, symbol in enumerate(("AAA", "BBB", "CCC", "DDD"), 1)]
    flat = [(d, 100) for d in DAYS[:-1]]
    checks = {p.identity: _check(p, flat + [(DAYS[-1], price)]) for p, price in zip(positions, ends)}
    return analyze_holdings(positions, checks, today=TODAY,
                            benchmarks={"QQQ": flat + [(DAYS[-1], reference)]})


def test_relative_shortfall_does_not_imply_an_absolute_loss():
    result = _basket([101, 103, 104, 104], 105)
    html = view.attribution(result["horizons"]["21"], "QQQ")
    assert "AAA and BBB" in html and "75.0% of the net shortfall vs QQQ" in html
    assert "losses" not in html and "net decline" not in html
    result = _basket([80, 90, 101, 102], 85)
    html = view.attribution(result["horizons"]["21"], "QQQ")
    assert "more than the net decline" in html and "net shortfall" not in html


def test_group_move_holds_other_prices_flat():
    result = _basket([100, 100, 100, 100], 100)
    html = view.stress(result, ["AAA", "BBB", "BBB"])
    assert "AAA + BBB" in html and "−$40.00" in html and "−10.00%" in html and "−$80.00" in html
    assert "AAA + BBB" not in view.stress(result, ["AAA", "BBB", "CCC", "DDD"])


def test_drawdown_is_measured_from_prior_high_even_after_recovery():
    bars = [(d, 100) for d in DAYS[:-3]] + list(zip(DAYS[-3:], (120, 90, 130)))
    checks = {p.identity: _check(p, bars) for p in (A, B)}
    result = _review(checks, benchmarks={"SPY": bars, "QQQ": bars[1:]})
    refs = result["horizons"]["21"]["benchmarks"]
    for row in (result["totals"], *result["positions"], refs["SPY"]):
        assert row["drawdown_pct"] == pytest.approx(-25)
        assert row["volatility_pct"] == pytest.approx(result["totals"]["volatility_pct"])
    assert refs["QQQ"]["drawdown_pct"] is refs["QQQ"]["volatility_pct"] is None
    assert view.performance(result).count("−25.00%") == 4


@pytest.mark.parametrize("basis", [100, 0, None])
@pytest.mark.parametrize("priced", [False, True])
def test_unrealized_change_distinguishes_missing_prices_from_missing_basis(basis, priced):
    position = Position(A.ticker, A.sec_cik, 1.5, basis)
    profile = PositionProfile((position,), DAYS[0], True, (), "revision")
    result = analyze_holdings(profile.positions, _prices() if priced else {}, today=TODAY)
    if not priced:
        assert result["totals"]["value"] is result["totals"]["pnl"] is None
    for html in (view.overview(result), printable_review(result, {}, profile).decode()):
        assert ("Incomplete cost basis" in html) == (basis is None)
        if not priced and basis is not None:
            assert "Check USD closing prices" in html
        if priced and basis == 0:
            assert "+$180.00" in html and "Zero cost basis" in html
        if priced and basis == 100:
            assert "+$30.00" in html and "+20.00%" in html


def test_different_closing_dates_withhold_totals_even_with_complete_costs():
    checks = _prices()
    checks[B.identity] = _check(B, checks[B.identity]["closes"][:-1])
    result = _review(checks)
    assert all(row["pnl"] is not None for row in result["positions"])
    assert result["totals"]["pnl"] is None
    html = view.overview(result)
    assert "Check USD closing prices" in html and "Incomplete cost basis" not in html


def test_review_is_self_contained_and_escapes_external_labels():
    result = _review(_prices())
    profile = PositionProfile((A, B), DAYS[0], False, (), "private-revision-id")
    html = printable_review(result, {}, profile, provenance=("Source <script>alert(0)</script>",),
                            warnings=("Missing <b>record</b> & history",)).decode()
    assert "<li>Missing &lt;b&gt;record&lt;/b&gt; &amp; history</li>" in html
    historical = printable_review(dict(result, historical=True), {}, profile, warnings=("Later issue",)).decode()
    assert "Later issue" not in historical and "Verification issues" not in historical
    assert html.startswith("<!doctype html>") and html.endswith("</html>")
    assert "default-src 'none'" in html and "<script>" not in html and "Source &lt;script&gt;" in html
    assert "private-revision-id" not in html and "unconfirmed positions" in html
    assert "$525.00" in html and "+$25.00" in html and "−$105.00" in html
    assert "Max drawdown" in html and "Check benchmark prices" in html and DAYS[-1] in html


def test_latest_issuer_check_wins_over_older_replay():
    earlier = dict(observed_at="2026-04-09T12:00:00Z")
    later = dict(observed_at="2026-05-12T12:00:00Z")
    for current, replay in ((earlier, later), (later, earlier)):
        state = {"personal-sec-filings:local": (None, [dict(status="checked", _filing_inventory=current,
                                                           ticker=A.ticker, sec_cik=A.sec_cik)])}
        assert _inventories(state, [A], {A.identity: replay, B.identity: replay}) == {A.identity: later}
