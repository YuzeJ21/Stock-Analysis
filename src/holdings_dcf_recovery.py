"""Time needed to offset simultaneous sales and financing pressure on an existing DCF."""
from dataclasses import dataclass
from decimal import Decimal
from math import fsum, isclose, isfinite

from src import holdings_review as view
from src.holdings_concentration import stock_exposure, stock_values
from src.holdings_scenarios import scenario_weight
from src.valuation import discount_projected_fcfs


@dataclass(frozen=True)
class Recovery:
    start: int
    required: float
    cap: float
    cap_ev: float
    max_sales_drop: float | None
    can_restore: bool


def _same(a, b):
    return isclose(a, b, rel_tol=1e-12)


def recovery(case, shock, sales_loss_pct, lift_pp, *, target_ev=None):
    """Solve for one sustained FCFF margin starting in each possible projection year.

    At the new discount rates, split PV into cash flows before the change and all
    subsequent flows including the terminal amount. Only the latter scale with
    the new margin. The common sales reduction scales both parts exactly once.
    """
    if (any(type(x) not in (int, float) or not isfinite(x) for x in (sales_loss_pct, lift_pp))
            or not 0 <= sales_loss_pct < 100 or not 0 <= lift_pp <= 45):
        raise ValueError("Check the sales reduction and margin improvement.")
    target = shock.original if target_ev is None else target_ev
    if type(target) not in (int, float) or not isfinite(target) or target <= 0:
        raise ValueError("Check the required operating value.")
    flows = case.model["projected_fcfs"]
    margin = case.inputs["fcf_margin"]
    if (not 0 < margin <= .45 or not all(isfinite(f) and f > 0 for f in flows)
            or shock.original != case.model["enterprise_value"]):
        raise ValueError("A verified positive-margin model is needed.")
    discounted, _, terminal = discount_projected_fcfs(flows, wacc=shock.wacc, terminal_growth=shock.growth)
    if not _same(fsum(discounted) + terminal, shock.ending):
        raise ValueError("The discounted cash flows no longer match this stress.")
    scale = 1 - sales_loss_pct / 100
    cap = min(.45, float(Decimal(str(margin)) + Decimal(str(lift_pp)) / 100))
    steps = []
    for i in range(len(flows)):
        before = fsum(discounted[:i])
        adjustable = fsum(discounted[i:]) + terminal
        needed = max(0., margin * ((target / scale - before) / adjustable))
        if _same(needed, margin):
            needed = margin
        capacity = before + adjustable * (cap / margin)
        max_drop = 0. if _same(capacity, target) else (
            1 - target / capacity if capacity > target else None)
        # Reprice the capped path directly. Never run a model above the supported margin.
        capped_flows = [f * scale * (cap / margin if j >= i else 1) for j, f in enumerate(flows)]
        actual, _, end = discount_projected_fcfs(capped_flows, wacc=shock.wacc, terminal_growth=shock.growth)
        ev = fsum(actual) + end
        if (not isfinite(needed) or not all(isfinite(x) and x > 0 for x in (capacity, ev))
                or not _same(ev, capacity * scale)):
            raise ValueError("Could not reproduce the cash margin calculation.")
        possible = ev > target or _same(ev, target)
        steps.append(Recovery(i+1, needed, cap, ev, max_drop, possible))
    return tuple(steps)


def _rate(x):
    return view.pct(x * 100, signed=False)


def _weights(st, basket, latest):
    values = stock_values(basket["positions"])
    rows = []
    for label, names in (("Must start in year 1", {k for k, year in latest.items() if year == 1}),
                         ("Can start later", {k for k, year in latest.items() if year > 1}),
                         ("Cannot offset within cap", {k for k, year in latest.items() if year == 0}),
                         ("Unmeasured", values.keys() - latest.keys())):
        rows.append((label, ", ".join(sorted(names)) or "None", scenario_weight(stock_exposure(values, names)[1])))
    st.html(view._wrap(view._table("Stock weights by recovery timing", ("At the margin cap", "Holdings", "Weight"), rows)))
    st.caption(f"All confirmed stocks at the {basket['as_of']} close. Timing refers to each saved model’s "
               "projection years. Stock weights measure exposure to the assumptions, without forecasting a return.")


def render_recovery(st, cases, results, basket, name, token, loss):
    st.caption("Start from the financing changes above. Apply a one-time percentage cut to the level of sales "
               "in every forecast year. Keep each model’s original sales growth path. Choose a ceiling on "
               "the sustained improvement in free cash flow to the firm (FCFF) as a share of sales.")
    lift = st.number_input("Maximum FCFF margin improvement (pp)", 0., 45., value=None, key=token+"-lift")
    if loss is None or lift is None:
        return
    rows, latest, schedules = [], {}, {}
    for ticker, shock in results.items():
        case = cases[ticker]
        try:
            series = recovery(case, shock, loss, lift)
        except (ArithmeticError, ValueError) as exc:
            st.caption(f"{ticker} · {exc}")
            continue
        schedules[ticker] = series
        year = max((s.start for s in series if s.can_restore), default=0)
        latest[ticker] = year
        rows.append((ticker, view.money(shock.original), view.money(shock.ending * (1 - loss / 100)),
                     _rate(case.inputs["fcf_margin"]), _rate(series[0].required), _rate(series[0].cap),
                     f"Year {year}" if year else "No year"))
    if not rows:
        return
    fields = ("Holding", "Saved EV", "Before recovery", "Saved margin", "Required from year 1", "Cap", "Latest start")
    st.html(view._wrap(view._table("Restoring saved enterprise value", fields, rows)))
    st.caption("Before recovery includes both shocks. The margin cap is the lower of your limit above the saved "
               "margin and 45%. A required margin above 45% is algebraic only. No year means even an immediate "
               "improvement to the cap falls short. Amounts are modeled USD enterprise values.")
    if basket:
        _weights(st, basket, latest)
    if name not in schedules:
        return
    original = results[name].original
    rows = [(f"Year {s.start}", _rate(s.required), view.money(s.cap_ev),
             view.money(0 if _same(s.cap_ev, original) else s.cap_ev - original, signed=True),
             _rate(s.max_sales_drop) if s.max_sales_drop is not None else "Rates alone exceed cap",
             "Yes" if s.can_restore else "No") for s in schedules[name]]
    fields = ("Start", "Required margin", "EV at cap", "vs saved", "Max sales cut at cap", "Restores EV")
    st.html(view._wrap(view._table(f"Margin timing for {name}", fields, rows)))
    st.caption("Each row delays the change until that year, then keeps the higher margin through terminal value. "
               "Max sales cut is the largest sustained reduction that still preserves saved EV at that start. "
               "The calculation uses unrounded amounts and leaves the saved model unchanged.")
    return schedules[name], loss
