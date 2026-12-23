"""Reconcile saved stock values without inferring trades, cash flows or investment returns."""

from datetime import date, timedelta
from decimal import Decimal, localcontext

from src.holdings_analytics import _checked_prices
from src.holdings_profile import PositionSnapshot
from src.holdings_review import money


def _price_day(iso):
    day = date.fromisoformat(iso)
    return (day - timedelta(days=max(0, day.weekday() - 4))).isoformat()


def compare_values(before, after, checks, *, today):
    """Mark opening quantities to later prices, then account for changes in shares at those prices."""
    if (not isinstance(before, PositionSnapshot) or not isinstance(after, PositionSnapshot)
            or before.as_of > after.as_of or date.fromisoformat(after.as_of) > today):
        raise ValueError("Select two dated position saves in order.")
    start, end = _price_day(before.as_of), _price_day(after.as_of)
    opening = {p.identity: p for p in before.positions}
    closing = {p.identity: p for p in after.positions}
    rows, missing = [], []
    with localcontext() as precision:
        precision.prec = 96
        for identity, position in (opening | closing).items():
            initial = opening.get(identity)
            final = closing.get(identity)
            quotes, problem = _checked_prices(position, checks.get(identity), today,
                                               positions_as_of=before.as_of if initial else after.as_of)
            if problem or end not in quotes or (initial and start not in quotes):
                missing.append((identity, problem or "Required close missing from the verified history."))
                continue
            q0 = Decimal(str(initial.shares)) if initial else Decimal(0)
            q1 = Decimal(str(final.shares)) if final else Decimal(0)
            p0 = Decimal(str(quotes[start])) if initial else None
            p1 = Decimal(str(quotes[end]))
            first = q0 * p0 if initial else Decimal(0)
            last = q1 * p1
            rows.append(dict(identity=identity, earlier=first, later=last, price_change=q0 * p1 - first,
                             quantity_change=(q1 - q0) * p1, difference=last - first,
                             start_price=p0, end_price=p1))
        totals = None
        if rows and not missing:
            totals = {k: sum(row[k] for row in rows)
                      for k in ("earlier", "later", "price_change", "quantity_change", "difference")}
    return dict(start=start, end=end, rows=rows, missing=missing, totals=totals)


def render_value_change(st, before, after, checks, *, today):
    if before.as_of == after.as_of or not (before.positions or after.positions):
        return
    report = compare_values(before, after, checks, today=today)
    st.markdown("**What changed the stock value?**")
    st.caption(f"USD closes · {report['start']} to {report['end']}. Weekend saves use Friday's close. "
               "Missing weekdays and known split crossings stay unavailable. "
               "The price adjustment basis is unverified. Older checks may lack split dates.")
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
