"""Conditional watchlist comparison under the same proportional shock to exit EPS."""
from dataclasses import dataclass
from decimal import Decimal, localcontext

from src import holdings_candidate_criteria as preferences, holdings_candidate_screen as screen, holdings_review as view
from src.company_sec_online_preview import _iso_date
from src.holdings_business_history import _scope
from src.holdings_candidate_growth import _period
from src.holdings_concentration import stock_exposure
from src.holdings_earnings_hurdle import required_earnings
from src.holdings_portfolio_valuation import _multiple, _numbers
from src.holdings_research_priority import eligible
from src.holdings_research_priority_ui import checked_valuation
from src.holdings_scenarios import scenario_dollars, scenario_rate, scenario_weight


@dataclass(frozen=True)
class Exposure:
    fit: str
    before: Decimal
    minimum: Decimal
    maximum: Decimal


def exposure(span, outside, first, meets, candidate_eps, required, weight, portion):
    """The incumbent result is constant inside this interval. Evaluate the candidate at both ends."""
    if (not 0 < portion <= 100 or not 0 < weight <= 100 or min(first, candidate_eps, required) <= 0
            or outside < 0 or span.low < 0 or span.low > span.high):
        raise ValueError("Check the scenario and hypothetical weight.")
    with localcontext() as ctx:
        ctx.prec = 128
        # The saved DCF growth rates, earnings margin and diluted shares stay fixed.
        need = first * required
        all_fit = (outside + span.low) * candidate_eps >= need
        top = (outside + span.high) * candidate_eps
        any_fit = top > need or top == need and span.right
        moved = weight * portion / 100
        kept = Decimal(0) if meets else weight - moved
        return Exposure("All" if all_fit else "Some" if any_fit else "None",
                        Decimal(0) if meets else weight, kept if any_fit else kept + moved,
                        kept if all_fit else kept + moved)


def matched_targets(change, candidate, multiples, today):
    if _period(candidate) != _period(change.current):
        raise ValueError("The checked close and annual EPS dates must match the holding.")
    plan = change.plan
    end, _, cases = required_earnings(candidate["price"], candidate["eps"], _iso_date(candidate["period_end"]),
                                      _iso_date(candidate["price_date"]), change.remaining, plan.rate,
                                      plan.low, plan.high, as_of=today)
    if end != change.end or tuple(c[0] for c in cases) != multiples:
        raise ValueError("The exit date or multiples differ from the holding.")
    return cases


def requirements(path, candidate, growth, today):
    change = path.change
    cases = matched_targets(change, candidate, tuple(h.multiple for h in path.hurdles), today)
    base, rate = _numbers(candidate["eps"], growth)
    if rate <= -100:
        raise ValueError("Choose EPS growth above −100%.")
    with localcontext() as ctx:
        ctx.prec = 60
        eps = base * (1 + rate / 100) ** change.remaining
        if not 0 < eps <= Decimal("1e20"):
            raise ValueError("Check the growth assumption.")
        return eps, cases


def _business(st, root, candidate, record, holding, watchlist, token):
    try:
        saved, _ = preferences.latest(root)
    except (OSError, ValueError, RecursionError):
        st.caption("Cannot verify your saved business criteria.")
        return
    if not saved:
        st.caption("No saved business criteria. The earnings scenario checks only the valuation assumptions.")
        return
    sources = {}
    _, cells = screen.comparison(candidate, record, holding, watchlist[holding][2](), saved, sources)
    fields = ("Business test", *saved.compare(None), "Review")
    st.html(view._wrap(view._table("Candidate against my saved business criteria", fields, [cells])))
    st.caption("Candidate minus holding in percentage points. Minimums · " + " · ".join(
        f"{name} {value} pp" for name, (_, value) in saved.compare(None).items()))
    screen.show_sources(st, sources, token)
    return saved


