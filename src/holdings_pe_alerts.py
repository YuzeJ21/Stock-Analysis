"""Private annual P/E review levels. Only an independent saved valuation can supply EPS."""

from datetime import datetime, time, timezone
from decimal import Decimal, localcontext

from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_alert_rules import validate
from src.holdings_analytics import checked_session_prices
from src.holdings_portfolio_valuation import _eligible
from src.holdings_review import exact_usd
from src.holdings_sessions import close_time, trailing_sessions
from src.holdings_valuation_bridge import _consistent_references, _covered, _dated, _ordinary_share, _retained
from src.holdings_valuation_monitor import _point
from src.online_filing_context import same_filing_metadata


def _number(value, lower, upper):
    if value != round(value, 6) and round(value, 6) in (lower, upper):
        return f"{value:.17g}×"
    rounded = f"{value:,.6f}"
    whole, fraction = rounded.split(".")
    return whole + "." + fraction.rstrip("0").ljust(2, "0") + "×"


def _distance(limit, price, eps):
    level = Decimal(limit) * eps
    change = 100 * (level - price) / price
    if not change:
        label = "at close"
    elif abs(change) < Decimal("0.01"):
        label = "up <0.01%" if change > 0 else "down <0.01%"
    elif change < Decimal("-99.99"):
        label = "down >99.99%"
    else:
        label = f"{change:+,.2f}%".replace("-", "−")
    return f"{limit}× at {exact_usd(level)} ({label})"


def _previous(issuer, saves, today, closes, current):
    """A crossing requires a corroborated save for the immediately preceding US session."""
    dates = trailing_sessions(_iso_date(current["price_date"]), 2)
    if not dates or tuple(d for d, _ in closes[-2:]) != dates:
        return None
    anchor = saves[0]["context"]["filing_inventory"]["latest"]["annual"]
    previous = None
    for save in saves[1:10]:
        point = _point(issuer, save, today)
        if not point:
            continue
        day, subject, filing = point
        if str(day) != dates[0]:
            continue
        context = save["context"]
        if (not same_filing_metadata(filing, anchor) or current["eps"] != subject["eps"]
                or current["period_start"] != subject["period_start"]
                or not _retained(context["filing_inventory"], filing) or not _ordinary_share(context, subject)
                or not _consistent_references(context, subject, filing) or not _dated(context, subject, filing)
                or not _covered(subject, current) or subject["last_split"] != current["last_split"]
                or _utc_timestamp(context["observed_at"]) >= close_time(_iso_date(dates[1]))
                or subject["price"] != closes[-2][1] or subject["price"] != context["price_context"]["close"]
                or (previous is not None and subject["price"] != previous)):
            return None
        previous = subject["price"]
    if previous is not None:
        return dates[0], Decimal(str(previous)) / Decimal(str(current["eps"]))


def pe_reading(issuer, saves, check, inventory, today, *, incomplete, lower, upper):
    """Return met, clear or unavailable, with dated evidence for one exact ticker and SEC issuer."""
    try:
        validate({}, {(issuer.ticker, issuer.sec_cik): (lower, upper)})
    except ValueError:
        return None, "Check the annual P/E levels.", None

    cutoff = min(datetime.combine(today, time.max, tzinfo=timezone.utc), datetime.now(timezone.utc))
    _, issue = checked_session_prices(issuer, check, (check or {}).get("close_date"), cutoff)
    if issue:
        return None, issue, None
    subject, issue = _eligible(issuer, saves, check, inventory, today, incomplete)
    if issue:
        return None, issue, None
    stamp = _utc_timestamp(subject["price_observed_at"])
    with localcontext() as ctx:
        ctx.prec = 64
        floor, ceiling = Decimal(lower) if lower else None, Decimal(upper) if upper else None
        eps = Decimal(str(subject["eps"]))

        def side(value):
            if floor is not None and value < floor:
                return "Below"
            if ceiling is not None and value > ceiling:
                return "Above"
            return ""

        price = Decimal(str(subject["price"]))
        multiple = price / eps
        direction = side(multiple)
        # The valuation panel allows small floating-point differences. A threshold can separate them.
        quotes = (check["close"], saves[0]["context"]["price_context"]["close"])
        if any(side(Decimal(str(p)) / eps) != direction for p in quotes):
            return None, "Saved closes disagree at the P/E level. Refresh both prices.", None
        limits = [f"below {lower}×" if lower else "", f"above {upper}×" if upper else ""]
        condition = "Review " + " or ".join(filter(None, limits))
        if direction:
            condition = f"{direction} {lower if direction == 'Below' else upper}×"
        detail = (f"Annual P/E {_number(multiple, floor, ceiling)} · {condition} · {subject['price_date']} close · "
                  f"{subject['form']} ended {subject['period_end']} · Observed {stamp.date()}")
        try:
            prior = _previous(issuer, saves, today, check["closes"], subject)
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            prior = None
        if prior and side(prior[1]) != direction:
            transition = "Crossed" if direction else "Back within limits"
            detail += f" · {transition} since {prior[0]} ({_number(prior[1], floor, ceiling)})"
        levels = " · ".join(_distance(v, price, eps) for v in (lower, upper) if v)
        detail += f" · Fixed annual EPS {exact_usd(eps)} · {levels}"
    return bool(direction), detail, subject["filing_ref"]
