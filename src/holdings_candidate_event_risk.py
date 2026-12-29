"""Compare a watchlist business with a holding across one shared demand change."""
from dataclasses import dataclass
from decimal import localcontext

from src import holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_candidate_resilience import matched_targets
from src.holdings_concentration import stock_exposure
from src.holdings_event_limits import boundaries, shortfalls
from src.holdings_event_valuation import Demand, scenario_path
from src.holdings_portfolio_valuation import _multiple, _numbers
from src.holdings_research_priority import eligible
from src.holdings_research_priority_ui import checked_valuation
from src.holdings_scenarios import scenario_dollars, scenario_rate, scenario_weight


@dataclass(frozen=True)
class Inputs:
    operating: tuple


@dataclass(frozen=True)
class Hypothesis:
    """Only the owner's temporary inputs and the two checked exit requirements."""
    plan: Inputs
    updated: tuple


@dataclass(frozen=True)
class Result:
    start: int
    end: int
    below: frozenset
    before: tuple
    after: tuple

    @property
    def effect(self):
        if self.before[0] == self.after[0]:
            return "Unchanged"
        return "Lower" if self.before[0] > self.after[0] else "Higher"


def compare(values, linked, models, source, candidate, proposed, portion):
    """Hold the rest of the stock basket fixed, including unmodeled companies in both upper bounds."""
    if (not 0 < portion <= 100 or source not in models or candidate in values or
            not models.keys() <= linked <= values.keys() or min(values.values()) <= 0):
        raise ValueError("Check the source holding, candidate, stock values and hypothetical portion.")
    combined = {**models, candidate: proposed}
    if (not all(isinstance(shock, Demand) for _, shock in combined.values())
            or len({shock.change for _, shock in combined.values()}) != 1):
        raise ValueError("Use the same demand change for all companies.")
    missing = linked - models.keys()
    with localcontext() as ctx:
        ctx.prec = 128
        moved = values[source] * portion / 100
        mix = {**values, source: values[source] - moved, candidate: moved}

    def weights(basket, names):
        affected = names & basket.keys()
        return stock_exposure(basket, affected)[1], stock_exposure(basket, affected | missing)[1]

    return [Result(start, end, names, weights(values, names), weights(mix, names))
            for start, end, names in shortfalls(combined)]


def _weight(bounds):
    low, high = bounds
    return scenario_weight(low) if low == high else f"{scenario_weight(low)} to {scenario_weight(high)}"


def _targets(name, model):
    points = scenario_path(*model, steps=(0, 100))
    rows = []
    for i, (multiple, target, *_) in enumerate(points[0].cases):
        events = boundaries(*model, case=i)
        # Each demand path is affine in the fraction of the shock, with at most one transition.
        if len(events) == 1:
            misses = "Throughout" if events[0] else "Never"
        else:
            tick = max(events)
            misses = f"Through {(tick - 1) / 100:.2f}%" if events[0] else f"From {tick / 100:.2f}%"
        rows.append((name, _multiple(multiple), scenario_dollars(target), scenario_dollars(points[0].eps),
                     scenario_dollars(points[100].eps), misses))
    return rows


def _show(st, rows, source, name, models, proposed, values, linked, portion):
    details = _targets(source, models[source]) + _targets(name, proposed)
    weight = stock_exposure(values, [source])[1]
    st.text(f"{portion.normalize():f}% of {source} represents {scenario_weight(weight * portion / 100)} of stocks.")
    higher = next((row for row in rows if row.effect == "Higher"), None)
    lower = next((row for row in rows if row.effect == "Lower"), None)
    def start(row):
        return f"{row.start / 100:.2f}% of event" if row else "Never"
    st.text(f"First higher exposure · {start(higher)}   |   First lower exposure · {start(lower)}")
    result = []
    for row in rows:
        span = f"{row.start / 100:.2f}%"
        if row.start != row.end:
            span += f" to {row.end / 100:.2f}%"
        result.append((span, ", ".join(sorted(row.below & linked)) or "—", "Yes" if name in row.below else "No",
                       _weight(row.before), _weight(row.after), row.effect))
    fields = ("Share of event", "Holdings below both", f"{name} below both", "Current", "Hypothetical", "Exposure")
    st.html(view._wrap(view._table("Weight below both EPS targets under the same demand change", fields, result)))
    missing = linked - models.keys()
    if missing:
        st.caption(f"Unmodeled · {', '.join(sorted(missing))}. Each range counts none to all of that weight "
                   "below target. The same unknown outcomes apply to both baskets.")
    fields = ("Company", "Exit P/E", "Required EPS", "Before demand", "Full event", "Below target")
    st.html(view._wrap(view._table("When each business misses its earnings targets", fields, details)))
    st.caption("Each company counts once at the checked close if it misses both EPS targets by at least $0.005. "
               "Event percentages include both endpoints on a 0.01 percentage point grid. Only linked holdings "
               "and the temporary candidate are tested. This scenario leaves investment returns unknown.")


