"""Translate a remaining-sales estimate into checked growth inputs on the model saved before lock."""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, replace
from decimal import Decimal, ROUND_HALF_UP, localcontext
from fractions import Fraction
from functools import lru_cache
import re

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_dcf_progress import verified_dcf, year_one
from src.holdings_estimate_benchmark import _amount
from src.holdings_filing_impact import _percent
from src.holdings_forecast_offsets import _money
from src.online_research_tools import run_online_scenario

OPEN = "Preview growth inputs for a revised annual sales target"
TITLE = "Growth paths behind these remaining sales"
OWN = "My remaining sales"
MIX = "Hold remaining sales from the DCF mix"
LOCK = "Hold remaining sales from my lock"


@dataclass(frozen=True)
class Point:
    bp: int
    sales: Decimal
    rates: tuple
    first: float
    cash: float
    ev: Fraction


def _input(bp):
    # Replicate the Workbench percentage entry, including the division at the WACC boundary.
    return (bp / 100) / 100


def solve(case, snapshot, desired, filed):
    """Exact grid matches or nearest nonnegative remainder on each side, without crossing a growth reset."""
    if (desired < filed or desired <= 0 or snapshot["snapshot_sha256"] != case.snapshot_sha256
            or snapshot["snapshot_id"] != case.snapshot_id or snapshot["saved_at"] != case.saved):
        raise ValueError("Check the annual target and the saved model.")
    context = snapshot["context"]
    original = run_online_scenario(context, case.inputs)
    if (original["status"] != "calculated" or original["enterprise_value"] != case.model["enterprise_value"]
            or original["assumptions"]["growth_path"] != case.model["assumptions"]["growth_path"]):
        raise ValueError("The model at lock cannot be reproduced.")

    @lru_cache(maxsize=None)
    def point(bp):
        trial = run_online_scenario(context, case.inputs | {"revenue_growth": _input(bp)})
        if trial["status"] != "calculated" or not trial["enterprise_value"] > 0:
            raise ValueError("Cannot verify a growth path.")
        _, sales, rates = year_one(replace(case, model=trial))
        flows = trial["projected_fcfs"]
        return Point(bp, sales, rates, flows[0], flows[-1], Fraction(str(trial["enterprise_value"])))

    def target(bp):
        return point(bp).sales

    grid = range(-5000, 4001)
    reset = bisect_left(grid, case.inputs["wacc"], key=_input)
    exact, near = {}, {}
    for segment in (grid[:reset], grid[reset:]):
        # Within each segment first-year sales cannot fall as the entered rate rises.
        i = bisect_left(segment, desired, key=target)
        if i < len(segment) and target(segment[i]) == desired:
            j = bisect_right(segment, desired, lo=i, key=target) - 1
            for index in {i, j}:
                p = point(segment[index])
                exact[p.bp] = p
        else:
            for index in (i-1, i):
                if 0 <= index < len(segment):
                    p = point(segment[index])
                    if p.sales >= filed:
                        near[p.bp] = p
    if exact:
        return tuple(exact[k] for k in sorted(exact))
    below = max((p.sales for p in near.values() if p.sales < desired), default=None)
    above = min((p.sales for p in near.values() if p.sales > desired), default=None)
    return tuple(p for p in sorted(near.values(), key=lambda p: p.bp) if p.sales in (below, above))


def target_sales(item, option, raw):
    model = item.operating
    reported = model.earlier_sales + Fraction(item.result.actual)
    if option == OWN:
        if not re.fullmatch(r"[0-9]{1,16}(?:\.[0-9]{1,2})?", raw):
            raise ValueError("Enter remaining sales in full nonnegative USD, with up to two decimals.")
        rest = Fraction(raw)
    elif option == MIX:
        rest = model.target + model.surprise - reported
    elif option == LOCK:
        rest = model.target - model.earlier_sales - Fraction(item.entry.usd)
    else:
        raise ValueError("Select a remaining-sales assumption.")
    if rest < 0:
        raise ValueError("The selected amount leaves negative remaining sales.")
    with localcontext() as ctx:
        ctx.prec = 64
        return _amount(reported), _amount(reported+rest).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)


def render(st, profile, context, key, item, history, token):
    model = item.operating
    if not model or model.next_acceptance or not st.checkbox(OPEN, key=token+"-preview"):
        return
    scope = _scope(token, model.snapshot_sha256, key)
    option = st.radio("Sales still to come", (MIX, LOCK, OWN), key=scope+"-basis")
    raw = ""
    if option == OWN:
        raw = st.text_input("Remaining sales after this quarter in full USD", max_chars=19, key=scope+"-rest").strip()
        if not raw:
            return
    try:
        reported, desired = target_sales(item, option, raw)
        case, _ = verified_dcf(key, history[key], context, st.session_state, profile.revision,
                               saved_through=_utc_timestamp(model.saved))
        saves = [s for s in history[key] if s["snapshot_sha256"] == model.snapshot_sha256]
        if not case or len(saves) != 1:
            raise ValueError("Check the original DCF and its annual filing.")
        points = solve(case, saves[0], desired, reported)
    except (ValueError, TypeError, KeyError, ArithmeticError, AttributeError, RecursionError, IndexError):
        st.caption("Check the original model, a nonnegative remaining amount in full USD and the annual target.")
        return
    st.text(f"{key[0]} · Reported through {item.entry.end} · {_money(reported)}\n"
            f"Remaining {_money(desired-reported)} · Annual sales target {_money(desired)} · "
            f"Change from lock {_money(Fraction(desired)-model.target, True)}", width="stretch")
    if not points:
        st.caption("No supported input on the grid covers sales already reported.")
        return
    exact = points[0].sales == desired
    if not exact:
        st.caption("No exact match on the one-basis-point grid. The nearest feasible sales amounts are shown "
                   "on either side where available.")
    elif len({p.rates for p in points}) > 1:
        st.caption("The same year-one target produces different later cash flows. Check the growth paths before "
                   "choosing an input. Growth normalization changes when the entry reaches WACC.")
    rows = [(f"{p.bp/100:.2f}%", _money(p.sales), _money(p.sales-desired, True),
             " → ".join(view.pct(100*r, signed=False) for r in p.rates), _money(str(p.cash)), _money(p.ev),
             _percent(p.ev/model.enterprise-1)) for p in points]
    fields = ("Growth input", "Year-one sales", "Gap", "Applied growth by year", "Final FCFF", "EV", "EV vs lock")
    st.html(view._wrap(view._table(TITLE, fields, rows)))
    st.caption(f"At-lock model · {case.saved} · FCFF margin {case.inputs['fcf_margin']:.2%} · "
               f"WACC {case.inputs['wacc']:.2%} · Terminal growth {case.inputs['terminal_growth']:.2%}. "
               "Only growth varies from −50% through 40% in 0.01 percentage point steps. Matching runs show their "
               "endpoints on either side of WACC. Annual sales round to cents. This preview saves nothing.")
    from src.holdings_revision_requirements import render as requirements
    requirements(st, case, points, item, desired, _scope(scope, desired))
