"""Compare only the two fixed stock mixes supported by the same 22 closes."""

from dataclasses import replace
import re
from statistics import pstdev
from types import SimpleNamespace

import pytest

from src.holdings_analytics import analyze_holdings
from src.holdings_profile import PositionSnapshot, load_position_profile, save_positions
from src.holdings_risk import render_holdings_risk
from test_holdings_analytics import A, B, DAYS, TODAY, _check
from test_holdings_review_ui import _DAYS, _html, _open, _section
from test_holdings_risk import C, D, _checks, _review

pytest_plugins = ("test_holdings_review_ui",)


def _mix(result, checks, earlier, *, changes=True, today=TODAY):
    output = []
    stream = SimpleNamespace(html=output.append, caption=output.append)
    window = {"opening": earlier, "changes": [("date", A.identity, "Added")] if changes else []}
    render_holdings_risk(stream, result, confirmed=True, opening_window=window, checks=checks, today=today)
    return " ".join(output).partition("Risk at opening and latest shares")[2]


def _weight_rows(html, label="Stock weight changes over 21 sessions"):
    body = html.partition(f'aria-label="{label}"')[2].split("</table>")[0]
    return [re.findall(r"<t[hd][^>]*>([^<]*)</t[hd]>", row) for row in re.findall("<tr>(.*?)</tr>", body)][1:]


def test_linked_concentration_compares_both_mixes_at_each_close_with_an_upper_bound_for_departed_names():
    from decimal import Decimal
    from src.holdings_risk import _linked_concentration

    def values(a, b, c, **other):
        return {k: Decimal(v) for k, v in dict(AAA=a, BBB=b, CCC=c, **other).items()}

    # The opening mix contains a former name with no current link. Treat it as linked for each upper bound.
    first = values(65, 10, 5, OLD=20)
    last = values(40, 25, 20, DDD=15)
    opening = dict.fromkeys(DAYS, first)
    latest = dict.fromkeys(DAYS, last)
    groups = [("#1", {"BBB", "CCC"}), ("#2", {"CCC", "DDD"}), ("Two or more", {"CCC"})]
    rows = _linked_concentration(DAYS, (opening, latest), groups)
    # CCC rises from 5% to 20%, which the former position's 20% could explain, so it has no row.
    assert len(rows) == 4 and all(r[0] in ("#1", "#2") for r in rows)
    assert rows[0] == ("#1", "Largest", "22 of 22", DAYS[0], "65.00% → 40.00%", "35.00%", "45.00%", "+10.00 pp")
    assert rows[1][4] == "85.00% → 65.00%"
    # A bigger gap on two middle closes uses the first date. Equal displayed percentages are held.
    latest[DAYS[4]] = latest[DAYS[7]] = values(35, 25, 25, DDD=15)
    latest[DAYS[-1]] = values(45, 15, "20.001", DDD="19.999")
    rows = _linked_concentration(DAYS, (opening, latest), groups)
    assert rows[0][2:4] == ("21 of 22", DAYS[4]) and rows[0][-1] == "+15.00 pp"
    assert not _linked_concentration(DAYS, (opening, opening), groups)


def test_reprice_the_opening_sheet_before_explaining_dilution_from_another_stock():
    # Equal opening weights. AAA doubles in price, BBB's quantity subsequently quadruples.
    a, b = (replace(p, shares=1) for p in (A, B))
    opening = PositionSnapshot((a, b), DAYS[0], True)
    checks = {p.identity: dict(_check(p, [(day, 200 if p == a and day == DAYS[-1] else 100)
                                         for day in DAYS]), last_split=None) for p in (a, b)}
    result = analyze_holdings((a, replace(b, shares=4)), checks, today=TODAY, positions_as_of=DAYS[-1])
    html = _mix(result, checks, opening)
    assert _weight_rows(html) == [
        ["AAA", "Unchanged", "50.00%", "+16.67 pp", "−33.33 pp", "33.33%", "−16.67 pp"],
        ["BBB", "More", "50.00%", "−16.67 pp", "+33.33 pp", "66.67%", "+16.67 pp"],
    ]
    assert "unchanged shares" in html