def render(st, profile, values, linked, available, changes, context, review_sources, token):
    if not st.checkbox("Would a watchlist company reduce exposure to this demand change?", key=token+"-candidate"):
        return
    models = {k[0]: (available[k][0], shock) for k, shock in changes.items()}
    scope = _scope(token, models, values, linked)
    by_name = {key[0]: key for key in changes}
    source = st.selectbox("Compare against a modeled holding", list(by_name), key=scope+"-holding")
    holding = by_name[source]
    _, watchlist = review_sources(disclosures=False)
    choices = {k[0]: k for k in watchlist if eligible((k, holding), profile, watchlist)}
    if not choices:
        st.caption("No unheld companies in the current research list.")
        return
    name = st.selectbox("Watchlist business for this demand scenario", list(choices), index=None,
                        key=_scope(scope, source, choices))
    if name not in choices:
        return
    key = choices[name]
    issuer, _, load = watchlist[key]
    record = load()
    if key in context["incomplete"] or not record.inventory or not record.saves:
        st.caption("Verify the candidate’s filing history before comparing earnings.")
        return
    now = context["now"]
    subject, issue = checked_valuation(issuer, record, context["checks"].get(key, {}), now)
    if not subject:
        st.caption(f"{name} · {issue}")
        return
    change, shock = models[source]
    try:
        cases = matched_targets(change, subject, tuple(c[0] for c in change.updated), now.date())
    except ValueError as exc:
        st.caption(str(exc))
        return
    key = _scope(scope, source, key, subject)
    st.text(f"{name} · {subject['price_date']} close {scenario_dollars(subject['price'])} · "
            f"Diluted EPS {scenario_dollars(subject['eps'])} for {subject['period_start']} to {subject['period_end']}")
    st.link_button(f"{name} · Annual earnings source", subject["filing_ref"], key=key+"-source")
    st.caption(f"Use {source}’s {change.end} exit, {scenario_rate(change.plan.rate)} annual price assumption "
               f"and both exit multiples. Apply the same {scenario_rate(shock.change)} demand change to your "
               f"assumed share of {name} sales. Enter company-wide exit estimates before this event on the "
               "same diluted share basis. Zero exposure is an explicit assumption. Nothing is saved.")
    left, right = st.columns(2)
    sales = left.number_input(f"{name} exit sales (USD millions)", value=None, key=key+"-sales")
    margin = left.number_input(f"{name} exit earnings margin (%)", value=None, key=key+"-margin")
    shares = left.number_input(f"{name} exit diluted shares (millions)", value=None, key=key+"-shares")
    exposed = right.number_input(f"{name} sales exposed (%)", min_value=0., max_value=100., value=None, key=key+"-share")
    flow = right.number_input(f"{name} earnings per changed sales dollar (cents)", value=None, key=key+"-flow")
    size = right.number_input(f"Portion of {source} replaced in this test (%)", value=None, min_value=0.,
                              max_value=100., key=key+"-size")
    if None in (sales, margin, shares, exposed, flow, size):
        return
    try:
        portion, = _numbers(size)
        model = Hypothesis(Inputs((sales, margin, shares)), tuple(cases)), Demand(shock.change, exposed, flow)
        rows = compare(values, linked, models, source, name, model, portion)
        _show(st, rows, source, name, models, model, values, linked, portion)
    except ValueError as exc:
        st.caption(str(exc))
