"""Year-over-year operating cash and PP&E spending per dollar of sales."""
from dataclasses import dataclass
from decimal import Decimal, localcontext

from src import holdings_review as view


@dataclass(frozen=True)
class CashMargins:
    operations: Decimal
    spending: Decimal
    remaining: Decimal


@dataclass(frozen=True)
class EarlierCash:
    end: str
    source: str
    margins: CashMargins
    operating_margin: float


@dataclass(frozen=True)
class CashBridge:
    prior: CashMargins
    current: CashMargins
    earlier: EarlierCash | None = None


def cash_bridge(prior, current):
    """Use only direct, consistently defined period totals admitted by operating metrics."""
    before, after = prior.get("cash_generation_ratio"), current.get("cash_generation_ratio")
    if not before or not after or before.definitions != after.definitions:
        return None

    def margins(metrics):
        def amount(field):
            return Decimal(str(metrics[field].value))

        sales = amount("revenue")
        operations = 100 * amount("cash_from_operations") / sales
        spending = 100 * amount("capital_expenditures") / sales
        return CashMargins(operations, spending, operations - spending)

    with localcontext() as ctx:
        ctx.prec = 50
        return CashBridge(margins(prior), margins(current))


def cash_changes(period):
    bridge = period.cash_bridge
    if not bridge or not period.prior_source:
        return None
    before, after = bridge.prior, bridge.current
    with localcontext() as ctx:
        ctx.prec = 50
        return CashMargins(after.operations - before.operations, after.spending - before.spending,
                           after.remaining - before.remaining)


def _divergence(period):
    """Report opposing directions at displayed precision, with a separate check for a repeat."""
    change = cash_changes(period)
    if not change or period.prior_operating_margin_pct is None or period.operating_margin_pct is None:
        return None
    margin = round(period.operating_margin_pct - period.prior_operating_margin_pct, 2)
    cash = round(change.remaining, 2)
    if not (margin > 0 > cash or margin < 0 < cash):
        return None
    older = period.cash_bridge.earlier
    if not older:
        return margin, None
    previous_margin = round(period.prior_operating_margin_pct - older.operating_margin, 2)
    previous_cash = round(period.cash_bridge.prior.remaining - older.margins.remaining, 2)
    return margin, previous_margin * margin > 0 and previous_cash * cash > 0


def render_linked_cash(st, filings, scope):
    rows, signals = [], []
    for ticker, period in filings:
        change = cash_changes(period)
        if not change:
            continue
        rows.append((ticker, period.end, view.pct(change.operations, unit=" pp"),
                     view.pct(change.spending, unit=" pp"), view.pct(change.remaining, unit=" pp")))
        if result := _divergence(period):
            margin, repeat = result
            direction = "margin rose while cash after PP&E fell" if margin > 0 else "margin fell while cash after PP&E rose"
            signals.append((ticker, direction, period.cash_bridge.earlier if repeat else None))
    if not rows:
        return
    columns = ("Holding", "Period end", "Operating cash", "PP&E spending", "Cash after PP&E")
    st.html(view._wrap(view._table("Cash changes after the saved assumption", columns, rows)))
    st.caption("For filings accepted after the link, each change compares a share of sales with the prior year. "
               "Subtract the change in PP&E spending from the change in operating cash, before rounding. "
               "Only companies with comparable direct figures appear here.")
    for ticker, direction, earlier in signals:
        duration = " in both year-over-year comparisons" if earlier else " in the latest year-over-year comparison"
        st.caption(f"{ticker} · Operating {direction} as a share of sales{duration}. "
                   "Check investment timing and working capital against your original test.")
        if earlier:
            st.link_button(f"{ticker} · Earlier figures · {earlier.end}", earlier.source,
                           key=scope + "-earlier-cash-" + ticker)


def render_cash_bridge(st, ticker, period):
    comparison = period.cash_bridge
    if not comparison:
        return
    prior, latest, older = comparison.prior, comparison.current, comparison.earlier
    rows = []

    def add(name, left, right, first):
        values = (first, left, right) if older else (left, right)
        rows.append((name, *(view.pct(value, signed=False) for value in values),
                     view.pct(right - left, unit=" pp")))

    if period.prior_operating_margin_pct is not None and period.operating_margin_pct is not None:
        add("Operating margin", period.prior_operating_margin_pct, period.operating_margin_pct,
            older.operating_margin if older else None)
    for name, field in (("Operating cash", "operations"), ("PP&E spending", "spending"),
                        ("Cash after PP&E", "remaining")):
        add(name, getattr(prior, field), getattr(latest, field), getattr(older.margins, field) if older else None)
    st.markdown(f"**{ticker} · Cash after spending on property and equipment**")
    dates = (older.end, period.prior_end, period.end) if older else (period.prior_end, period.end)
    columns = ("Share of revenue", *dates, "Latest change")
    st.html(view._wrap(view._table("Cash after investment", columns, rows)))
    st.caption("Cash after PP&E equals operating cash flow less spending on property, plant and equipment. "
               "Each figure is divided by the same period’s revenue. Changes use unrounded values.")
    if older and older.source not in (period.prior_source, period.source_url):
        st.link_button(f"{ticker} · Figures for {older.end}", older.source)
    result = _divergence(period)
    if not result:
        return
    margin, repeat = result
    if margin > 0:
        st.caption("Operating margin rose while cash after PP&E fell as a share of sales. "
                   "Check working capital and investment timing before assuming the margin gain will persist.")
    else:
        st.caption("Operating margin fell while cash after PP&E rose as a share of sales. "
                   "Could the cash improvement reflect collection timing or deferred investment?")
    if repeat is None:
        st.caption("An earlier comparison is unavailable. One change cannot establish a recurring pattern.")
        return
    if repeat:
        st.caption("The same divergence appears in both year-over-year comparisons. "
                   "Which assumption in your thesis would change if it continues?")
    else:
        st.caption("The preceding year-over-year comparison did not show the same divergence.")