def test_share_mix_can_reverse_risk_trends_without_changing_the_two_windows():
    a, b, c = (replace(p, shares=1) for p in (A, B, C))
    opening = PositionSnapshot((a, b), DAYS[0], True)
    # The first shared fall is outside the twenty returns. Only the removed stock falls
    # in the earlier window and only the added one falls in the latest window.
    paths = {a: [400, 100] + [60] * 20, b: [100] * 22, c: [400] + [100] * 11 + [80] * 10}
    checks = {p.identity: dict(_check(p, list(zip(DAYS, prices, strict=True))), last_split=None)
              for p, prices in paths.items()}
    result = analyze_holdings((b, c), checks, today=TODAY, positions_as_of=DAYS[-1])
    title = "Risk trends at opening and latest shares"
    html = _mix(result, checks, opening)
    assert _weight_rows(html, title) == [
        ["Daily volatility", "6.00% → 0.00%", "−6.00 pp", "0.00% → 3.00%", "+3.00 pp"],
        ["Max drawdown", "−20.00% → 0.00%", "+20.00 pp", "0.00% → −10.00%", "−10.00 pp"],
        ["Down sessions", "1 of 10 → 0 of 10", "−1", "0 of 10 → 1 of 10", "+1"],
        ["Average return on down sessions", "−20.00% → —", "—", "— → −10.00%", "—"],
    ]
    assert "Opposite trends · Daily volatility, Max drawdown, Down sessions" in html
    volatility = _weight_rows(html, "Daily volatility trend by holding")
    assert volatility == [
        ["AAA", "6.00 pp → —", "—", "— → 0.00 pp", "—"],
        ["BBB", "0.00 pp → —", "—", "— → 0.00 pp", "—"],
        ["CCC", "0.00 pp → —", "—", "— → 3.00 pp", "—"],
        ["Stocks", "6.00% → 0.00%", "−6.00 pp", "0.00% → 3.00%", "+3.00 pp"],
    ]
    declines = _weight_rows(html, "Max drawdown trend by holding")
    assert declines[0] == ["Peak to trough", f"{DAYS[1]} to {DAYS[2]} → —", "—",
                           f"— → {DAYS[11]} to {DAYS[12]}", "—"]
    assert declines[1] == ["AAA", "−20.00 pp → —", "—", "— → 0.00 pp", "—"]
    assert declines[3] == ["CCC", "0.00 pp → —", "—", "— → −10.00 pp", "—"]
    assert "Average return on down sessions trend by holding" not in html
    assert f"{DAYS[1]} to {DAYS[11]}" in html and f"{DAYS[11]} to {DAYS[-1]}" in html
    assert title not in _mix(result, checks, opening, changes=False)
    checks[a.identity]["closes"].pop(8)
    assert title not in _mix(result, checks, opening)


def test_opposite_average_losses_use_each_mix_and_only_its_own_down_days():
    a, b = (replace(p, shares=1) for p in (A, B))
    opening = PositionSnapshot((a,), DAYS[0], True)
    paths = {a: [100, 100, 80] + [100] * 9 + [90] * 10,
             b: [100, 100, 90] + [100] * 9 + [80] * 10}
    checks = {p.identity: dict(_check(p, list(zip(DAYS, prices, strict=True))), last_split=None)
              for p, prices in paths.items()}
    result = analyze_holdings((b,), checks, today=TODAY, positions_as_of=DAYS[-1])
    html = _mix(result, checks, opening)
    rows = _weight_rows(html, "Risk trends at opening and latest shares")
    assert rows[-1] == ["Average return on down sessions", "−20.00% → −10.00%", "+10.00 pp",
                        "−10.00% → −20.00%", "−10.00 pp"]
    assert rows[-2][2] == rows[-2][4] == "0"
    assert "Max drawdown, Average return on down sessions" in html
    detail = _weight_rows(html, "Average return on down sessions trend by holding")
    assert detail == [
        ["AAA", "−20.00 pp → −10.00 pp", "+10.00 pp", "0.00 pp → 0.00 pp", "0.00 pp"],
        ["BBB", "0.00 pp → 0.00 pp", "0.00 pp", "−10.00 pp → −20.00 pp", "−10.00 pp"],
        ["Stocks", "−20.00% → −10.00%", "+10.00 pp", "−10.00% → −20.00%", "−10.00 pp"],
    ]
    assert _weight_rows(html, "Max drawdown trend by holding")[1][-1] == "0.00 pp"
    assert _weight_rows(html, "Daily volatility trend by holding")[0][2].startswith("−")