def render(st, root, profile, path, entry, rows, values, context, review_sources, token):
    if not st.checkbox("Could a watchlist company withstand the same earnings change?", key=token+"-peer"):
        return
    holding = path.change.plan.identity
    _, watchlist = review_sources(disclosures=False)
    choices = {k[0]: k for k in watchlist if eligible((k, holding), profile, watchlist)}
    if not choices:
        st.caption("No unheld companies in the current research list.")
        return
    name = st.selectbox("Unheld company for this earnings scenario", list(choices), index=None,
                        key=_scope(token, choices))
    if name not in choices:
        return
    key = choices[name]
    issuer, _, load = watchlist[key]
    record = load()
    now = context["now"]
    scope = _scope(token, key, path, entry, rows)
    criteria = _business(st, root, key, record, holding, watchlist, scope)
    if key in context["incomplete"] or not record.inventory or not record.saves:
        st.caption("Verify the candidate’s filing history before comparing earnings.")
        return
    candidate, issue = checked_valuation(issuer, record, context["checks"].get(key, {}), now)
    if not candidate:
        st.caption(f"{name} · {issue}")
        return
    if _period(candidate) != _period(path.change.current):
        st.caption("The checked close and annual EPS dates must match the holding.")
        return
    scope = _scope(scope, candidate)
    close, start, end = _period(candidate)
    st.text(f"{name} · {close} close {scenario_dollars(candidate['price'])} · Diluted EPS "
            f"{scenario_dollars(candidate['eps'])} for {start} to {end}", width="stretch")
    st.link_button(f"{name} · Annual earnings source · {end}", candidate["filing_ref"], key=scope+"-source")
    st.caption("Assume the same percentage change in exit EPS for both businesses. For the holding, sales "
               "move within each unflagged interval while later growth, margin and share count stay fixed. "
               "Apply the resulting EPS change to your candidate growth assumption. This shared shock is a "
               "hypothesis. No correlation, common business cause or candidate cash flow is inferred.")
    growth = st.number_input(f"{name} annual EPS growth before the shock (%)", value=None, key=scope+"-growth")
    percent = st.number_input(f"Portion of {holding[0]} to compare (%)", value=None, min_value=0., max_value=100.,
                              key=scope+"-slice")
    if growth is None or not percent:
        return
    try:
        eps, cases = requirements(path, candidate, growth, now.date())
    except ValueError as exc:
        st.caption(str(exc))
        return
    weight = stock_exposure(values, [holding[0]])[1]
    share, = _numbers(percent)
    st.text(f"Exit {path.change.end} · Before shock EPS · {holding[0]} {scenario_dollars(path.eps)} · "
            f"{name} {scenario_dollars(eps)} · Same annual price assumption {scenario_rate(path.change.plan.rate)}",
            width="stretch")
    result, checks = [], []
    for plan, _, row in rows:
        for (multiple, required, _), met in zip(cases, row.earnings, strict=True):
            change = exposure(row.span, path.case.year.filed + row.tail, path.first, met, eps, required, weight, share)
            checks.append((multiple, met, change.fit))
            after = scenario_weight(change.minimum)
            if change.minimum != change.maximum:
                after += " to " + scenario_weight(change.maximum)
            result.append((plan.event, row.span.label(), _multiple(multiple), "Met" if met else "Miss",
                           scenario_dollars(required), change.fit, scenario_weight(change.before), after))
    fields = ("Test", f"{holding[0]} sales", "Exit P/E", holding[0], f"{name} EPS needed",
              f"{name} meets", "Before", "After")
    st.html(view._wrap(view._table("Earnings exposure under the same shock", fields, result)))
    st.caption("All, some or none of each interval can meet the candidate’s EPS requirement. Before and after "
               "show only the contribution of the original position and its hypothetical replacement to "
               "exposure below this EPS target, as a percentage of all stocks. Rows overlap. Do not add them. "
               "Shared dependencies, other holdings and candidate DCF risk remain untested here.")
    from src.holdings_candidate_tradeoffs import render_limits
    render_limits(st, profile, root, now, values, holding[0], name, share, checks, criteria, review_sources,
                  _scope(scope, growth, values))
