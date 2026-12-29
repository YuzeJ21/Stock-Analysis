"""Intersect all possible earnings misses with the owner's reviewed dependency limits."""
from fractions import Fraction

from src import holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_candidate_limits import Interval, _LINKS, _bound, solve
from src.holdings_concentration import stock_exposure
from src.holdings_drivers import reviewed_business_groups
from src.holdings_portfolio_valuation import _multiple, _numbers
from src.holdings_scenarios import scenario_weight


def earnings_limits(values, holding, checks, cap):
    """The candidate can miss whenever it does not meet the target throughout the entire interval."""
    total = sum(Fraction(v) for v in values.values())
    weight = Fraction(values[holding])
    if not checks or not 0 <= cap <= 100 or not 0 < weight <= total:
        raise ValueError("Check the selected holding, cases and maximum exposure.")
    limits = {}
    for name, met, fit in checks:
        if type(met) is not bool or fit not in ("All", "Some", "None"):
            raise ValueError("Check the earnings comparison.")
        current = weight if not met else Fraction(0)
        candidate = weight if fit != "All" else Fraction(0)
        limits[name] = limits.get(name, Interval()).intersect(
            _bound(total, current, Fraction(cap), candidate-current))
    combined = Interval()
    for interval in limits.values():
        combined = combined.intersect(interval)
    return combined, limits


def _status(interval, share):
    units = Fraction(share) * 100
    if units.denominator != 1:
        return "Use a 0.01% step"
    return "Within" if interval.low <= units <= interval.high else "Outside"


def render_limits(st, profile, root, now, values, holding, candidate, share, checks, criteria, review_sources, token):
    if not st.checkbox("Can the same portion meet earnings and dependency limits?", key=token+"-both"):
        return
    st.caption("Choose the maximum weight of all stocks that this single position and its replacement can "
               "contribute to a missed EPS target. Every unflagged amount must pass at both multiples. "
               "A separate limit applies to each whole-portfolio business dependency.")
    eps = st.number_input("Maximum contribution to an EPS shortfall (%)", value=None, min_value=0., max_value=100.,
                          key=token+"-eps")
    default = float(criteria.cap) if criteria and criteria.cap else None
    limit = st.number_input("Maximum weight in each shared dependency (%)", min_value=0., max_value=100.,
                            value=default, key=_scope(token, criteria, "exposure"))
    if eps is None or limit is None:
        return
    eps_cap, group_cap = _numbers(eps, limit)
    common, by_case = earnings_limits(values, holding, checks, eps_cap)
    names = tuple(p.identity for p in profile.positions)
    summaries, _ = review_sources()
    selected = reviewed_business_groups(
        st, root, profile, summaries, names, now, prefix=token+"-combined",
        inputs=(values, checks, eps_cap, group_cap, candidate),
        explanation="Review current business links before testing the candidate’s hypothetical role.")
    if not selected:
        st.caption("Choose and review at least one current business dependency to combine the limits.")
        return
    scope = _scope(token, selected)
    members = [{link.ticker for link in group.links} for group in selected]
    labels = [f"{i}. {group.event}" for i, group in enumerate(selected, 1)]
    links = [_LINKS[st.selectbox(f"{candidate} under {label}", tuple(_LINKS), key=_scope(scope, i))]
             for i, label in enumerate(labels)]
    dependencies = solve(values, holding, members, links, group_cap)
    possible = common.intersect(dependencies.possible)
    certain = common.intersect(dependencies.certain)
    rows = [(f"EPS · {_multiple(multiple)}", interval.label, _status(interval, share))
            for multiple, interval in by_case.items()]
    rows.extend((label, interval.label, _status(interval, share)) for label, interval in (
        ("All earnings cases", common), ("Dependencies · unknowns unlinked", dependencies.possible),
        ("Dependencies · unknowns linked", dependencies.certain),
        ("Together · unknowns unlinked", possible), ("Together · unknowns linked", certain)))
    fields = ("Limits", f"Portion of {holding}", f"My {share.normalize():f}%")
    st.html(view._wrap(view._table("One portion across both limits", fields, rows)))
    details = []
    for group, (no, yes), label, link in zip(members, dependencies.bounds, labels, links, strict=True):
        current = scenario_weight(stock_exposure(values, group)[1])
        details.append((label, current, common.intersect(no).label, common.intersect(yes).label,
                        "Unknown" if link is None else "Linked" if link else "Unlinked"))
    fields = ("Dependency", "Current", "EPS + unlinked", "EPS + linked", "Assumption")
    st.html(view._wrap(view._table("Which dependency narrows the earnings range?", fields, details)))
    if not common.possible:
        st.text("No positive portion satisfies the earnings limit across every scenario.")
    elif not possible.possible:
        st.text("Even if every unknown link is absent, no portion satisfies both sets of limits.")
    elif not certain.possible:
        st.text("A common portion depends on at least one unverified link being absent.")
    elif possible != certain:
        st.text("Some portions require a link to be absent. Check the smaller range with all unknown links present.")
    st.caption("Each dependency row holds the earnings limit fixed and tests that dependency alone. The combined "
               "rows apply all selected dependencies together. Portions run from 0.01% through 100% of the "
               "reference holding in 0.01 percentage point steps. These limits do not evaluate candidate cash "
               "flow, business criteria or whether to make a change.")
