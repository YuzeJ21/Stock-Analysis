"""Work back from the saved exit to the sales required after the latest direct 10-Q."""
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_FLOOR, Decimal, localcontext

from src import holdings_review as view
from src.company_sec_online_preview import _iso_date
from src.holdings_business_history import _scope
from src.holdings_drivers import checked_annual_drivers
from src.holdings_earnings_hurdle import (
    _operating_decimals, _plan_bound, eps_gap_display,
)
from src.holdings_hurdle_store import anniversary
from src.holdings_portfolio_valuation import _multiple, _numbers
from src.holdings_sales_progress import _sales_period, sales_base
from src.holdings_scenarios import scenario_dollars

_MILLION = Decimal(1_000_000)
_GAP = "Need consecutive, checked 10-Qs from the start of this fiscal year, all on the annual revenue definition."


@dataclass(frozen=True)
class PartialYear:
    reports: tuple
    filed: Decimal
    end: date


def _reported(change, company, annual, today):
    base = _iso_date(annual.end)
    if (change.plan.identity != company.key or annual.end != change.current["period_end"]
            or annual.accession != change.current["accession"] or change.remaining < 1
            or anniversary(base, change.remaining) != change.end):
        raise ValueError("The annual basis and the saved exit date no longer align.")
    return filed_sales(company, annual, today)


def filed_sales(company, annual, today):
    """Accumulate only consecutive direct quarters immediately after this annual base."""
    base = _iso_date(annual.end)
    end = anniversary(base, 1)
    if today >= end:
        raise ValueError("This fiscal year has ended. Check the next annual filing before testing remaining sales.")
    definition = annual.facts["revenue"].definition
    start = base + timedelta(days=1)
    reports = []
    for day, report, issue in company.reports:
        if day <= annual.end:
            continue
        if not report or issue or report.identity != company.key:
            raise ValueError(_GAP)
        q = report.period
        fact = q.facts.get("revenue")
        if (q.form != "10-Q" or q.kind != "quarterly" or q.currency != "USD" or q.end != day
                or q.start != start.isoformat() or not 70 <= (_iso_date(day) - start).days <= 105
                or not fact or fact.definition != definition or definition[0] != "us-gaap"
                or definition[1] in report.conflicts or fact.value < 0
                or report.figures.get(definition[1]) != _numbers(fact.value)[0]
                or any(r.period.accession == q.accession or r.accepted_at >= report.accepted_at for r in reports)):
            raise ValueError(_GAP)
        reports.append(report)
        start = _iso_date(day) + timedelta(days=1)
    left = 4 - len(reports)
    if not 1 <= left <= 3 or not 71 * left <= (end - start).days + 1 <= 106 * left:
        raise ValueError(_GAP)
    total = sum(r.figures[definition[1]] for r in reports)
    return PartialYear(tuple(reports), total, end)


def _targets(change, filed, future_rate):
    """Back out later fiscal periods only. Never extrapolate the reported quarters."""
    sales, margin, shares = _numbers(*change.plan.operating)
    rate, = _numbers(future_rate)
    if rate <= -100:
        raise ValueError("Use later annual sales growth above −100%.")
    with localcontext() as ctx:
        ctx.prec = 60
        factor = (1 + rate / 100) ** (change.remaining - 1)
        _, _, cases = _operating_decimals(change.updated, sales, margin, shares)
        targets = [("Saved sales plan", sales)] + [(_multiple(c[0]), c[4]) for c in cases]
        rows, gaps = [], []
        for label, target in targets:
            if target is None:
                rows.append((label, "—", "—", "—"))
                gaps.append((label, None))
                continue
            required = target / factor
            if required > Decimal("1e20"):
                raise ValueError("These growth assumptions put the annual sales requirement outside the supported range.")
            gap = required - filed / _MILLION
            gaps.append((label, gap * _MILLION))
            remaining = _plan_bound(gap, "$") if gap > 0 else "Met" if not gap else (
                "Exceeded by " + _plan_bound(-gap, "$", rounding=ROUND_FLOOR))
            rows.append((label, _plan_bound(target, "$"), _plan_bound(required, "$"), remaining))
    return rows, factor, gaps