def test_reversal_breakdown_preserves_offsets_and_reconciles_at_each_share_count():
    a, b = (replace(p, shares=1) for p in (A, B))
    opening = PositionSnapshot((replace(a, shares=3), b), DAYS[0], True)
    paths = {a: [100, 100, 60] + [100] * 9 + [110] * 10,
             b: [100, 100, 110] + [100] * 9 + [60] * 10}
    checks = {p.identity: dict(_check(p, list(zip(DAYS, prices, strict=True))), last_split=None)
              for p, prices in paths.items()}
    result = analyze_holdings((a, replace(b, shares=3)), checks, today=TODAY, positions_as_of=DAYS[-1])
    html = _mix(result, checks, opening)
    contributions = _weight_rows(html, "Max drawdown trend by holding")[1:]
    assert contributions == [
        ["AAA", "−30.00 pp → +7.50 pp", "+37.50 pp", "−10.00 pp → +2.50 pp", "+12.50 pp"],
        ["BBB", "+2.50 pp → −10.00 pp", "−12.50 pp", "+7.50 pp → −30.00 pp", "−37.50 pp"],
        ["Stocks", "−27.50% → −2.50%", "+25.00 pp", "−2.50% → −27.50%", "−25.00 pp"],
    ]
    assert _weight_rows(html, "Average return on down sessions trend by holding") == contributions


def test_share_mix_volatility_keeps_removed_offsets_and_the_changing_weight_of_an_unchanged_holding():
    a, b, c = (replace(p, shares=1) for p in (A, B, C))
    opening = PositionSnapshot((a, b), DAYS[0], True)
    label = "Daily volatility by share mix"

    def compare(last, *, missing=False):
        checks = {p.identity: dict(_check(p, [(day, start) for day in DAYS[:-1]] + [(DAYS[-1], end)]),
                                   last_split=None)
                  for p, start, end in ((a, 100, last), (b, 100, 90), (c, 200, 260))}
        result = analyze_holdings((b, c), checks, today=TODAY, positions_as_of=DAYS[-1])
        if missing:
            checks[a.identity]["closes"].pop(1)
        return _weight_rows(_mix(result, checks, opening), label)

    # Only the last return moves. Each percentage point on that date contributes sqrt(20)/21.
    assert compare(120) == [
        ["AAA", "Removed", "2.13 pp", "0.00 pp", "−2.13 pp"],
        ["BBB", "Unchanged", "−1.06 pp", "−0.71 pp", "+0.35 pp"],
        ["CCC", "Added", "0.00 pp", "4.26 pp", "+4.26 pp"],
        ["Stocks", "—", "1.06%", "3.55%", "+2.48 pp"],
    ]
    flat = compare(110)
    assert all(row[2] == row[4] == "—" for row in flat[:-1])
    assert flat[-1] == ["Stocks", "—", "0.00%", "3.55%", "+3.55 pp"]
    assert not compare(120, missing=True)


