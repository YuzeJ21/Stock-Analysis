"""Session-only USD period estimate from two confirmed sheets and explicit external flows."""
from datetime import date
from decimal import Decimal, localcontext
from hashlib import sha256
import re

from src.holdings_review import money, pct
from src.holdings_value_change import compare_values


def sheet_choices(history):
    """Use the latest sheet as the end date and only the final correction on each day."""
    if not history or not history[-1].confirmed:
        return []
    effective = {s.as_of: s for s in history}
    return [s for s in reversed(effective.values()) if s.confirmed]


def cash_period(before, after, checks, *, today):
    if not (before.confirmed and after.confirmed and before.as_of < after.as_of):
        raise ValueError("Choose two confirmed position sheets on different dates.")
    report = compare_values(before, after, checks, today=today)
    if report["start"] != before.as_of or report["end"] != after.as_of:
        raise ValueError("Use sheets dated on trading days. Cash balances require closes on the exact sheet dates.")
    if report["missing"]:
        (ticker, _), reason = report["missing"][0]
        raise ValueError(f"{ticker} · {reason}")
    if not report["totals"]:
        raise ValueError("No holdings to value at either date.")
    for row in report["rows"]:
        if "last_split" not in checks[row["identity"]]:
            raise ValueError(f"Refresh prices to verify split dates for {row['identity'][0]}.")
    return report


def _amount(raw, *, signed=False):
    value = raw.strip()
    if not re.fullmatch(r"[+-]?[0-9]{1,15}(?:\.[0-9]{1,2})?", value):
        raise ValueError("Use USD amounts with up to two decimal places and no thousands separators.")
    amount = Decimal(value)
    if not signed and amount < 0:
        raise ValueError("Only nonnegative USD cash balances are supported.")
    return amount


def _flows(text, start, end):
    seen = set()
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            stamp, amount = line.split(",")
            day = date.fromisoformat(stamp.strip())
            flow = _amount(amount, signed=True)
        except ValueError:
            raise ValueError(f"Row {number} needs YYYY-MM-DD and a signed USD amount separated by a comma.") from None
        if day.isoformat() != stamp.strip() or not start < day <= end or not flow:
            raise ValueError(f"Row {number} needs a nonzero flow after {start} through {end}.")
        entry = day, flow > 0
        if entry in seen:
            raise ValueError(f"Row {number} repeats a flow direction. Combine deposits or withdrawals for each day.")
        seen.add(entry)
        yield day, flow


def estimate(period, opening_cash, closing_cash, transactions):
    """Modified Dietz, calendar days, end-of-day external flows, no annualization."""
    start, end = (date.fromisoformat(period[k]) for k in ("start", "end"))
    days = (end - start).days
    with localcontext() as precision:
        precision.prec = 96
        opening = period["totals"]["earlier"] + _amount(opening_cash)
        closing = period["totals"]["later"] + _amount(closing_cash)
        deposits = withdrawals = Decimal(0)
        capital_days = opening * days
        for day, flow in _flows(transactions, start, end):
            if flow > 0:
                deposits += flow
            else:
                withdrawals -= flow
            capital_days += flow * (end - day).days
        net = deposits - withdrawals
        gain = closing - opening - net
        rate = gain * days * 100 / capital_days if opening > 0 and capital_days > 0 else None
        return dict(opening=opening, closing=closing, deposits=deposits, withdrawals=withdrawals,
                    net=net, gain=gain, return_pct=rate)


def _key(*parts):
    return "hp-flow-" + sha256(repr(parts).encode()).hexdigest()[:24]


def render_cash_flows(st, profile, checks, *, today):
    with st.expander("Performance after deposits and withdrawals"):
        choices = sheet_choices(profile.history)
        if len(choices) < 2:
            st.caption("This estimate needs a confirmed latest sheet and an earlier confirmed sheet. "
                       "Use actual position dates in Setup. Each date needs a verified close.")
            return
        latest, *earlier = choices
        by_date = {s.as_of: s for s in earlier}
        chosen = st.selectbox("Opening position date", list(by_date), key=_key(profile.revision))
        try:
            period = cash_period(by_date[chosen], latest, checks, today=today)
        except ValueError as exc:
            st.warning(str(exc))
            return
        totals = period["totals"]
        key = _key(profile.revision, chosen, period["rows"])
        st.text(f"Stocks at close   {chosen}  {money(totals['earlier'])}   →   "
                f"{latest.as_of}  {money(totals['later'])}")
        st.caption("Enter cash held at those two closes, including zero. This calculation stays in this "
                   "view and is excluded from your saved profile and reports.")
        left, right = st.columns(2)
        opening = left.text_input("Opening USD cash", key=key + "-start", max_chars=20)
        closing = right.text_input("Closing USD cash", key=key + "-end", max_chars=20)
        flows = st.text_area("External cash flows", key=key + "-flows", max_chars=32000,
                             placeholder="YYYY-MM-DD,+500.00\nYYYY-MM-DD,-100.00")
        st.caption(f"After {chosen} through {latest.as_of}, enter one deposit total (+) and one withdrawal "
                   "total (−) per day as applicable. Leave blank for none. Exclude trades, dividends and fees. "
                   "Only use USD stocks and cash with no transfers of securities.")
        verified = st.checkbox("I included all holdings, cash balances and external cash flows for this period.",
                               key=_key(key, opening, closing, flows))
        if not st.button("Estimate performance", key=key + "-run", disabled=not verified) or not verified:
            return
        try:
            result = estimate(period, opening, closing, flows)
        except ValueError as exc:
            st.warning(str(exc))
            return
        st.text(f"Opening total {money(result['opening'])}   →   Closing total {money(result['closing'])}\n"
                f"Deposits {money(result['deposits'])}   ·   Withdrawals {money(result['withdrawals'])}   ·   "
                f"Net added {money(result['net'], signed=True)}\n"
                f"Investment gain / loss {money(result['gain'], signed=True)}   ·   "
                f"Estimated period return {pct(result['return_pct'])}")
        if result["return_pct"] is None:
            st.caption("A percentage requires positive starting and cash-flow-weighted capital.")
        st.caption("Modified Dietz estimate using end-of-day flows and calendar days. Large flows during "
                   "volatile periods can distort it. Price adjustment basis is unverified. "
                   "Check against your account statement.")
