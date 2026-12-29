"""Compare post-filing revisions under the same event and on the same holdings at every step."""
from dataclasses import dataclass
from decimal import localcontext

from src import holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_earnings_hurdle import eps_gap_display
from src.holdings_event_valuation import Point, scenario_path
from src.holdings_growth_review import GrowthChange
from src.holdings_portfolio_valuation import _multiple
from src.holdings_scenarios import scenario_dollars, scenario_weight


@dataclass(frozen=True)
class Comparison:
    original: GrowthChange
    revised: GrowthChange
    before: dict[int, Point]
    after: dict[int, Point]

    def cases(self, step):
        """Hold each side fixed in turn. Compare lower with lower and higher with higher."""
        previous, current = self.before[step], self.after[step]
        rows = []
        with localcontext() as ctx:
            ctx.prec = 60
            for old, new in zip(previous.cases, current.cases, strict=True):
                gaps = old[2], current.eps-old[1], previous.eps-new[1], new[2]
                rows.append(tuple(eps_gap_display(gap, path=False) for gap in gaps))
        return rows

    def shortfalls(self, step):
        return tuple(all(state == "Below" for state, _ in column)
                     for column in zip(*self.cases(step), strict=True))


def _pair(entry, shifts, before):
    original, later, replay = entry
    if not later:
        return None, "No later plan."
    candidate = later[-1]
    revised, issue = replay(candidate)
    if not revised:
        return None, issue or "Cannot verify the latest plan."
    if (revised.plan != candidate or candidate.identity != original.plan.identity
            or original.current != revised.current):
        return None, "Need the same company, checked close and annual earnings evidence."
    if (original.end, original.remaining) != (revised.end, revised.remaining):
        return None, "Exit dates or remaining periods differ."
    if not candidate.operating:
        return None, "No operating assumptions in the latest plan."
    try:
        after = scenario_path(revised, shifts)
    except ValueError as exc:
        return None, str(exc)
    return Comparison(original, revised, before, after), ""


def _explain(states):
    original, business, requirement, final = states
    if original == final:
        if business != original or requirement != original:
            return "Changes offset"
        return "Still below both" if original else "Still meets or nears at least one"
    if business == requirement:
        cause = "either change alone" if business == final else "both changes needed"
    else:
        cause = "business inputs alone" if business == final else "requirements alone"
    return ("Entered · " if final else "Left · ") + cause


def _exposure(st, paired, weight):
    rows, effects = [], []
    for step, label in ((0, "No event"), (100, "Full event")):
        results = {name: pair.shortfalls(step) for name, pair in paired.items()}
        columns = [weight({k for k, flags in results.items() if flags[i]}) for i in range(4)]
        rows.append((label, *columns))
        for name, flags in results.items():
            effects.append((label, name, weight({name}), _explain(flags)))
    fields = ("Scenario", "Original", "New business only", "New requirements only", "Both revised")
    st.html(view._wrap(view._table("Stock value below both EPS requirements", fields, rows)))
    st.html(view._wrap(view._table("What changed the shortfall?", ("Scenario", "Holding", "Weight", "Result"), effects)))
    st.caption("Entered or left means crossing the threshold for falling short at both exit multiples. "
               "Business inputs are sales, earnings margin and diluted shares. Requirements come from your "
               "annual price assumption and exit multiples. The weights describe exposure to the scenario.")


def _details(st, paired):
    with st.expander("Inspect the plan changes and full event gaps"):
        rows = []
        for name, pair in paired.items():
            for label, change in (("Before filing", pair.original), ("Latest after filing", pair.revised)):
                p = change.plan
                sales, margin, shares = p.operating
                st.text(f"{name} · {label} · {p.saved_at} · Exit {change.end}\n"
                        f"USD {sales:,}M sales · {margin:,}% margin · {shares:,}M diluted shares · "
                        f"{p.rate:,}% annual price change · {_multiple(p.low)} to {_multiple(p.high)}",
                        width="stretch")
            start, end = pair.before[100], pair.after[100]
            for old, new, gaps in zip(start.cases, end.cases, pair.cases(100), strict=True):
                rows.append((name, f"{_multiple(old[0])} → {_multiple(new[0])}",
                             f"{scenario_dollars(start.eps)} → {scenario_dollars(end.eps)}",
                             f"{scenario_dollars(old[1])} → {scenario_dollars(new[1])}",
                             *(f"{state} · {value}" for state, value in gaps)))
        fields = ("Holding", "Exit P/E", "Event EPS", "EPS required", "Original gap", "Business only",
                  "Requirements only", "Revised gap")
        st.html(view._wrap(view._table("Full event EPS gaps under both plans", fields, rows)))
        st.caption("Lower multiples are compared together, as are higher multiples. A gap within half a cent "
                   "of zero is Near. Both plans use the same event assumptions.")


def compare_revisions(st, version, values, linked, available, changes, paths, close):
    receipt = tuple((key, available[key][0], tuple(available[key][1])) for key in changes)
    if not any(later for _, _, later in receipt):
        st.caption("Save a plan after a filing to compare both versions under this event.")
        return
    if not st.checkbox("Replay the event with my latest post-filing plans", key=_scope(version, receipt)):
        return
    paired = {}
    for key, shifts in changes.items():
        name = key[0]
        pair, issue = _pair(available[key], shifts, paths[name])
        if pair:
            paired[name] = pair
        else:
            st.caption(f"{name} · {issue}")

    def weight(names):
        return scenario_weight(stock_exposure(values, names)[1])

    missing = linked.difference(paired)
    st.caption(f"Paired plans · {weight(paired)} of all stock value at the {close} close. "
               f"Linked without a comparison · {weight(missing)} ({', '.join(sorted(missing)) or 'none'}). "
               "All four columns use the same companies. Only the latest plan after each filing is considered.")
    if paired:
        _exposure(st, paired, weight)
        _details(st, paired)
