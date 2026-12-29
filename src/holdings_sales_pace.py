"""Test the timing of a saved sales target with like-for-like direct quarters."""
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal, localcontext

from src import holdings_expectations as forecasts, holdings_guidance as guidance, holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_earnings_hurdle import _plan_bound
from src.holdings_fundamentals import quarter_sources
from src.holdings_portfolio_valuation import _numbers
from src.holdings_quarter_requirements import _bands, _blind_spot, _coverage, _next
from src.holdings_scenarios import scenario_weight
from src.holdings_shared_theses import _prices


@dataclass(frozen=True)
class Window:
    start: str
    end: str
    kind = "quarterly"
    currency = "USD"


@dataclass(frozen=True)
class Pair:
    prior: forecasts.ReportedQuarter
    previous: Decimal
    current: Decimal
    contribution: Decimal
    gap: Decimal


@dataclass(frozen=True)
class Pace:
    pairs: tuple[Pair, ...]
    previous: Decimal
    growth: Decimal
    progress: Decimal
    prior_progress: Decimal

    @property
    def status(self):
        gap = self.pairs[-1].gap
        return "Behind" if gap < 0 else "Ahead" if gap > 0 else "On pace"

    @property
    def trend(self):
        if len(self.pairs) < 2:
            return "—"
        last = self.pairs[-1].contribution
        return "Gained ground" if last > 0 else "Lost ground" if last < 0 else "Unchanged"


def _match(period, case, earlier, issuer, source, checked, now):
    prior = forecasts.comparable_year_ago(issuer, period, source, checked, now)
    if not prior:
        raise ValueError
    q = prior.period
    anchor = original_period_filing(checked, q.end)
    definition = case.year.reports[0].period.facts["revenue"].definition
    start = (_iso_date(earlier.period.end) + timedelta(days=1)).isoformat() if earlier else case.base_start
    fact = q.facts.get("revenue")
    if (not anchor or anchor["form"] != "10-Q" or anchor["accession"] != q.accession
            or anchor["source_url"] != q.source_url or _utc_timestamp(anchor["accepted_at"]) != prior.accepted_at
            or prior.identity != (issuer.ticker, issuer.sec_cik) or q.start != start
            or q.end >= case.filing["period_end"] or not 70 <= (_iso_date(q.end) - _iso_date(q.start)).days <= 105
            or (earlier and earlier.accepted_at >= prior.accepted_at)
            or prior.accepted_at >= _utc_timestamp(case.filing["accepted_at"])
            or not fact or fact.definition != definition or definition[1] in prior.conflicts
            or fact.value < 0 or prior.figures.get(definition[1]) != _numbers(fact.value)[0]):
        raise ValueError
    return prior, prior.figures[definition[1]]


def compare(case, issuer, source, checked, now):
    try:
        if min(case.target, case.base) <= 0:
            return None
        with localcontext() as ctx:
            ctx.prec = 64
            previous = current = Decimal(0)
            pairs = []
            for row in case.year.reports:
                prior, old = _match(row.period, case, pairs[-1].prior if pairs else None, issuer, source, checked, now)
                if prior.accepted_at >= row.accepted_at:
                    return None
                amount = row.figures[row.period.facts["revenue"].definition[1]]
                previous += old
                current += amount
                # Cross-multiply before division so a tie stays a tie even for repeating fractions.
                contribution = (amount * case.base - old * case.target) / case.base
                gap = (current * case.base - previous * case.target) / case.base
                pairs.append(Pair(prior, old, amount, contribution, gap))
            if not 0 < previous <= case.base or current != case.year.filed:
                return None
            return Pace(tuple(pairs), previous, 100 * (current - previous) / previous,
                        100 * current / case.target, 100 * previous / case.base)
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError, IndexError, RecursionError):
        return None


def _exposure(st, profile, context, matches):
    values, day = _prices(profile, context["checks"], context["now"])
    if not values:
        st.caption("Check closes for all confirmed holdings to see stock weights. Filing comparisons remain available.")
        return
    groups = {name: [] for name in ("Behind", "On pace", "Ahead", "Unknown")}
    for name in values:
        groups[matches[name].status if name in matches else "Unknown"].append(name)
    rows = [(label, ", ".join(names) or "—", scenario_weight(stock_exposure(values, names)[1]))
            for label, names in groups.items()]
    st.html(view._wrap(view._table("Stock exposure by sales pace", ("Pace", "Holdings", "Weight"), rows)))
    st.caption(f"All confirmed stocks at the {day} close. Unknown includes missing models and incomplete comparisons. "
               "Companies may be at different points in their fiscal years.")