def test_drawdown_dates_from_each_mix_can_show_opposite_returns_and_keep_added_and_sold_stocks():
    a, b, c = (replace(p, shares=1) for p in (A, B, C))
    opening = PositionSnapshot((a, b), DAYS[0], True)
    old_prices = [100, 140, 80, 120, 140]
    new_prices = [100, 100, 125, 150, 75]

    def compare(first, last, *, gap=False):
        checks = {}
        for security, levels in ((a, first), (b, [100]), (c, last)):
            prices = levels + [levels[-1]] * (len(DAYS) - len(levels))
            checks[security.identity] = dict(_check(security, list(zip(DAYS, prices, strict=True))), last_split=None)
        result = analyze_holdings((b, c), checks, today=TODAY, positions_as_of=DAYS[-1])
        if gap:
            checks[a.identity]["closes"].pop(1)
        return _mix(result, checks, opening)

    html = compare(old_prices, new_prices)
    duration = "Closes below each basket’s running high"
    assert _weight_rows(html, duration) == [
        ["Opening shares", "−25.00%", "2", "2", DAYS[1], DAYS[4], "0"],
        ["Latest shares", "−30.00%", "18", "18", DAYS[3], "Still below", "18"]]
    assert _weight_rows(html, f"Opening mix drawdown · {DAYS[1]} to {DAYS[2]}") == [
        ["AAA", "−25.00 pp", "0.00 pp", "+25.00 pp"],
        ["BBB", "0.00 pp", "0.00 pp", "0.00 pp"],
        ["CCC", "0.00 pp", "+12.50 pp", "+12.50 pp"],
        ["Stocks", "−25.00%", "+12.50%", "+37.50 pp"],
    ]
    assert _weight_rows(html, f"Latest mix drawdown · {DAYS[3]} to {DAYS[4]}")[-1] == [
        "Stocks", "+9.09%", "−30.00%", "−39.09 pp"]
    label = "Opposite daily returns at opening and latest shares"
    assert _weight_rows(html, label) == [
        [DAYS[4], "+9.09%", "−30.00%", "−39.09 pp", "CCC", "−30.00 pp", "−9.09 pp"],
        [DAYS[2], "−25.00%", "+12.50%", "+37.50 pp", "AAA", "+25.00 pp", "+12.50 pp"],
    ]
    assert "Gain to loss · 1" in html and "Loss to gain · 1" in html
    shared = compare([140, 140, 80], [120, 120, 100])
    assert _weight_rows(shared, f"Both mixes · {DAYS[1]} to {DAYS[2]}")[-1] == [
        "Stocks", "−25.00%", "−9.09%", "+15.91 pp"]
    assert "Opening mix drawdown" not in shared and "Latest mix drawdown" not in shared
    one = compare([100], new_prices)
    assert _weight_rows(one, duration)[0] == ["Opening shares", "No decline", "0", "0", "—", "—", "0"]
    assert duration not in compare([100], [110])
    assert duration not in compare(old_prices, new_prices, gap=True)
    assert "Opening mix drawdown" not in one and "Latest mix drawdown" in one
    assert label not in one and label not in compare(old_prices, new_prices, gap=True)
    assert "same drawdown dates" not in compare([100], [110])
    assert "same drawdown dates" not in compare(old_prices, new_prices, gap=True)


def test_first_limit_crossings_use_their_own_high_and_distinct_dates_before_the_worst_loss():
    from decimal import Decimal
    from src.holdings_risk import _mix_drawdowns

    def path(name, levels):
        full = levels + [levels[-1]] * (len(DAYS) - len(levels))
        return {day: {name: Decimal(amount)} for day, amount in zip(DAYS, full, strict=True)}

    opening = path("OLD", [100, 100, 96, 80, 101])
    latest = dict(reversed(path("NEW", [100, 110, 121, 117, 100]).items()))
    html = _mix_drawdowns(DAYS, [opening, latest], drawdown_limit="3")
    assert _weight_rows(html, f"Opening shares · First limit crossing · {DAYS[1]} to {DAYS[2]}") == [
        ["NEW", "0.00 pp", "+10.00 pp", "+10.00 pp"],
        ["OLD", "−4.00 pp", "0.00 pp", "+4.00 pp"],
        ["Stocks", "−4.00%", "+10.00%", "+14.00 pp"]]
    assert _weight_rows(html, f"Latest shares · First limit crossing · {DAYS[2]} to {DAYS[3]}")[-1] == [
        "Stocks", "−16.67%", "−3.31%", "+13.36 pp"]
    assert _weight_rows(html, f"Opening mix drawdown · {DAYS[1]} to {DAYS[3]}")[-1][1] == "−20.00%"
    assert _weight_rows(html, f"Latest mix drawdown · {DAYS[2]} to {DAYS[4]}")[-1][2] == "−17.36%"
    equal = _mix_drawdowns(DAYS, [opening, opening], drawdown_limit="4")
    assert equal.count("<table ") == 2
    assert "Both · First limit crossing" in equal
    assert "First limit crossing" not in _mix_drawdowns(DAYS, [opening, latest], drawdown_limit="20")


