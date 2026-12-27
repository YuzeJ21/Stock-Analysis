"""Reconcile saved stock values without inferring trades, cash flows or investment returns."""

from datetime import date
from decimal import Decimal, localcontext

from src.company_sec_online_preview import _iso_date
from src.holdings_analytics import _checked_prices, checked_session_prices, opening_paths
from src.holdings_profile import Position, PositionSnapshot, ambiguous_position_ids, position_windows
from src.holdings_review import money
from src.holdings_scenarios import _hold
from src.holdings_sessions import adjacent_session, supported_year, trading_day, trailing_sessions


def _price_day(iso):
    day = date.fromisoformat(iso)
    if not supported_year(day):
        return None
    if not trading_day(day):
        day = adjacent_session(day, -1)
    return day.isoformat() if day else None


def current_mix_prices(result, checks, now, confirmed):
    if confirmed is not True:
        return {}, "Confirm the positions in Setup."
    if _hold(result):
        return {}, "Verify the position date, current USD closes and split history for every stock."
    series = {}
    total = result["totals"]["value"]
    for row in result["positions"]:
        stock = Position(row["ticker"], row["sec_cik"], row["shares"])
        prices, issue = checked_session_prices(stock, checks.get(stock.identity), result["positions_as_of"], now)
        if issue:
            return {}, f"{stock.ticker} · {issue}"
        if (prices.index[-1] != result["as_of"] or prices.iloc[-1] != row["close"]
                or row["weight_pct"] != row["value"] / total * 100):
            return {}, f"{stock.ticker} · Prices or weights changed. Reopen Portfolio review."
        series[stock.ticker] = prices
    return series, None


def confirmed_opening(history, result, period):
    """Require the saved history to end at the exact quantities being reviewed."""
    if not history:
        return None
    latest = history[-1]
    current = {(row["ticker"], row["sec_cik"]): row["shares"] for row in result["positions"]}
    if (not latest.confirmed or latest.as_of != result["positions_as_of"]
            or current != {p.identity: p.shares for p in latest.positions}):
        return None
    windows = position_windows(history, {period: result["horizons"][period]})
    opening = windows.get(period, {}).get("opening")
    return opening if opening and opening.confirmed and opening.positions else None


def previous_mix(history, result, checks, now):
    """Reprice the entire prior sheet, including any names removed since that close."""
    dates = trailing_sessions(_iso_date(result["as_of"]), 2)
    if not dates or result["horizons"]["1"].get("dates") != dates:
        return None
    opening = confirmed_opening(history, result, "1")
    if not opening:
        return None
    current = {(row["ticker"], row["sec_cik"]) for row in result["positions"]}
    paths, issue = opening_paths(opening, result, "1", checks, today=now.date())
    if issue:
        return None
    for stock in opening.positions:
        if stock.identity in current:
            continue
        # Exited names need a completed matching close even though they are absent from the current mix.
        prices, issue = checked_session_prices(stock, checks.get(stock.identity), opening.as_of, now)
        if issue or tuple(prices.index[-2:]) != dates:
            return None
    return dates[0], paths


def _value_row(identity, earlier_shares, later_shares, start_price, end_price):
    q0, q1 = Decimal(str(earlier_shares)), Decimal(str(later_shares))
    p0 = Decimal(str(start_price)) if start_price is not None else None
    p1 = Decimal(str(end_price))
    first = q0 * p0 if p0 is not None else Decimal(0)
    last = q1 * p1
    return dict(identity=identity, earlier=first, later=last, price_change=q0 * p1 - first,
                quantity_change=(q1 - q0) * p1, difference=last - first, start_price=p0, end_price=p1,
                earlier_shares=earlier_shares, later_shares=later_shares)


def _totals(rows):
    return {k: sum(row[k] for row in rows)
            for k in ("earlier", "later", "price_change", "quantity_change", "difference")}