def _next_test(st, root, case, pace, args, token):
    if len(pace.pairs) == 3:
        st.caption("The next period closes the fiscal year. No fourth-quarter figure is inferred from annual sales.")
        return
    now = args[-1]
    try:
        estimates, _ = forecasts.expectations(root)
        outlooks, _ = guidance.saved_guidance(root)
    except (ValueError, OSError, RecursionError):
        st.caption("Could not verify the private forecasts and guidance.")
        return
    try:
        start, end, entry, versions = _next(case.year, estimates, outlooks, now)
    except ValueError as exc:
        st.caption(str(exc))
        return
    try:
        prior, old = _match(Window(start, end), case, pace.pairs[-1].prior, *args)
        with localcontext() as ctx:
            ctx.prec = 64
            total = pace.previous + old
            if total > case.base:
                raise ValueError
            needed = max(Decimal(0), (total * case.target - case.year.filed * case.base) / case.base)
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError, IndexError):
        st.caption("Need the next comparable original 10-Q on last year’s revenue definition.")
        return
    st.markdown(f"**What would put sales on pace by {end}?**")
    st.text(f"Sales needed from {start} to {end} · {_plan_bound(needed, '$')} · "
            f"Same quarter last year · {view.exact_usd(old)}", width="stretch")
    st.link_button(f"Prior comparison · {prior.period.end}", prior.period.source_url, key=token+"-next")
    st.caption("The requirement includes the cumulative gap so far. It tests last year’s sales mix, not the full year. "
               "Ranges are private records compared with the current model. A closed quarter still needs its filing.")
    bands = _bands(st, entry, versions, token)
    if bands:
        rows = [(name, _coverage(low, high, needed), _blind_spot(entry, low, high, needed)) for name, low, high in bands]
        st.html(view._wrap(view._table("Next-quarter sales pace test",
                                       ("Source", "On pace?", "Can fall behind without review?"), rows)))
        st.caption("All, part or none of a range reaches the requirement. Equality counts. A dash means no locked rule.")


def render(st, available, selected, history, context, profile, root, revision):
    matches, rows = {}, []
    detail = None
    for key, case in available.items():
        saves = history.get(key, ())
        source = quarter_sources({key: saves[0]}, {key: saves})[key] if saves else None
        args = context["issuers"][key], source, context["inventories"].get(key), context["now"]
        pace = compare(case, *args)
        if not pace:
            st.caption(f"{key[0]} · Need consecutive matching original 10-Qs from both fiscal starts and "
                       "a positive prior total consistent with the annual base.")
            continue
        matches[key[0]] = pace
        rows.append((key[0], case.year.reports[-1].period.end, view.pct(pace.growth),
                     view.pct(100 * (case.target - case.base) / case.base), view.pct(pace.progress, signed=False),
                     view.pct(pace.prior_progress, signed=False), view.pct(pace.progress - pace.prior_progress, unit=" pp"),
                     view.money(pace.pairs[-1].gap, signed=True), pace.status, pace.trend))
        if key == selected:
            detail = case, pace, args
    if rows:
        cols = ("Holding", "Filed through", "YTD growth", "Target growth", "Of target", "Of last year",
                "Pace gap", "Sales gap", "Status", "Last quarter")
        st.html(view._wrap(view._table("Sales against last year’s timing", cols, rows)))
        st.caption("Compare the share of the saved annual target delivered so far with the share of last year’s "
                   "sales reported at the same stage. Last year’s mix is one benchmark. Changes in timing can "
                   "reverse, and the model may already include reported quarters.")
    if profile:
        _exposure(st, profile, context, matches)
    if not detail:
        return
    case, pace, args = detail
    token = _scope("pace", selected, case, revision)
    st.text(f"{selected[0]} · Annual sales {view.exact_usd(case.base)} · Target {view.exact_usd(case.target)} "
            f"saved {case.saved} · {case.known} quarters accepted by then", width="stretch")
    rows = [(p.prior.period.end, view.exact_usd(p.previous), q.period.end, view.exact_usd(p.current),
             view.money(p.contribution, signed=True), view.money(p.gap, signed=True))
            for p, q in zip(pace.pairs, case.year.reports, strict=True)]
    cols = ("Prior end", "Prior sales", "Current end", "Current sales", "Change in gap", "Cumulative gap")
    st.html(view._wrap(view._table("Which quarters changed the gap?", cols, rows)))
    st.caption("Each quarter contributes its reported sales less the prior comparable quarter scaled by "
               "target sales divided by last year’s sales. Gaps are displayed to cents.")
    with st.expander("Inspect the matched filings"):
        st.link_button(f"Annual base · {case.filing['period_end']}", case.filing["source_url"], key=token+"-base")
        for pair, report in zip(pace.pairs, case.year.reports, strict=True):
            with st.container(horizontal=True):
                for q in (pair.prior, report):
                    st.link_button(f"10-Q · {q.period.start} to {q.period.end}", q.period.source_url, key=token+q.period.end)
    _next_test(st, root, case, pace, args, token)