def test_shared_drawdown_combines_dollar_moves_before_rounding_and_keeps_offsets():
    from decimal import Decimal
    from src.holdings_risk import _mix_drawdowns

    def basket(n):
        start = {"AAA": 20 * n, "BBB": 20 * n, "CCC": 60}
        later = {"AAA": Decimal("19.996") * n, "BBB": Decimal("19.996") * n, "CCC": Decimal("60.001")}
        return {d: start if d == DAYS[0] else later for d in DAYS}

    groups = {"#1 + #2 · AAA, BBB": ("AAA", "BBB"), "Unlinked · CCC": ("CCC",)}
    html = _mix_drawdowns(DAYS, [basket(1), basket(2)], groups=groups)
    assert html.count("<table ") == 1
    rows = _weight_rows(html, f"Business links · Both mixes · {DAYS[0]} to {DAYS[1]}")
    assert rows[0] == ["#1 + #2 · AAA, BBB", "−0.01 pp", "−0.01 pp", "down &lt;0.005 pp"]
    assert rows[1][1:3] == ["up &lt;0.005 pp", "up &lt;0.005 pp"]
    assert rows[-1][:3] == ["Stocks", "−0.01%", "−0.01%"]


def test_daily_reversals_group_tied_contributions_and_do_not_turn_a_flat_day_into_a_loss():
    a, b = (replace(p, shares=n) for p, n in ((A, 3), (B, 1)))
    opening = PositionSnapshot((a, b), DAYS[0], True)
    latest = (replace(a, shares=1), replace(b, shares=3))
    checks = {p.identity: dict(_check(p, [(day, 100) for day in DAYS[:-2]] +
                                      [(DAYS[-2], price), (DAYS[-1], end)]), last_split=None)
              for p, price, end in ((a, 110, 111), (b, 90, 87))}
    result = analyze_holdings(latest, checks, today=TODAY, positions_as_of=DAYS[-1])
    # Opposite returns on the first move. The opening basket is then exactly flat.
    html = _mix(result, checks, opening)
    assert _weight_rows(html, "Opposite daily returns at opening and latest shares") == [
        [DAYS[-2], "+5.00%", "−5.00%", "−10.00 pp", "AAA, BBB", "−10.00 pp", "0.00 pp"]]
    assert "Gain to loss · 1" in html and "Loss to gain · 0" in html


def test_new_and_removed_names_remain_in_their_own_denominators():
    opening = PositionSnapshot((A,), DAYS[0], True)
    checks = {p.identity: dict(_check(p, [(day, 10 + i) for i, day in enumerate(DAYS)]), last_split=None)
              for p in (A, B)}
    result = analyze_holdings((B,), checks, today=TODAY, positions_as_of=DAYS[-1])
    assert _weight_rows(_mix(result, checks, opening)) == [
        ["AAA", "Removed", "100.00%", "0.00 pp", "−100.00 pp", "0.00%", "−100.00 pp"],
        ["BBB", "Added", "0.00%", "0.00 pp", "+100.00 pp", "100.00%", "+100.00 pp"],
    ]
    checks[A.identity]["closes"].pop(3)
    assert "Stock weight changes" not in _mix(result, checks, opening)