def session_value_change(profile, result, checks, now):
    """Value the two confirmed mixes on consecutive closes, even if the opening save is older."""
    _, problem = current_mix_prices(result, checks, now, profile.confirmed)
    if problem or not (prior := previous_mix(profile.history, result, checks, now)):
        return None
    opening = {(ticker, path["sec_cik"]): path for ticker, path in prior[1].items()}
    closing = {(r["ticker"], r["sec_cik"]): r for r in result["positions"]}
    with localcontext() as precision:
        precision.prec = 96
        rows = []
        for key in opening | closing:
            before, after = opening.get(key), closing.get(key)
            p0, p1 = before["closes"] if before else (None, after["close"])
            rows.append(_value_row(key, before["shares"] if before else 0, after["shares"] if after else 0, p0, p1))
        return rows, _totals(rows)


def compare_values(before, after, checks, *, today):
    """Mark opening quantities to later prices, then account for changes in shares at those prices."""
    if (not isinstance(before, PositionSnapshot) or not isinstance(after, PositionSnapshot)
            or before.as_of > after.as_of or date.fromisoformat(after.as_of) > today):
        raise ValueError("Select two dated position saves in order.")
    start, end = _price_day(before.as_of), _price_day(after.as_of)
    opening = {p.identity: p for p in before.positions}
    closing = {p.identity: p for p in after.positions}
    rows, missing = [], []
    disputed = ambiguous_position_ids(opening.keys() | closing.keys())
    if not start or not end:
        reason = "The required close is outside the supported US calendar."
        return dict(start=start, end=end, rows=[], missing=[(key, reason) for key in opening | closing], totals=None)
    with localcontext() as precision:
        precision.prec = 96
        for identity, position in (opening | closing).items():
            if identity in disputed:
                missing.append((identity, "Check the ticker and SEC issuer across both position dates."))
                continue
            initial = opening.get(identity)
            final = closing.get(identity)
            quotes, problem = _checked_prices(position, checks.get(identity), today,
                                               positions_as_of=before.as_of if initial else after.as_of)
            if problem or end not in quotes or (initial and start not in quotes):
                missing.append((identity, problem or "Required close missing from the verified history."))
                continue
            rows.append(_value_row(identity, initial.shares if initial else 0, final.shares if final else 0,
                                   quotes[start] if initial else None, quotes[end]))
        totals = _totals(rows) if rows and not missing else None
    return dict(start=start, end=end, rows=rows, missing=missing, totals=totals)


def render_value_change(st, before, after, checks, *, today):
    if before.as_of == after.as_of or not (before.positions or after.positions):
        return
    report = compare_values(before, after, checks, today=today)
    st.markdown("**What changed the stock value?**")
    if not report["start"] or not report["end"]:
        st.caption("This comparison needs both closes within the 2025–2029 US trading calendar.")
        return
    st.caption(f"USD closes · {report['start']} to {report['end']}. "
               "Missing trading-day prices and known split crossings stay unavailable. "
               "The price adjustment basis is unverified. Older checks may lack split dates.")
    for sheet, close in ((before, report["start"]), (after, report["end"])):
        if sheet.as_of != close:
            st.caption(f"Markets were closed on {sheet.as_of}. That sheet uses the {close} close.")
    if not before.confirmed or not after.confirmed:
        st.caption("Estimates include a provisional position sheet.")
    if report["missing"]:
        for (ticker, cik), reason in report["missing"]:
            st.caption(f"{ticker} · CIK {cik} · {reason}")
        st.warning("Total change withheld until every holding has the required prices.")
    if not report["rows"]:
        return
    if report["totals"]:
        t = report["totals"]
        st.text(f"Total change {money(t['difference'], signed=True)}  ·  "
                f"Prices {money(t['price_change'], signed=True)}  ·  "
                f"Quantities {money(t['quantity_change'], signed=True)}")
    st.dataframe([{
        "Company": r["identity"][0], "CIK": r["identity"][1],
        "Earlier value": money(r["earlier"]), "Later value": money(r["later"]),
        "Price effect": money(r["price_change"], signed=True),
        "Share effect": money(r["quantity_change"], signed=True),
        "Difference": money(r["difference"], signed=True),
        "Earlier close": money(r["start_price"]), "Later close": money(r["end_price"]),
    } for r in report["rows"]], hide_index=True, width="stretch")
    st.caption("The price effect holds earlier shares constant. The share effect values the quantity difference "
               "at the later close. Neither establishes trade prices, realized gains or account returns. "
               "Saved quantities may include corrections. Displayed amounts are rounded.")