def _trial(st, change, filed, factor, remainder):
    with localcontext() as ctx:
        ctx.prec = 60
        rest, = _numbers(remainder)
        if rest < 0:
            raise ValueError("Enter nonnegative sales for the rest of this year.")
        year = filed / _MILLION + rest
        exit_sales = year * factor
        _, margin, shares = _numbers(*change.plan.operating)
        _, eps, cases = _operating_decimals(change.updated, exit_sales, margin, shares)
        st.text(f"Hypothetical annual sales ($M) · {view.exact_usd(year)} this year · "
                f"{view.exact_usd(exit_sales)} at exit", width="stretch")
        rows = []
        for multiple, required, gap, _, _, needed in cases:
            state, distance = eps_gap_display(gap, path=False)
            rows.append((_multiple(multiple), scenario_dollars(required), scenario_dollars(eps),
                         f"{state} · {distance}", _plan_bound(needed, suffix="%")))
        fields = ("Exit P/E", "Required EPS", "Scenario EPS", "EPS gap", "Exit margin needed")
        st.html(view._wrap(view._table("Earnings with my remaining sales estimate", fields, rows)))
        st.caption("Scenario EPS holds the saved earnings margin and shares fixed. The last column solves for "
                   "the margin at these sales. Near means a gap under half a cent per share.")


def render_remaining_sales(st, change, company, issuer, saves, inventory, revision, now, prefix, root):
    context = saves[0]["context"]
    annual = _sales_period(context)
    inspected = checked_annual_drivers(st.session_state, issuer, change.current, inventory, revision, now)
    if not annual or sales_base(context, saves=saves, inventory=inventory, now=now, inspected=inspected) is None:
        st.caption("Check annual sales against the 10-K used for the current EPS comparison.")
        return
    try:
        year = _reported(change, company, annual, now.date())
        token = _scope(prefix, year, annual.accession)
        st.markdown(f"**{issuer.ticker} · Remaining sales through {year.end}**")
        st.text(f"Filed so far · {view.exact_usd(year.filed)} · {len(year.reports)} direct quarters "
                f"through {year.reports[-1].period.end}")
        with st.expander("Check the annual basis and quarterly sales"):
            st.link_button(f"Fiscal year anchor · 10-K ended {annual.end}", annual.source_url, key=token+"-annual")
            for report in year.reports:
                q = report.period
                amount = report.figures[q.facts["revenue"].definition[1]]
                st.link_button(f"{q.start} to {q.end} · {view.exact_usd(amount)} · 10-Q filed {q.filed}",
                               q.source_url, key=token+q.end)
        _, margin, shares = change.plan.operating
        st.caption(f"Uses the original plan saved {change.plan.saved_at} · {margin:,}% exit earnings margin · "
                   f"{shares:,}M diluted shares · Exit {change.end}. Fiscal dates assume the same year end. "
                   "No seasonality or annualized quarterly sales assumed. All inputs here are temporary.")
        growth = 0
        if change.remaining > 1:
            st.caption(f"Work backward from the exit over {change.remaining - 1} later fiscal years. "
                       "This rate applies only after the current year.")
            growth = st.number_input("Annual sales growth after this fiscal year (%)", value=None, key=token+"-rate")
            if growth is None:
                return
        rows, factor, gaps = _targets(change, year.filed, growth)
        fields = ("Target", "Exit sales ($M)", "This fiscal year ($M)", "Still needed ($M)")
        st.html(view._wrap(view._table("Remaining sales against the plan and price", fields, rows)))
        st.caption("The two P/E cases use the latest checked close and your saved annual price change. "
                   "Subtract filed sales before rounding minimums up. A nonpositive exit margin cannot meet "
                   "positive EPS targets at any positive sales level.")
        if st.checkbox("Compare the next quarter with my forecast and guidance", key=token+"-guidance"):
            from src.holdings_quarter_requirements import render_quarter
            render_quarter(st, root, year, gaps, change.plan, now, token)
        remaining = st.number_input("My sales estimate for the rest of this fiscal year ($M)", value=None,
                                    min_value=0., key=token+"-sales")
        if remaining is not None:
            _trial(st, change, year.filed, factor, remaining)
    except ValueError as exc:
        st.caption(str(exc))