def test_linked_exposure_keeps_exits_and_entrants_in_their_respective_stock_totals():
    from datetime import datetime, time, timezone
    from src.holdings_risk import render_linked_weights
    from src.holdings_scenarios import _scenario, scenario_history

    a, b, c, d = (replace(p, shares=1) for p in (A, B, C, D))
    opening = PositionSnapshot((a, b, c), DAYS[0], True)
    latest = PositionSnapshot((a, b, replace(d, shares=2)), DAYS[-1], True)
    checks = {p.identity: dict(_check(p, [(day, 200 if p == a and day == DAYS[-1] else 100)
                                         for day in DAYS]), last_split=None) for p in (a, b, c, d)}
    result = analyze_holdings(latest.positions, checks, today=TODAY, positions_as_of=DAYS[-1])
    now = datetime.combine(TODAY, time(22), timezone.utc)

    def render(first=opening, last=latest):
        output = []
        stream = SimpleNamespace(html=output.append, caption=output.append)
        groups = [("In any selection", [a.ticker, b.ticker]), ("In two or more", [a.ticker])]
        baskets = render_linked_weights(stream, (first, last), groups, checks, now, result)
        if baskets:
            scenario = _scenario(result, {a.identity: "-20", b.identity: "10", d.identity: "0"})
            output.append(scenario_history(scenario, baskets, result["horizons"]["21"]))
        return "".join(output)

    # AAA doubles. Replacing unlinked CCC with twice as much DDD then dilutes both groups.
    html = render()
    assert _weight_rows(html, "Linked stock weights over 21 sessions") == [
        ["In any selection", "AAA, BBB", "66.67%", "+8.33 pp", "−15.00 pp", "60.00%", "−6.67 pp"],
        ["In two or more", "AAA", "33.33%", "+16.67 pp", "−10.00 pp", "40.00%", "+6.67 pp"],
    ]
    title = "Same scenario over 21 sessions"
    rows = _weight_rows(html, title)
    assert rows[0] == ["Stocks", "—", "−3.33%", "−4.17 pp", "−7.50%", "+1.50 pp", "−6.00%", "−2.67 pp"]
    assert rows[1] == ["AAA", "−20.00%", "−6.67 pp", "−3.33 pp", "−10.00 pp", "+2.00 pp", "−8.00 pp", "−1.33 pp"]
    assert rows[2] == ["BBB", "+10.00%", "+3.33 pp", "−0.83 pp", "+2.50 pp", "−0.50 pp", "+2.00 pp", "−1.33 pp"]
    assert "CCC" in html and "DDD" in html
    for provisional in (render(first=replace(opening, confirmed=False)), render(last=replace(latest, confirmed=False))):
        assert "confirmed positions" in provisional and title not in provisional
    checks[c.identity]["closes"].pop(2)
    partial = render()
    assert "Linked weight change unavailable" in partial and title not in partial


def test_opening_and_latest_concentration_treat_decimal_ties_consistently():
    earlier = (replace(A, shares=3), replace(B, shares=1), C, D)
    later = (replace(A, shares=6), *earlier[1:])
    checks = {p.identity: dict(_check(p, [(day, price) for day in DAYS]), last_split=None)
              for p, price in zip(earlier, (.10, .30, .10, .20), strict=True)}
    result = analyze_holdings(later, checks, today=TODAY, positions_as_of=DAYS[-1])
    html = _mix(result, checks, PositionSnapshot(earlier, DAYS[0], True))
    assert "1 of AAA, BBB (tied)" in html and "AAA + BBB" in html
    assert all(s in html for s in ("30.00%", "46.15%", "+16.15 pp"))
    assert "Top two closing weight" in html
    assert all(s in html for s in ("60.00%", "69.23%", "+9.23 pp"))


def test_same_closing_prices_isolate_mix_effect_and_compare_two_full_return_paths():
    checks = _checks()
    early = PositionSnapshot((B,), DAYS[0], False)
    html = _mix(_review(checks), checks, early)
    sigma_before = pstdev([0., 20., 100 * .8 / 24, -100 * .8 / 24.8] + [0.] * 17)
    sigma_after = pstdev([100 / 3, -20., -5., 100 * 16 / 304] + [0.] * 17)
    assert "Opening · 1 stock" in html and "Latest · 4 stocks" in html and "Provisional" in html
    assert f"{sigma_before:.2f}%" in html and f"{sigma_after:.2f}%" in html
    assert "−3.23%" in html and "−24.00%" in html and "−20.77 pp" in html
    assert "Current drawdown" in html and "−20.00%" in html and "−16.77 pp" in html
    assert "100.00%" in html and "37.50%" in html and "−62.50 pp" in html
    assert "Top two closing weight" not in html
    assert "BBB" in html and f"{DAYS[0]} to {DAYS[-1]}" in html
    assert not _mix(_review(checks), checks, early, changes=False)


