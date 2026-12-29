"""Solve for operating performance preserving a modeled residual per common share."""
from dataclasses import dataclass, replace
from decimal import Decimal, localcontext

from src import holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure, stock_values
from src.holdings_dcf_recovery import recovery
from src.holdings_equity_stress import Capital, bridge
from src.holdings_scenarios import scenario_weight


@dataclass(frozen=True)
class Requirement:
    base: Decimal
    per_share: Decimal
    count_effect: Decimal
    claims_effect: Decimal
    target: Decimal
    revised: Capital
    steps: tuple

    @property
    def latest(self):
        return max((x.start for x in self.steps if x.can_restore), default=0)

    @property
    def timing(self):
        if not self.steps:
            return "Extra assets suffice"
        return f"Year {self.latest}" if self.latest else "No year"

    def at_cap(self, step):
        return (Decimal(str(step.cap_ev))-self.revised.net) / Decimal(self.revised.shares)


def solve(case, shock, original, revised, loss, lift):
    b = bridge(shock, original)
    if b.original <= 0:
        raise ValueError("No positive starting residual to preserve.")
    with localcontext() as ctx:
        ctx.prec = 64
        per_share = b.per_share(b.original)
        old, new = Decimal(original.shares), Decimal(revised.shares)
        count = b.original * (new-old) / old
        claims = revised.net-original.net
        base = Decimal(str(shock.original))
        target = (b.original*new + revised.net*old) / old
        steps = []
        if target > 0:
            schedule = recovery(case, shock, loss, lift, target_ev=float(target))
            # A tiny residual cannot inherit a tolerance based on the entire enterprise.
            required = b.original * new / old
            tolerance = required * Decimal("1e-12")
            scale = 1 - Decimal(str(loss))/100
            for step in schedule:
                cap_ev = shock.ending if loss == 0 and lift == 0 else step.cap_ev
                actual = Decimal(str(cap_ev))
                capacity = actual / scale
                preserves = actual - revised.net >= required - tolerance
                drop = None if capacity - revised.net < required - tolerance else max(0., float(1-target/capacity))
                steps.append(replace(step, cap_ev=cap_ev, can_restore=preserves, max_sales_drop=drop))
    return Requirement(base, per_share, count, claims, target, revised, tuple(steps))


def _revised(st, name, original, token):
    with st.expander(f"{name} · After the financing change"):
        st.text(f"Initial assumptions · {original.shares} common shares · Net claims {view.money(original.net)}\n"
                f"{original.basis}", width="stretch")
        a, b = st.columns(2)
        fields = (a.text_input(f"{name} · Revised extra assets (USD)", max_chars=19, key=token+"-assets"),
                  b.text_input(f"{name} · Revised claims (USD)", max_chars=19, key=token+"-claims"),
                  st.text_input(f"{name} · Revised common shares", max_chars=16, key=token+"-shares"),
                  st.text_input(f"{name} · What changed and how was it funded?", max_chars=240, key=token+"-basis"))
        if not all(x.strip() for x in fields):
            return
        try:
            return Capital(*(x.strip() for x in fields))
        except ValueError as exc:
            st.warning(str(exc))


def _schedule(st, item):
    st.text(f"Original EV {view.money(item.base)}\n"
            f"Change from shares at original per-share value · {view.money(item.count_effect, signed=True)}\n"
            f"Change from net claims · {view.money(item.claims_effect, signed=True)}\n"
            f"Required EV · {view.money(item.target)}", width="stretch")
    if not item.steps:
        st.caption("Revised extra assets net of claims already cover the original per-share amount at zero EV.")
        return
    rows = []
    for step in item.steps:
        amount = item.at_cap(step)
        margin = view.pct(100*step.required, signed=False)
        if step.required > .45:
            margin += " · Beyond model"
        rows.append((f"Year {step.start}", margin, view.pct(100*step.cap, signed=False),
                     view.money(amount) if amount > 0 else "No positive residual",
                     "Yes" if step.can_restore else "No",
                     view.pct(100*step.max_sales_drop, signed=False) if step.max_sales_drop is not None else "None"))
    cols = ("Start", "Minimum FCFF margin", "Margin cap", "Per share at cap", "Preserved", "Max sales cut at cap")
    st.html(view._wrap(view._table("When would the margin need to change?", cols, rows)))
    st.caption("The cap is the original margin plus your limit, up to 45%. The minimum is floored at zero. "
               "A requirement above 45% is algebraic only. Max sales cut is measured from the original sales path "
               "at the stressed rates. None means even unchanged sales fall short.")


def render_recovery(st, cases, results, measured, basket, token):
    st.caption("Preserve the original modeled common value per assumed share. Enter revised totals at the same "
               "valuation date and on the same split basis. Include retained issue proceeds or buyback spending "
               "in extra assets only when outside operating cash flows. No issuance proceeds are inferred. The "
               "rate shock stays fixed. Sales fall uniformly and any new FCFF margin lasts through terminal value.")
    a, b = st.columns(2)
    loss = a.number_input("Reduction from projected sales (%)", 0., 99.99, value=None, key=token+"-cut-sales")
    lift = b.number_input("Maximum sustained margin gain (pp)", 0., 45., value=None, key=token+"-gain")
    selected = {}
    for name, item in measured.items():
        if item.original <= 0:
            st.caption(f"{name} · Need a positive starting residual.")
            continue
        revision = _revised(st, name, item.capital, _scope(token, name, item.capital, "revised"))
        if not revision or loss is None or lift is None:
            continue
        try:
            selected[name] = solve(cases[name], results[name], item.capital, revision, loss, lift)
        except (ValueError, ArithmeticError) as exc:
            st.caption(f"{name} · {exc}")
    if not selected:
        return
    fields = ("Company", "Initial per share", "Share count effect", "Net claims effect", "Required EV", "Latest start")
    rows = [(n, view.money(i.per_share), view.money(i.count_effect, signed=True), view.money(i.claims_effect, signed=True),
             view.money(i.target), i.timing) for n, i in selected.items()]
    st.html(view._wrap(view._table("Preserving value per assumed common share", fields, rows)))
    if basket:
        values = stock_values(basket["positions"])
        failing = {n for n, item in selected.items() if item.steps and not item.latest}
        missing = values.keys()-selected.keys()
        st.text(f"No start year works · {scenario_weight(stock_exposure(values, failing)[1])} of stocks\n"
                f"Unmeasured · {scenario_weight(stock_exposure(values, missing)[1])} of stocks · "
                f"{', '.join(sorted(missing)) or 'None'}", width="stretch")
    name = st.selectbox("Trace the per-share requirement", list(selected), key=_scope(token, tuple(selected), "case"))
    _schedule(st, selected[name])
