"""Detect common changes in saved valuation inputs without adding returns across different dates."""
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_filing_impact import _percent
from src.holdings_scenarios import scenario_weight
from src.monitor_brief import _MODEL_FIELDS
from src.online_research_tools import _finite, run_online_scenario

OPEN = "Which inputs moved several valuations together?"
TITLE = "Exposure to a common change in my models"
DETAIL = "What if I kept this input unchanged?"
UP, DOWN = "Raised EV", "Lowered EV"
MIXED, FLAT, UNKNOWN = "Order sensitive", "No effect", "Unverified"
LABELS = (UP, DOWN, MIXED, FLAT, UNKNOWN)


@dataclass(frozen=True)
class Effect:
    start: Fraction
    finish: Fraction
    alone: Fraction
    without: Fraction

    @property
    def first(self):
        return self.alone - self.start

    @property
    def last(self):
        return self.finish - self.without

    @property
    def direction(self):
        if min(self.first, self.last) > 0:
            return UP
        if max(self.first, self.last) < 0:
            return DOWN
        return MIXED if self.first or self.last else FLAT

    @property
    def removing(self):
        change = self.finish-self.start
        rest = self.without-self.start
        if not change:
            return "Originally flat"
        if not rest:
            return "Erases move"
        return "Reverses move" if change*rest < 0 else "Same direction"


def replay(case):
    """Swap one entered input at a time, preserving any induced change in applied growth."""
    old, new = case.before.inputs, case.after.inputs
    changed = {field for field, _ in _MODEL_FIELDS if old[field] != new[field]}
    cache = {frozenset(): case.prior.enterprise, frozenset(changed): case.closing}
    if not changed and case.prior.enterprise != case.closing:
        return {}

    def price(fields):
        key = frozenset(fields)
        if key not in cache:
            trial = run_online_scenario(case.snapshot["context"], old | {k: new[k] for k in key})
            value = trial.get("enterprise_value")
            cache[key] = (Fraction(str(value)) if trial["status"] == "calculated" and _finite(value) else None)
        return cache[key]

    effects = {}
    for field, _ in _MODEL_FIELDS:
        alone = price(changed.intersection({field}))
        without = price(changed - {field})
        if alone is not None and without is not None:
            effects[field] = Effect(case.prior.enterprise, case.closing, alone, without)
    return effects


def partition(members, field, effects, filed, cases):
    """An owner link must predate both the lock and the baseline DCF, including in the union."""
    groups = {label: [] for label in LABELS}
    for key, stamp in members.items():
        effect = effects.get(key, {}).get(field)
        if effect and stamp and stamp >= min(_utc_timestamp(filed[key].entry.saved_at),
                                            _utc_timestamp(cases[key].before.saved)):
            effect = None
        groups[effect.direction if effect else UNKNOWN].append(key)
    return groups


def _display(field, value):
    if field == "forecast_years":
        return str(value)
    return f"{(Decimal(str(value))*100).normalize():f}%"


def render(st, cases, filed, sets, values, token):
    if not st.checkbox(OPEN, key=token+"-inputs"):
        return
    name = st.selectbox("Businesses to compare", tuple(sets), index=len(sets)-1, key=token+"-business")
    members = sets[name]
    effects = {k: replay(cases[k]) for k in members if k in cases}
    fields = dict(_MODEL_FIELDS)
    groups = {f: partition(members, f, effects, filed, cases) for f in fields}

    def describe(keys):
        if not keys:
            return "—"
        names = sorted(k[0] for k in keys)
        weight = " · " + scenario_weight(stock_exposure(values, names)[1]) if values else ""
        return ", ".join(names) + weight

    def count(field):
        return max(len(groups[field][d]) for d in (UP, DOWN))

    ranked = sorted(fields, key=count, reverse=True)
    rows = [(fields[field], *(describe(groups[field][d]) for d in LABELS)) for field in ranked]
    st.html(view._wrap(view._table(TITLE, ("Input", *LABELS), rows)))
    st.caption("Ranked by the most holdings moving in one direction. Change just this input first, then try it "
               "last with all other new inputs in place. A direction requires both tests to agree. Missing saves, "
               "invalid combinations and links saved too late stay unverified. Weights use all current stocks when "
               "available. A holding can appear under several inputs. Do not add rows.")
    if count(ranked[0]) < 2:
        st.caption("No single input moved two verified valuations in the same direction in both tests.")
    choices = [field for field in ranked if len(groups[field][UNKNOWN]) < len(members)]
    if not choices:
        return
    field = st.selectbox("Inspect a common input", choices, format_func=fields.get, key=_scope(token, name))
    rows, changed = [], []
    for key in members:
        if key in groups[field][UNKNOWN]:
            continue
        case, effect = cases[key], effects[key][field]
        before, after = case.before.inputs[field], case.after.inputs[field]
        start = effect.start
        rows.append((key[0], _display(field, before)+" → "+_display(field, after),
                     _percent(effect.first/start), _percent(effect.last/start),
                     _percent((effect.finish-start)/start), _percent((effect.without-start)/start), effect.removing))
        if effect.removing in ("Erases move", "Reverses move"):
            changed.append(key)
    headers = ("Stock", "Entered", "Applied first", "Applied last", "Saved EV change", "Without input change",
               "Effect of removal")
    st.html(view._wrap(view._table(DETAIL, headers, rows)))
    if changed:
        st.text(f"Restoring just the earlier {fields[field]} erases or reverses the move for {describe(changed)}.",
                width="stretch")
    st.caption("Every percentage uses that company’s pre-filing enterprise value. The last-input effect plus "
               "the change without this input equals the saved change before rounding. Applied growth is recalculated "
               "at each step. These are model sensitivities across company-specific dates, not investment returns.")