@pytest.mark.parametrize("ticker, cik, later", [
    ("OLD", A.sec_cik, "AAA"), ("AAA", "0000000007", "AAA"), ("AA.A", "0000000007", "AA-A"),
])
def test_symbol_or_issuer_ambiguity_is_not_a_sale_and_purchase(ticker, cik, later):
    from src.holdings_analytics import opening_return
    from src.holdings_value_change import compare_values

    old = replace(A, ticker=ticker, sec_cik=cik)
    new = replace(A, ticker=later)
    checks = {p.identity: dict(_check(p, [(day, 80 + i) for i, day in enumerate(DAYS)]), last_split=None)
              for p in (old, new, B)}
    if "." in old.ticker:
        checks[old.identity]["price_url"] = checks[new.identity]["price_url"]
    opening = PositionSnapshot((old, B), DAYS[0], True)
    latest = PositionSnapshot((new, B), DAYS[-1], True)
    result = analyze_holdings(latest.positions, checks, today=TODAY, positions_as_of=latest.as_of)
    value, reason = opening_return(opening, result, "21", checks, today=TODAY)
    assert value is None and "issuer" in reason
    assert "Comparison unavailable" in _mix(result, checks, opening)
    change = compare_values(opening, latest, checks, today=TODAY)
    assert not change["totals"] and [r["identity"] for r in change["rows"]] == [B.identity]
    assert {key for key, _ in change["missing"]} == {old.identity, new.identity}


@pytest.mark.parametrize("fault", ["gap", "unverified", "issuer", "newer", "split", "missing", "changed price"])
def test_unsupported_opening_mix_is_never_reduced_to_the_current_intersection(fault):
    checks = _checks()
    result = analyze_holdings((B,), checks, today=TODAY, positions_as_of=DAYS[-1])
    early = PositionSnapshot((A, B), DAYS[0], True)
    if fault == "gap":
        checks[A.identity]["closes"].pop(7)
    elif fault == "unverified":
        del checks[A.identity]["last_split"]
    elif fault == "issuer":
        early = replace(early, positions=(replace(B, sec_cik=A.sec_cik),))
        checks[early.positions[0].identity] = checks[B.identity]
    elif fault == "newer":
        early = replace(early, as_of=DAYS[1])
    elif fault == "split":
        checks[A.identity]["last_split"] = DAYS[2]
    elif fault == "missing":
        del checks[A.identity]
    else:
        checks[B.identity]["closes"][1] = (DAYS[1], 24)
    html = _mix(result, checks, early)
    assert "Comparison unavailable" in html and "Opening ·" not in html


def test_expired_checks_retain_the_historical_label_and_require_the_removed_stock():
    from test_holdings_replay import LATER, _expire

    checks = _expire(_checks())
    early = PositionSnapshot((A, B), DAYS[0], True)
    result = analyze_holdings((B,), checks, today=LATER, historical=True, positions_as_of=DAYS[-1])
    html = _mix(result, checks, early, today=LATER)
    assert "Historical" in html and "Opening · 2 stocks" in html and "Latest · 1 stock" in html
    checks[A.identity]["original_price_status"] = "unavailable"
    assert "Comparison unavailable" in _mix(result, checks, early, today=LATER)


