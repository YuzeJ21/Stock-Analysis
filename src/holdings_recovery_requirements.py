"""Compare a stressed DCF's break-even sales with current-year filings and the next owner range."""
from dataclasses import dataclass
from decimal import Decimal, localcontext
from math import isclose

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_business_review import _company
from src.holdings_dcf_progress import _matching_quarters
from src.holdings_earnings_hurdle import _plan_bound
from src.holdings_fundamentals import quarter_sources
from src.holdings_quarter_requirements import render_quarter
from src.holdings_remaining_sales import filed_sales
from src.valuation import discount_projected_fcfs


@dataclass(frozen=True)
class Threshold:
    planned: Decimal
    stressed: Decimal
    needed: Decimal
    ev_per_dollar: Decimal

    def value(self, first_year):
        return first_year * self.ev_per_dollar


def threshold(case, shock, step, loss):
    """Reverse the *level* of sales at a fixed later growth path and staged margin."""
    margin = Decimal(str(case.inputs["fcf_margin"]))
    # The floating-point taper can store 8.8% as 0.08800000000000001.
    # Keep the kernel's significant digits without pushing exact cents past a review threshold.
    growth = tuple(Decimal(format(g, ".15g")) for g in case.model["assumptions"]["growth_path"])
    if not 1 <= step.start <= len(growth) or not 0 <= loss < 100 or not 0 < margin <= Decimal(str(step.cap)):
        raise ValueError("Invalid recovery assumptions.")
    with localcontext() as ctx:
        ctx.prec = 64
        planned = Decimal(str(case.annual.facts["revenue"].value)) * (1 + growth[0])
        stressed = planned * (1 - Decimal(str(loss))/100)
        # Apply the same growth to each later year. One dollar of year-one
        # revenue is the unit, so no growth rate is applied twice.
        sales = [Decimal(1)]
        for rate in growth[1:]:
            sales.append(sales[-1] * (1 + rate))

        def per_dollar(rate, terminal, cap):
            flows = [s * (margin if i < step.start else cap) for i, s in enumerate(sales, 1)]
            forecast, _, tail = discount_projected_fcfs(
                flows, wacc=Decimal(str(rate)), terminal_growth=Decimal(str(terminal)))
            return sum(forecast) + tail

        base = per_dollar(case.inputs["wacc"], case.inputs["terminal_growth"], margin)
        current = per_dollar(shock.wacc, shock.growth, Decimal(str(step.cap)))
        if (not current > 0 or not isclose(float(planned * base), shock.original, rel_tol=1e-12)
                or not isclose(float(stressed * current), step.cap_ev, rel_tol=1e-12)):
            raise ValueError("The sales path cannot be reconciled to both enterprise values.")
        ctx.prec = 40
        return Threshold(+planned, +stressed, +(planned * base / current), +current)


def render_requirements(st, root, issuer, history, check, status, now, case, shock, steps, loss, token):
    key = issuer.ticker, issuer.sec_cik
    snapshots = quarter_sources({key: history[0]}, {key: history})
    company = _company(issuer, snapshots[key], case.inventory, check, status, (), (), now)
    try:
        year = filed_sales(company, case.annual, now.date())
        if not _matching_quarters(year, case.inventory):
            raise ValueError("Verify all original quarters through the latest 10-Q.")
    except ValueError as exc:
        st.caption(str(exc))
        return
    scope = _scope(token, key, year, shock, steps, loss)
    n = st.selectbox("First year at the higher margin", range(1, len(steps)+1),
                     format_func=lambda i: f"Year {i}", key=scope+"-start")
    step = steps[n-1]
    try:
        target = threshold(case, shock, step, loss)
    except (ArithmeticError, ValueError, KeyError):
        st.caption("The break-even calculation no longer matches the saved model and stress.")
        return
    st.text(f"{issuer.ticker} · {view.exact_usd(year.filed)} filed through {year.reports[-1].period.end} · "
            f"Assumed year end {year.end}", width="stretch")
    st.caption(f"{sum(r.accepted_at <= _utc_timestamp(case.saved) for r in year.reports)} of {len(year.reports)} "
               f"quarters were known by the model save. Assume a full-year FCFF margin of {step.cap:.2%} "
               f"from year {n} through terminal value. Filed sales cannot establish that margin.")
    with st.container(horizontal=True):
        for r in year.reports:
            st.link_button(f"{issuer.ticker} · 10-Q · {r.period.end}", r.period.source_url, key=scope+r.period.end)
    with localcontext() as ctx:
        ctx.prec = 50
        paths = (("Saved sales", target.planned), ("Stressed sales", target.stressed),
                 ("Preserve saved EV", target.needed))
        gaps = [(label, value-year.filed) for label, value in paths]
        rows = [(label, _plan_bound(value, "$"), _plan_bound(max(Decimal(0), value-year.filed), "$"))
                for label, value in paths]
        fields = ("Year-one test", "Annual sales", "Remaining sales")
        st.html(view._wrap(view._table("Sales needed after the latest filing", fields, rows)))
        if target.stressed < year.filed:
            st.text("Filed sales already exceed the stressed annual path. It would require negative remaining "
                    "sales. Treat the original stress as a hypothetical comparison.")
        if target.needed <= year.filed:
            st.text("Sales already filed cover the break-even amount if remaining sales are nonnegative and "
                    "the assumed cash margins and later growth hold.")
        st.caption("Break-even sales preserve the original enterprise value under the new rates and margin "
                   "timing. Higher sales may be needed even before applying the sales cut.")
        result = render_quarter(st, root, year, gaps, issuer, now, scope)
        if not result:
            return
        bands, later = result
        rows = []
        for label, low, high in bands:
            values = [target.value(year.filed + later + amount) for amount in (low, high)]
            rows.append((label, *(view.money(v) for v in values),
                         *(view.money(v-target.value(target.needed), signed=True) for v in values)))
        fields = ("Source", "EV at low", "EV at high", "Low vs saved EV", "High vs saved EV")
        st.html(view._wrap(view._table("Recovery at next-quarter sales endpoints", fields, rows)))
        st.caption("Replace the hypothetical sales cut with reported sales plus these remaining amounts. "
                   "The resulting first year drives every later year at the saved growth rates. All model "
                   "values are USD. Review rules and estimates stay unchanged.")
