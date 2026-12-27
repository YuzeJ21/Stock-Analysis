"""Matched daily stock returns, fixed across both windows, with no price requests."""

from datetime import timedelta
from statistics import pstdev

import pytest

from src.holdings_analytics import analyze_holdings
from test_holdings_analytics import A, B, DAYS, TODAY, _check
from test_holdings_risk import C, D, _checks, _render, _review


def _trend(result, *, confirmed=True):
    return _render(result, confirmed=confirmed).partition("<h4>How risk changed</h4>")[2]


def _drawdowns(html):
    return html.split('<table aria-label="Contributions to each drawdown"')[1].split("</table>")[0]


def test_pair_trends_use_disjoint_returns_and_the_full_basket_even_when_it_rose():
    paths = {
        # The extreme first shared fall must be outside both sets of ten returns.
        A: [400, 40, 36] + [40] * 9 + [36] + [40] * 9,
        B: [200, 20, 22] + [20] * 9 + [18] + [20] * 9,
        C: [30] * 12 + [45] * 10,
        D: [40] * 22,
    }
    checks = {p.identity: dict(_check(p, list(zip(DAYS, prices, strict=True))), last_split=None)
              for p, prices in paths.items()}
    html = _trend(_review(checks))
    table = html.split('<table aria-label="Pair trends"')[-1].split("</table>")[0]
    assert table.count('scope="row"') == 6
    ab = table.split(">AAA / BBB</th>")[1].split("</tr>")[0]
    # The pair lost $20 out of $300, while C added $30. End weight 200 / 330.
    assert all(v in ab for v in ("60.61%", "−1.00 → 1.00", "0 → 1", "— → −6.67 pp", "— → +3.33%"))
    flat = table.split(">AAA / DDD</th>")[1].split("</tr>")[0]
    assert flat.count("— → —") == 3 and "0 → 0" in flat
    assert "overlap" in html and "common cause" in html
    checks[C.identity]["closes"].pop(5)
    assert "Pair trends" not in _trend(_review(checks))


def test_breadth_divergence_counts_sessions_once_at_previous_weights_without_flat_stocks():
    # Earlier AAA and BBB lose $20, offset by CCC's $30 gain. In the latest window the moves reverse.
    paths = {A: [36, 40] + [36] * 10 + [40] * 10, B: [18, 20] + [18] * 10 + [20] * 10,
             C: [45, 30] + [45] * 10 + [30] * 10, D: [40] * 22}
    checks = {p.identity: dict(_check(p, list(zip(DAYS, prices, strict=True))), last_split=None)
              for p, prices in paths.items()}
    html = _trend(_review(checks))
    title = '<table aria-label="Sessions when most stock value moved against the portfolio"'
    assert title in html
    table = html.split(title)[1].split("</table>")[0]
    assert table.count('scope="row"') == 2 and DAYS[1] not in table
    first = table.split(f">{DAYS[2]}</th>")[1].split("</tr>")[0]
    last = table.split(f">{DAYS[12]}</th>")[1].split("</tr>")[0]
    assert all(s in first for s in ("AAA, BBB", "66.67%", "−6.67 pp", "CCC", "+10.00 pp", "+3.33%"))
    assert all(s in last for s in ("AAA, BBB", "58.06%", "+6.45 pp", "CCC", "−9.68 pp", "−3.23%"))
    assert "DDD" not in table
    assert "Portfolio up against declines · 1 → 0" in html and "Portfolio down against gains · 0 → 1" in html
    checks[D.identity]["closes"].pop(3)
    assert title not in _trend(_review(checks))


def test_breadth_needs_strictly_more_than_half_and_an_actual_portfolio_move():
    from decimal import Decimal
    from src.holdings_risk import _breadth_trends

    half = {"AAA": Decimal(50), "BBB": Decimal(50)}
    down = {"AAA": Decimal(48), "BBB": Decimal(51)}
    offset = {"AAA": Decimal(49), "BBB": Decimal(50)}
    # First the losing side is exactly half, then the net change is zero.
    assert not _breadth_trends(DAYS, [half] * 20 + [down, offset])
    larger = {"AAA": Decimal("50.001"), "BBB": Decimal("49.999")}
    gain = {"AAA": Decimal(49), "BBB": Decimal(52)}
    html = _breadth_trends(DAYS, [larger] * 21 + [gain])
    assert "over 50%" in html and "50.00%" not in html