def test_custom_stress_replays_confirmed_positions_and_withholds_history_alone_on_a_gap(tmp_path, portfolio):
    tracked, checks = portfolio
    for row in checks.values():
        row["last_split"] = None
    initial = load_position_profile("local", tracked, project_root=tmp_path)
    first, *others = initial.positions
    opening = save_positions("local", tracked, initial.positions, project_root=tmp_path,
                             as_of=_DAYS[0], revision=initial.revision)
    latest = save_positions("local", tracked, (replace(first, shares=4), *others), project_root=tmp_path,
                            as_of=_DAYS[-3], revision=opening.revision)
    app = _open(tmp_path)
    _section(app, "Stress test")
    title = "Same scenario over 21 sessions"
    assert title not in _html(app)
    for field in app.text_input:
        if field.label.endswith(" move (%)"):
            field.set_value("-20" if field.label.startswith(first.ticker) else "0")
    app.run()
    rows = _weight_rows(_html(app), title)
    assert not app.exception and len(rows) == 5
    # The first stock represents 100/1200, then 121/1410, and finally 484/1773.
    assert rows[0] == ["Stocks", "—", "−1.67%", "−0.05 pp", "−1.72%", "−3.74 pp", "−5.46%", "−3.79 pp"]
    app.slider(key="hp-shock").set_value(-100).run()
    assert _weight_rows(_html(app), title) == rows
    checks[first.identity]["closes"].pop(1)
    app.run()
    assert title not in _html(app) and "Simultaneous price changes" in _html(app)
    assert load_position_profile("local", tracked, project_root=tmp_path) == latest


@pytest.mark.parametrize("confirmed", [True, False])
def test_stress_dates_first_crossing_of_current_drawdown_limit_only_with_complete_history(tmp_path, portfolio, confirmed):
    from src.holdings_alert_rules import load_rules, save_rules

    tracked, checks = portfolio
    for row in checks.values():
        row["last_split"] = None
    initial = load_position_profile("local", tracked, project_root=tmp_path)
    first, *others = initial.positions
    opening = save_positions("local", tracked, initial.positions, project_root=tmp_path,
                             as_of=_DAYS[0], revision=initial.revision, confirmed=confirmed)
    latest = save_positions("local", tracked, (replace(first, shares=4), *others), project_root=tmp_path,
                            as_of=_DAYS[-3], revision=opening.revision)
    checks[first.identity]["closes"][1] = (_DAYS[1], 80)
    save_rules(tmp_path, latest.revision, None, {"drawdown": "2"}, {})
    original = load_rules(tmp_path)
    app = _open(tmp_path)
    _section(app, "Stress test")
    html = _html(app)
    rows = _weight_rows(html, "Closes below each basket’s running high")
    assert len(rows) == 2
    if confirmed:
        assert "First decline above 2.00%" in html
        assert [r[-1] for r in rows] == ["Never", _DAYS[1]]
        assert "Latest shares · First limit crossing" in html
    else:
        assert "Provisional" in html and "First decline above" not in html
        assert "First limit crossing" not in html
    checks[first.identity]["closes"].pop(1)
    app.run()
    assert not app.exception and "First decline above" not in _html(app)
    assert load_rules(tmp_path) == original
    assert load_position_profile("local", tracked, project_root=tmp_path) == latest


def test_stress_panel_compares_only_saved_quantities_and_never_applies_the_shock(tmp_path, portfolio):
    tracked, checks = portfolio
    for row in checks.values():
        row["last_split"] = None
    sheet = load_position_profile("local", tracked, project_root=tmp_path)
    first, *others = sheet.positions
    saved = save_positions("local", tracked, (replace(first, shares=4), *others), project_root=tmp_path,
                           as_of=_DAYS[-3], revision=sheet.revision)
    app = _open(tmp_path)
    _section(app, "Stress test")
    html = _html(app)
    assert "Risk at opening and latest shares" in html and "Provisional" in html
    weights = _weight_rows(html)
    volatility = _weight_rows(html, "Daily volatility by share mix")
    trends = _weight_rows(html, "Risk trends at opening and latest shares")
    assert len(trends) == 4 and "Opposite trends" not in html
    assert len(volatility) == 5 and volatility[0][1] == "More"
    assert len(weights) == 4 and weights[0][1] == "More"
    assert "42.84%" in html and "34.07%" in html
    app.slider(key="hp-shock").set_value(-65).run()
    assert not app.exception and "42.84%" in _html(app) and "34.07%" in _html(app)
    assert _weight_rows(_html(app)) == weights
    assert _weight_rows(_html(app), "Daily volatility by share mix") == volatility
    assert _weight_rows(_html(app), "Risk trends at opening and latest shares") == trends
    assert load_position_profile("local", tracked, project_root=tmp_path) == saved
