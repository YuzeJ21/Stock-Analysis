"""Measure an annual DCF revision against an explicitly reconciled cash outcome."""
from dataclasses import dataclass
from decimal import Decimal, localcontext

from src import holdings_review as view
from src.company_operating_metrics import _metrics
from src.holdings_fundamentals import conflicting_facts
from src.holdings_portfolio_valuation import _numbers


@dataclass(frozen=True)
class CashBasis:
    operations: Decimal
    spending: Decimal
    definitions: tuple

    @property
    def net(self):
        return self.operations - self.spending


def cash_basis(period, inspected, saves, checked, now):
    """Use only the very same current 10-K already verified for the sales outcome."""
    from src.holdings_reinvestment import _CASH, _disagrees

    try:
        metric = _metrics((period,)).get("cash_generation_ratio")
        if not metric or _disagrees(inspected, period, False):
            return None
        conflicts = conflicting_facts(saves, checked, (period,), now,
                                      annual_comparatives=True, independent_copies=True)
        if any((period.end, field) in conflicts for field in _CASH):
            return None
        operations, spending = _numbers(*(period.facts[field].value for field in _CASH))
        return CashBasis(operations, spending, tuple(period.facts[k].definition[1] for k in _CASH))
    except (AttributeError, ValueError, TypeError, KeyError, ArithmeticError, IndexError, RecursionError):
        return None


@dataclass(frozen=True)
class Revision:
    first: Decimal
    sales_only: Decimal
    last: Decimal
    tie_adjustment: Decimal | None

    def scores(self, adjusted):
        errors = tuple(abs(value-adjusted) for value in (self.first, self.sales_only, self.last))
        return errors[0] - errors[1], errors[1] - errors[2], errors[0] - errors[2]


def revision(first, last, basis):
    with localcontext() as ctx:
        ctx.prec = 64
        initial, final = first.amount * first.margin, last.amount * last.margin
        tie = None if initial == final else (initial + final) / 2 - basis.net
        return Revision(initial, last.amount * first.margin, final, tie)


def _verdict(change, same):
    return "Unchanged forecast" if same else "Closer" if change > 0 else "Farther" if change < 0 else "Tied"


def render(st, ticker, item, series, token):
    basis = item.cash
    if not basis:
        st.caption("Need undisputed annual operating cash and positive PP&E spending from the same 10-K. "
                   "The sales comparison stands on its own.")
        return
    first, last = series[0], series[-1]
    result = revision(first, last, basis)
    sales = item.progress.current_usd
    st.markdown(f"**{ticker} · Cash for the year ended {item.current['period_end']}**")
    st.text(f"Filed operating cash {view.exact_usd(basis.operations)} − PP&E spending "
            f"{view.exact_usd(basis.spending)} = cash after PP&E {view.exact_usd(basis.net)}", width="stretch")
    st.caption(" and ".join(basis.definitions) + ". Cash after PP&E is calculated from these two filed items.")
    st.link_button("Check the cash flow statement", item.current["source_url"], key=token+"-statement")
    if result.tie_adjustment is None:
        st.caption("Both saves imply the same first-year cash flow. No adjustment can separate their errors.")
    else:
        side = "above" if result.last > result.first else "below"
        st.text(f"First and last are equally close at an adjustment of "
                f"{view.exact_usd(result.tie_adjustment, signed=True)}. The last is closer {side} this amount.",
                width="stretch")
    st.caption("To compare both saves with the same assumed free cash flow to the firm (FCFF), enter your net "
               "adjustment for interest, taxes and other differences. Enter zero only to use cash after PP&E "
               "as a proxy. The adjustment is a session assumption and does not change either model.")
    raw = st.number_input("Add to annual cash after PP&E (USD)", value=None, key=token+"-annual-adjust")
    try:
        adjustment = _numbers(raw)[0] if raw is not None else None
    except ValueError as exc:
        st.caption(str(exc))
        return
    with localcontext() as ctx:
        ctx.prec = 64
        adjusted = basis.net + adjustment if adjustment is not None else None
        rows = []
        for name, amount, margin, implied in (("First", first.amount, first.margin, result.first),
                                             ("Change sales only", last.amount, first.margin, result.sales_only),
                                             ("Last", last.amount, last.margin, result.last)):
            error = view.exact_usd(abs(implied-adjusted)) if adjusted is not None else "—"
            rows.append((name, view.exact_usd(amount), view.pct(100*margin, signed=False),
                         view.exact_usd(implied), error))
        st.html(view._wrap(view._table("Sales and margin changes in the cash forecast",
                                      ("Model", "Sales", "FCFF margin", "Modeled FCFF", "Absolute error"), rows)))
        st.caption(f"First saved {first.saved} · Last saved {last.saved}. Multiply each year-one sales target "
                   "rounded to cents by its saved FCFF margin. The middle row holds the first margin fixed.")
        if adjusted is None:
            return
        st.text(f"Assumed FCFF {view.exact_usd(adjusted)} · {view.pct(100*adjusted/sales, signed=False)} of filed sales",
                width="stretch")
        sales_gain = abs(first.amount-sales) - abs(last.amount-sales)
        from_sales, from_margin, total = result.scores(adjusted)
        st.text(f"Sales estimate · {_verdict(sales_gain, first.amount == last.amount)} · "
                f"Cash estimate · {_verdict(total, result.first == result.last)}", width="stretch")
        st.text(f"Cash error saved by changing sales first {view.exact_usd(from_sales, signed=True)} · "
                f"Then changing the margin {view.exact_usd(from_margin, signed=True)} · "
                f"Total {view.exact_usd(total, signed=True)}", width="stretch")
        data = []
        for label, row in (("First", first), ("Last", last)):
            sales_effect = (sales - row.amount) * row.margin
            conversion = basis.net - sales * row.margin
            data.append((label, *(view.exact_usd(v, signed=True) for v in
                         (sales_effect, conversion, adjustment, adjusted - row.amount * row.margin))))
        fields = ("Model", "Sales effect", "Cash conversion gap", "Your adjustment", "Assumed minus modeled")
        st.html(view._wrap(view._table("What explains the cash miss?", fields, data)))
        st.caption("Sales effect applies each saved margin to the sales surprise. The next column compares "
                   "cash after PP&E with filed sales at that margin. Adding the adjustment reconciles the gap. "
                   "A positive total means the model was low. This one year cannot establish forecasting skill.")