def test_pairs_with_constant_return_and_declines_keep_counts_and_hold_only_correlation():
    paths = {A: [2 ** (21 - i) for i in range(22)], B: [100 - i for i in range(22)]}
    checks = {p.identity: dict(_check(p, list(zip(DAYS, prices, strict=True))), last_split=None)
              for p, prices in paths.items()}
    result = analyze_holdings((A, B), checks, today=TODAY, positions_as_of=DAYS[0])
    html = _trend(result)
    row = html.split(">AAA / BBB</th>")[1].split("</tr>")[0]
    assert "— → —" in row and "10 → 10" in row and "100.00%" in row
    assert "nan" not in row.lower()
    one = analyze_holdings((A,), {A.identity: checks[A.identity]}, today=TODAY, positions_as_of=DAYS[0])
    assert "Pair trends" not in _trend(one)


def test_risk_trend_uses_twenty_distinct_returns_and_resets_the_running_high():
    checks = _checks()
    # The first return is outside both windows. From the next close the
    # basket falls from 400 to 320 to 304, then stays flat until the end of the
    # first window. Only B moves in the final window (304 to 285 to 304).
    prices = {A: [8, 80, 40] + [32] * 19,
              B: [20, 20, 24] + [24.8] * 9 + [21] + [24.8] * 9}
    for position, values in prices.items():
        checks[position.identity] = dict(_check(position, list(zip(DAYS, values, strict=True))), last_split=None)
    result = _review(checks)
    html = _trend(result)
    assert "Earlier 10" in html and "Latest 10" in html and DAYS[0] not in html
    assert f"{DAYS[1]} to {DAYS[11]}" in html and f"{DAYS[11]} to {DAYS[-1]}" in html
    earlier = pstdev([-20., -5.] + [0.] * 8)
    recent = pstdev([-6.25, 100 * 19/285] + [0.] * 8)
    assert f"{earlier:.2f}%" in html and f"{recent:.2f}%" in html
    assert f"−{earlier - recent:.2f} pp" in html
    assert "−24.00%" in html and "−6.25%" in html and "+17.75 pp" in html
    counts = html.split(">Down sessions</th>")[1].split("</tr>")[0]
    assert all(value in counts for value in (">2 of 10<", ">1 of 10<", ">−1<"))
    means = html.split(">Average return on down sessions</th>")[1].split("</tr>")[0]
    assert all(value in means for value in ("−12.50%", "−6.25%", "+6.25 pp"))
    losses = html.split('aria-label="Contributions on portfolio down days"')[-1].split("</table>")[0]
    first = losses.split(">AAA</th>")[1].split("</tr>")[0]
    second = losses.split(">BBB</th>")[1].split("</tr>")[0]
    assert all(v in first for v in ("−15.62 pp", "0.00 pp", "+15.62 pp"))
    assert all(v in second for v in ("+3.12 pp", "−6.25 pp", "−9.38 pp"))
    assert all(v in losses for v in (">CCC</th>", ">DDD</th>", "−12.50%", "−6.25%", "+6.25 pp"))
    # In the first window A moves 125% of the basket change and B offsets
    # one quarter. In the second window B accounts for all daily volatility.
    assert f"{1.25 * earlier:.2f} pp" in html and f"−{.25 * earlier:.2f} pp" in html
    assert f"{recent:.2f} pp" in html and f"+{recent + .25 * earlier:.2f} pp" in html
    assert all(stock.ticker in html for stock in (A, B, C, D))
    drawdowns = _drawdowns(html)
    assert f"{DAYS[1]} to {DAYS[3]}" in drawdowns
    assert f"{DAYS[11]} to {DAYS[12]}" in drawdowns
    first = drawdowns.split(">AAA</th>")[1].split("</tr>")[0]
    second = drawdowns.split(">BBB</th>")[1].split("</tr>")[0]
    assert all(v in first for v in ("−30.00 pp", "0.00 pp", "+30.00 pp"))
    assert all(v in second for v in ("+6.00 pp", "−6.25 pp", "−12.25 pp"))
    assert all(v in drawdowns for v in ("−24.00%", "−6.25%", "+17.75 pp"))


