"""Show exactly which unresolved classifications can determine a portfolio exposure limit."""
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from itertools import combinations

from src import holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_scenarios import scenario_weight
from src.personal_research_list import MAX_TRACKED_ISSUERS


@dataclass(frozen=True)
class Bounds:
    low: Decimal
    high: Decimal
    breach: tuple
    clear: tuple

    @property
    def status(self):
        if self.breach == ((),):
            return "Above limit"
        if self.clear == ((),):
            return "Within limit"
        return "Unresolved"


def resolve(values, flagged, missing, limit):
    """Find all inclusion-minimal proofs in each direction. Equality stays within the limit."""
    flagged, missing = set(flagged), set(missing)
    if (not values or len(values) > MAX_TRACKED_ISSUERS or not 0 <= limit <= 100
            or any(v <= 0 for v in values.values()) or flagged & missing or (flagged | missing) - values.keys()):
        raise ValueError("Check the complete basket, limit and unknown exposures.")
    costs = {k: Fraction(v) for k, v in values.items()}
    cap = Fraction(str(limit)) * sum(costs.values()) / 100
    base = sum(costs[n] for n in flagged)
    upper = base + sum(costs[n] for n in missing)
    positive, negative = [], []
    for size in range(len(missing)+1):
        for names in combinations(sorted(missing), size):
            amount = sum(costs[n] for n in names)
            # Positive weights mean that checking single deletions proves minimality.
            if base + amount > cap and all(base+amount-costs[n] <= cap for n in names):
                positive.append(names)
            if upper - amount <= cap and all(upper-amount+costs[n] > cap for n in names):
                negative.append(names)
    return Bounds(stock_exposure(values, flagged)[1], stock_exposure(values, flagged | missing)[1],
                  tuple(positive), tuple(negative))


def render_resolution(st, values, flagged, gaps, scope):
    if not gaps:
        return
    token = _scope(scope, values, sorted(flagged), gaps)
    if not st.checkbox("Which missing results could change my exposure conclusion?", key=token+"-inspect"):
        return
    limit = st.number_input("Stock weight limit for this scenario (%)", min_value=0., max_value=100.,
                            value=None, key=token+"-cap")
    if limit is None:
        return
    case = resolve(values, flagged, gaps, limit)
    st.text(f"{case.status} · Flagged weight {scenario_weight(case.low)} to {scenario_weight(case.high)} "
            f"· Limit {limit:g}%", width="stretch")
    st.caption("The range treats every unmeasured holding as potentially flagged or clear. "
               "Equality with the portfolio limit is allowed. These are hypothetical classifications. "
               "Resolving an evidence gap may still leave the model unsupported.")
    if case.status != "Unresolved":
        st.caption("No result from the missing holdings alone can change this conclusion at the current weights.")
        return
    # A holding can change the conclusion under some combination of the other results exactly
    # when it belongs to an inclusion-minimal group that proves a breach.
    relevant = {name for group in case.breach for name in group}
    rows = []
    for name in sorted(gaps, key=lambda n: (n not in relevant, -values[n], n)):
        alone = "Above limit" if (name,) in case.breach else "Unresolved"
        clear = "Within limit" if (name,) in case.clear else "Unresolved"
        rows.append((name, scenario_weight(stock_exposure(values, {name})[1]), gaps[name],
                     alone, clear, "Yes" if name in relevant else "No"))
    fields = ("Holding", "Weight", "What to check", "If flagged", "If clear", "Can change conclusion")
    st.html(view._wrap(view._table("Missing evidence that can change the limit", fields, rows)))
    st.caption("Each row resolves only one holding. Yes means that at least one combination of other findings "
               "makes this holding decisive. It does not assign a likelihood.")
    for groups, verb, result in ((case.breach, "flagged", "exceed"), (case.clear, "clear", "stay within")):
        minimum = len(groups[0])
        shortest = [" + ".join(group) for group in groups if len(group) == minimum]
        st.text(f"Fewest {verb} results to {result} the limit regardless of other outcomes · {minimum}",
                width="stretch")
        if len(shortest) > 4:
            st.selectbox(f"View all {len(shortest)} shortest {verb} combinations", shortest, key=_scope(token, limit, verb))
        else:
            st.text(" or ".join(shortest), width="stretch")
    choices = sorted(relevant)
    choice = st.multiselect("Assume these unresolved holdings are flagged", choices, key=_scope(token, limit, "yes"))
    rest = [x for x in choices if x not in choice]
    cleared = st.multiselect("Assume these unresolved holdings are clear", rest, key=_scope(token, limit, choice))
    if not choice and not cleared:
        return
    trial = resolve(values, flagged | set(choice), gaps.keys()-set(choice)-set(cleared), limit)
    st.text(f"Hypothetical · {trial.status} · {scenario_weight(trial.low)} to {scenario_weight(trial.high)}",
            width="stretch")
    st.caption("No holding, filing, model or review decision is changed.")
