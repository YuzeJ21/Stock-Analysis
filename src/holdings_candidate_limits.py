"""Intersect concentration constraints without adding overlapping groups or reallocating positions."""
from dataclasses import dataclass
from fractions import Fraction
from math import ceil, floor

from src import holdings_review as view
from src.holdings_analytics import analyze_holdings
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure, stock_values
from src.holdings_drivers import reviewed_business_groups
from src.holdings_scenarios import _hold, _scenario_key, scenario_weight

_LINKS = {"Unknown": None, "Assume linked": True, "Assume unlinked": False}


@dataclass(frozen=True)
class Interval:
    """Inclusive number of hundredths of a percent of a single holding."""
    low: int = 1
    high: int = 10_000

    def intersect(self, other):
        return Interval(max(self.low, other.low), min(self.high, other.high))

    @property
    def possible(self):
        return self.low <= self.high

    @property
    def label(self):
        if not self.possible:
            return "None"
        first = f"{self.low / 100:.2f}%"
        return first if self.low == self.high else f"{first} to {self.high / 100:.2f}%"


def _bound(total, amount, cap, slope):
    # Slope includes the change in the basket denominator at an earlier close.
    slack = cap * 100 * total - 10_000 * amount
    if slope == 0:
        return Interval() if slack >= 0 else Interval(1, 0)
    limit = slack / slope
    if slope > 0:
        return Interval(high=min(10_000, floor(limit)))
    return Interval(low=max(1, ceil(limit)))


@dataclass(frozen=True)
class Joint:
    possible: Interval
    certain: Interval
    bounds: tuple

    @property
    def outcome(self):
        if not self.possible.possible:
            return "No common size"
        if not self.certain.possible:
            return "Depends on links"
        return "Same range" if self.possible == self.certain else "Some sizes depend on links"

    def sensitivity(self, i):
        if not self.possible.possible:
            return "Check conflicting limits"
        if not self.possible.intersect(self.bounds[i][1]).possible:
            return "Must be unlinked for any size"
        if self.possible.intersect(self.bounds[i][1]) != self.possible:
            return "Link narrows the range"
        return "No effect on common sizes"


def solve(values, source, groups, links, cap, *, replacement=None):
    """Unknown membership can only increase exposure, even when the funding stock is linked."""
    amounts = {k: Fraction(v) for k, v in values.items()}
    total, ceiling = sum(amounts.values()), Fraction(cap)
    if (not groups or source not in amounts or min(amounts.values()) <= 0 or not 0 <= ceiling <= 100
            or any(v is not None and type(v) is not bool for v in links)):
        raise ValueError("Check the source holding, prices and exposure limit.")
    sold = amounts[source]
    bought = sold if replacement is None else Fraction(replacement)
    if bought <= 0:
        raise ValueError("Check the candidate price.")
    adjustment = ceiling * (bought - sold) / 100
    possible, certain = Interval(), Interval()
    bounds = []
    for group, linked in zip(groups, links, strict=True):
        members = set(group)
        if not members or not members <= amounts.keys():
            raise ValueError("Check the companies linked to each dependency.")
        current = sum(amounts[k] for k in members)
        removed = sold if source in members else 0
        pair = tuple(_bound(total, current, ceiling, candidate * bought - removed - adjustment)
                     for candidate in (False, True))
        possible = possible.intersect(pair[linked is True])
        certain = certain.intersect(pair[linked is not False])
        bounds.append(pair)
    return Joint(possible, certain, tuple(bounds))


def render_joint(st, root, profile, checks, now, choices, summaries, holding, outcomes, cap, token, watchlist):
    result = analyze_holdings(profile.positions, checks, today=now.date(), positions_as_of=profile.as_of)
    if issue := _hold(result):
        st.caption("Joint comparison unavailable. " + issue)
        return
    scope = _scenario_key(result, True, (token, profile.revision, holding, tuple(choices)))
    st.caption("Choose at least two saved assumptions. Test the same hypothetical replacement of the reference "
               "holding against every dependency separately. Overlapping exposures are never added.")
    reviewed = reviewed_business_groups(
        st, root, profile, summaries, tuple(p.identity for p in profile.positions), now,
        prefix=scope, inputs=(scope, cap),
        explanation="Check the current disclosures for each group. The candidate's role is a separate assumption.")
    if reviewed is None or len(reviewed) < 2:
        return
    if any(group not in choices for group in reviewed):
        st.caption("Shared links changed. Reopen the candidate comparison.")
        return
    values = stock_values(result["positions"])
    members = [{link.ticker for link in group.links} for group in reviewed]
    names = [f"{i}. {group.event}" for i, group in enumerate(reviewed, 1)]
    st.caption(f"{result['as_of']} close · Model replacing part of {holding[0]} "
               f"({scenario_weight(stock_exposure(values, [holding[0]])[1])} of all stock value). "
               f"Maximum per dependency · {cap}%. Each candidate is tested separately.")
    scenario = _scope(scope, reviewed)
    summary, details, assumptions = [], [], {}
    for key, outcome in outcomes.items():
        with st.expander(f"{key[0]} · Set hypothetical business links"):
            selected = [st.selectbox(f"{key[0]} · {name}", tuple(_LINKS), key=_scope(scenario, key, i))
                        for i, name in enumerate(names)]
        links = [_LINKS[label] for label in selected]
        assumptions[key] = tuple(links)
        joint = solve(values, holding[0], members, links, cap)
        summary.append((key[0], outcome, joint.possible.label, joint.certain.label, joint.outcome))
        for i, (low, high) in enumerate(joint.bounds):
            current = stock_exposure(values, members[i])[1]
            note = joint.sensitivity(i) if links[i] is None else selected[i]
            details.append((key[0], names[i], scenario_weight(current), low.label, high.label, note))
    fields = ("Candidate", "Business test", "If unknowns unlinked", "If unknowns linked", "Across dependencies")
    st.html(view._wrap(view._table("Replacement sizes within every exposure limit", fields, summary)))
    st.caption(f"Ranges are percentages of {holding[0]}, from 0.01% through 100% in 0.01 point steps. A size "
               "in the linked column works either way for every unknown. Equality meets the limit. None means "
               "no positive step fits. These are research scenarios only. Positions and links stay unchanged.")
    fields = ("Candidate", "Dependency", "Now", "If unlinked", "If linked", "What to check")
    st.html(view._wrap(view._table("Where the exposure limits conflict", fields, details)))
    st.caption("Each row tests one limit in isolation. For an unknown link, the last column shows how adding "
               "that link would change the combined range if the other unknowns stayed unlinked.")
    if st.checkbox("Check these sizes across 22 closes", key=scenario+"-history"):
        from src.holdings_replacement_history import render_history
        key = st.selectbox("Candidate for the price history", list(assumptions), format_func=lambda k: k[0],
                           key=scenario+"-candidate")
        render_history(st, profile, watchlist[key][0], checks, now, result["as_of"], values, holding[0], names,
                       members, assumptions[key], cap, scenario)
