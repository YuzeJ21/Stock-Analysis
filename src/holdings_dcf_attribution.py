"""Which individual or joint changes cross the owner's saved-model decline threshold?"""
from decimal import Decimal, localcontext
from itertools import permutations
from math import isfinite

from src import holdings_review as view
from src.holdings_concentration import stock_exposure, stock_values
from src.holdings_dcf_rates import stress
from src.holdings_scenarios import scenario_weight

_SALES, _WACC, _GROWTH = 1, 2, 4
_NAMES = {_SALES: "Sales", _WACC: "WACC", _GROWTH: "Terminal growth"}
_ALL = _SALES | _WACC | _GROWTH
_SETS = tuple(sorted(range(_ALL+1), key=int.bit_count))


def declines(case, rise, cut, loss):
    """Percent EV declines for all subsets, using the same original FCFF path and margin."""
    if type(loss) not in (int, float) or not isfinite(loss) or not 0 <= loss < 100:
        raise ValueError("Use a sales cut from zero to less than 100%.")
    result = {}
    with localcontext() as ctx:
        ctx.prec = 64
        sales = Decimal(str(loss))
        for mask in (0, _WACC, _GROWTH, _WACC | _GROWTH):
            scenario = stress(case, rise if mask & _WACC else 0, cut if mask & _GROWTH else 0)
            financing = Decimal(str(scenario.drop)) if mask else Decimal(0)
            result[mask] = financing
            # With constant margins the sales cut scales both the explicit and terminal cash flows.
            result[mask | _SALES] = sales + (1 - sales / 100) * financing
    return result


def crossing_sets(path, threshold, *, undo=False):
    """Inclusion-minimal combinations sufficient to cross, or to clear the flag from the full scenario."""
    found = []
    for mask in _SETS[1:]:
        crosses = path[_ALL ^ mask if undo else mask] >= threshold
        if crosses != undo and not any(mask & other == other for other in found):
            found.append(mask)
    return tuple(found) if path[_ALL] >= threshold else ()


def contributions(path):
    """Average marginal effect across all orders. Works for percentage points and binary flags."""
    totals = dict.fromkeys(_NAMES, Decimal(0))
    with localcontext() as ctx:
        ctx.prec = 64
        for order in permutations(_NAMES):
            before = 0
            for driver in order:
                after = before | driver
                totals[driver] += path[after] - path[before]
                before = after
        return {driver: value / 6 for driver, value in totals.items()}


def _label(mask):
    return " + ".join(label for bit, label in _NAMES.items() if bit & mask) or "Saved"


def _paths(paths, threshold):
    rows = []
    for name, path in paths.items():
        change = contributions(path)
        enough = crossing_sets(path, threshold)
        reverse = crossing_sets(path, threshold, undo=True)
        rows.append((name, scenario_weight(path[_ALL]), *(scenario_weight(change[k]) for k in _NAMES),
                     " or ".join(map(_label, enough)) or "Below threshold",
                     " or ".join(map(_label, reverse)) or "—"))
    return rows


def _portfolio(st, paths, threshold, basket):
    values = stock_values(basket["positions"])
    exposed = {mask: {name for name, path in paths.items() if path[mask] >= threshold} for mask in _SETS}
    weights = {mask: stock_exposure(values, names)[1] for mask, names in exposed.items()}
    shares = contributions(weights)
    names = exposed[_ALL]
    omitted = values.keys() - paths.keys()
    st.text(f"Combined · {scenario_weight(weights[_ALL])} of stocks cross the threshold · "
            f"Unmeasured {scenario_weight(stock_exposure(values, omitted)[1])} at the {basket['as_of']} close")
    rows = []
    for driver in sorted(_NAMES, key=lambda k: -shares[k]):
        removed = names - exposed[_ALL ^ driver]
        rows.append((_label(driver), scenario_weight(weights[driver]), scenario_weight(shares[driver]),
                     scenario_weight(stock_exposure(values, removed)[1]), ", ".join(sorted(removed)) or "None"))
    fields = ("Change", "Flagged alone", "Share of stock weight attributed", "Cleared by reversing",
              "Holdings cleared")
    st.html(view._wrap(view._table("Which assumption drives exposure?", fields, rows)))
    st.caption("Attribution averages the stock weight newly flagged as each input changes in all six orders. "
               "These shares add to the combined flagged weight before display rounding. Reversing one change "
               "holds the other two in place. The same holding may clear under more than one reversal.")
    if omitted:
        st.text("Outside every comparison · " + ", ".join(sorted(omitted)))
    st.caption("Weights include all confirmed stocks in the denominator. They describe exposure to modeled "
               "enterprise value declines. They do not predict stock losses or the probability of the event.")
    return exposed, weights


def render(st, cases, results, basket, selected, rise, cut, loss, decline):
    threshold = Decimal(str(decline))
    paths = {}
    for name in results:
        try:
            paths[name] = declines(cases[name], rise, cut, loss)
        except (ArithmeticError, ValueError) as exc:
            st.caption(f"{name} · {exc}")
    if not paths:
        return
    st.text(f"Flag at least {decline:g}% lower enterprise value · Sales −{loss:g}% · WACC +{rise} bp "
            f"· Terminal growth −{cut} bp")
    st.caption("Keep the saved cash margins fixed. Lower the level of sales in every projection year and "
               "the terminal period. Each comparison uses the same models, before any margin recovery.")
    if basket:
        exposed, weights = _portfolio(st, paths, threshold, basket)
    fields = ("Holding", "Combined EV decline", "From sales", "From WACC", "From terminal growth",
              "Enough to trigger", "Reverse to clear")
    st.html(view._wrap(view._table("Which changes matter together?", fields, _paths(paths, threshold))))
    st.caption("Each EV contribution averages the extra decline across all six orders. Each combination shown "
               "is sufficient on its own. Removing any one part of that combination makes it insufficient.")
    with st.expander("Trace all eight valuation scenarios"):
        fields = ["Changes"]
        if selected in paths:
            fields.extend((f"{selected} EV decline", "Flag"))
        if basket:
            fields.extend(("Flagged holdings", "Stock weight"))
        rows = []
        for mask in _SETS:
            row = [_label(mask)]
            if selected in paths:
                drop = paths[selected][mask]
                row.extend((scenario_weight(drop), "Yes" if drop >= threshold else "No"))
            if basket:
                row.extend((", ".join(sorted(exposed[mask])) or "None", scenario_weight(weights[mask])))
            rows.append(row)
        st.html(view._wrap(view._table("Every combination of the three assumptions", fields, rows)))