def test_flat_window_has_zero_measured_volatility_but_no_attribution_or_change_in_contributions():
    html = _trend(_review(_checks()))
    assert "0.00%" in html and "−0.00" not in html and "nan" not in html.lower()
    assert "A dash in a contribution row means one period had no measurable variation" in html
    assert "−24.00%" in html and "+24.00 pp" in html
    assert "0 of 10" in html
    assert html.split(">Average return on down sessions</th>")[1].split("</tr>")[0].count("—") == 2
    assert html.split(">AAA</th>")[1].split("</tr>")[0].count("—") == 2
    breakdown = _drawdowns(html)
    assert "No decline" in breakdown and "−30.00 pp" in breakdown
    assert breakdown.split(">AAA</th>")[1].split("</tr>")[0].count("—") == 2


def test_later_drawdown_splits_a_loss_from_the_last_equal_peak_without_borrowing_the_earlier_window():
    checks = {}
    for stock, path in ((A, [.04] * 12 + [.06] + [.04] * 9), (B, [.04] * 12 + [.03] + [.02] * 9)):
        checks[stock.identity] = dict(_check(stock, list(zip(DAYS, path, strict=True))), last_split=None)
    html = _trend(analyze_holdings((A, B), checks, today=TODAY, positions_as_of=DAYS[0]))
    detail = _drawdowns(html)
    assert "No decline" in detail and f"{DAYS[12]} to {DAYS[13]}" in detail
    assert detail.count("−16.67 pp") == 2 and "−33.33%" in detail
    assert detail.split(">BBB</th>")[1].split("</tr>")[0].count("—") == 2


def test_down_sessions_ignore_offsetting_fractional_moves_and_the_excluded_first_return():
    checks = {}
    for stock, opening, alternate in ((A, .04, .08), (B, .04, .02)):
        prices = [1.] + [opening, alternate] * 10 + [opening]
        checks[stock.identity] = dict(_check(stock, list(zip(DAYS, prices, strict=True))), last_split=None)
    html = _trend(analyze_holdings((A, B), checks, today=TODAY, positions_as_of=DAYS[0]))
    assert html.count("0 of 10") == 2
    assert "Contributions to each drawdown" not in html
    assert "Contributions on portfolio down days" not in html
    assert html.split(">Average return on down sessions</th>")[1].split("</tr>")[0].count("—") == 3


def test_one_holding_has_no_duplicate_attribution_and_declining_risk_is_signed():
    path = [99., 100., 90.] + [100.] * 19
    check = dict(_check(A, list(zip(DAYS, path, strict=True))), last_split=None)
    html = _trend(analyze_holdings((A,), {A.identity: check}, today=TODAY, positions_as_of=DAYS[0]))
    assert "AAA contribution" not in html and "Daily volatility" in html
    assert "Contributions to each drawdown" not in html
    assert "Contributions on portfolio down days" not in html
    sigma = pstdev([-10, 100 / 9] + [0] * 8)
    assert f"{sigma:.2f}%" in html and f"−{sigma:.2f} pp" in html and "+10.00 pp" in html


@pytest.mark.parametrize("fault", ["gap", "split", "unverified", "newer sheet", "issuer", "mismatched path"])
def test_missing_or_inconsistent_evidence_withholds_both_windows(fault):
    checks = _checks()
    if fault == "gap":
        checks[B.identity]["closes"].pop(8)
    if fault == "split":
        del checks[A.identity]["last_split"]
    result = _review(checks)
    if fault == "unverified":
        result["history_unverified"] = True
    if fault == "newer sheet":
        result["positions_as_of"] = (TODAY + timedelta(days=1)).isoformat()
    if fault == "issuer":
        result["horizons"]["21"]["holding_paths"]["AAA"]["sec_cik"] = C.sec_cik
    if fault == "mismatched path":
        result["horizons"]["21"]["holding_paths"]["AAA"]["closes"] = (40,) * 22
    assert not _trend(result)


def test_historical_provisional_comparison_keeps_dates_and_does_not_change_with_shock():
    checks = _checks()
    for row in checks.values():
        row.update(price_status="stale", original_price_status="checked", price_success_at=DAYS[-1] + "T23:00:00Z")

    def render(move):
        result = analyze_holdings((A, B, C, D), checks, today=TODAY + timedelta(days=9), shock_pct=move,
                                  historical=True, positions_as_of=DAYS[0])
        return _render(result, confirmed=False)

    html = render(-20)
    assert html == render(25)
    assert "Historical stock risk · expired closes · Provisional estimates" in html
    assert "How risk changed" in html and f"{DAYS[11]} to {DAYS[-1]}" in html
