"""Find minimal joint rate shocks reaching an owner-defined share of all current stocks."""
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

from src import holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_dcf_rates import stress
from src.holdings_scenarios import scenario_weight
from src.holdings_shared_theses import _prices


@dataclass(frozen=True)
class Boundary:
    rise: int
    cut: int
    flagged: tuple


def limits(cases):
    """Use only shocks supported by every model included at the start."""
    rise = min(int((Decimal(".20") - Decimal(str(c.inputs["wacc"]))) * 10000) for c in cases.values())
    cut = min(int((Decimal(str(c.inputs["terminal_growth"])) + Decimal(".02")) * 10000) for c in cases.values())
    return min(rise, 1500), min(cut, 700)


def frontier(cases, values, decline, target):
    """Walk the monotone threshold once per whole-bp move. All verified projected flows are positive."""
    if not cases or not values or not cases.keys() <= values.keys() or not (0 < target <= 100 and 0 < decline < 100):
        raise ValueError("Check the holdings, value decline and required weight.")
    weights = {name: Fraction(v) for name, v in values.items()}
    needed = sum(weights.values()) * Fraction(str(target))/100
    if sum(weights[n] for n in cases) < needed:
        return ()
    rise, maximum_cut = limits(cases)
    steps = []
    for cut in range(maximum_cut+1):
        last = None
        while rise >= 0:
            names = tuple(n for n, c in cases.items() if stress(c, rise, cut).drop >= decline)
            if sum(weights[n] for n in names) < needed:
                break
            last = Boundary(rise, cut, names)
            rise -= 1
        if last:
            steps.append(last)
        if rise < 0:
            break
    return tuple(steps)


def _apply(state, token, point):
    state[token+"-rise"] = point.rise
    state[token+"-cut"] = point.cut


def render(st, cases, profile, checks, now, decline, token):
    if not st.checkbox("Which rate changes would reach my exposure limit?", key=token+"-inverse"):
        return
    values, day = _prices(profile, checks, now)
    if not values:
        st.caption("Verify current prices, dates and splits for all stocks before setting a portfolio limit.")
        return
    if decline is None:
        st.caption("Enter the EV decline to flag above. You can leave both rate changes blank.")
        return
    cap_rise, cap_cut = limits(cases)

    def weight(names):
        return scenario_weight(stock_exposure(values, names)[1])

    unavailable = sorted(values.keys()-cases.keys())
    st.caption(f"Verified models cover {weight(cases)} of all stock value at {day} closes. "
               f"Unmeasured · {', '.join(unavailable) or 'None'}. The common search stops at +{cap_rise} bp "
               f"WACC and a {cap_cut} bp terminal growth cut so every included model stays within its limits.")
    target = st.number_input("Stock weight to reach (%)", min_value=.01, max_value=100., value=None, step=.01,
                             key=token+"-target")
    if target is None:
        return
    steps = frontier(cases, values, decline, target)
    if not steps:
        st.caption("The verified models cannot establish this much exposure in their common range. Unmeasured "
                   "holdings remain unknown.")
        return
    scope = _scope(token, values, day, decline, target)
    st.text(f"{len(steps)} minimum combinations reach {target:g}% of all stocks with model EV down at least "
            f"{decline:g}%.", width="stretch")
    st.caption("Each combination is minimal in whole basis points. Reducing either nonzero change by one bp "
               "would leave the flagged stock weight below your target. Cash flows stay fixed. Model declines "
               "describe sensitivity and do not project portfolio returns.")

    def label(i):
        item = steps[i]
        return f"WACC +{item.rise} bp · Growth cut {item.cut} bp · {weight(item.flagged)}"

    index = st.selectbox("Inspect a minimum rate combination", range(len(steps)), format_func=label, key=scope)
    chosen = steps[index]
    rows = []
    for title, rise, cut in (("Selected", chosen.rise, chosen.cut),
                             ("One bp less WACC", chosen.rise-1, chosen.cut),
                             ("One bp less growth cut", chosen.rise, chosen.cut-1)):
        if min(rise, cut) < 0:
            continue
        names = [n for n, c in cases.items() if stress(c, rise, cut).drop >= decline]
        rows.append((title, rise, cut, ", ".join(names) or "None", weight(names)))
    fields = ("Scenario", "WACC rise (bp)", "Growth cut (bp)", "Flagged", "All-stock weight")
    st.html(view._wrap(view._table("Holdings at the exposure boundary", fields, rows)))
    st.button("Use this combination in the model comparison", key=scope+"-apply", on_click=_apply,
              args=(st.session_state, token, chosen))
