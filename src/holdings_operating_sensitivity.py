"""Session-only comparisons of operating changes against two fixed exit EPS targets."""
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, localcontext
from hashlib import sha256

from src import holdings_review as view
from src.holdings_concentration import stock_exposure
from src.holdings_earnings_hurdle import _sales_and_margin_targets, _share_limit, eps_gap_display
from src.holdings_portfolio_valuation import _multiple, _numbers
from src.holdings_scenarios import scenario_dollars, scenario_rate, scenario_weight


def operating_cases(inputs, shifts):
    """Adjusted inputs plus EPS for the saved plan, each individual change and all changes together."""
    sales, margin, shares = _numbers(*inputs)
    growth, points, dilution = _numbers(*shifts)
    if sales <= 0 or shares <= 0 or growth < -100 or dilution <= -100:
        raise ValueError("Exit sales cannot be negative and diluted shares must stay positive.")
    with localcontext() as ctx:
        ctx.prec = 60
        changed = sales * (100 + growth) / 100, margin + points, shares * (100 + dilution) / 100
        if any(abs(v) > Decimal("1e20") for v in changed):
            raise ValueError("Changed assumptions exceed the supported range.")
        new_sales, new_margin, new_shares = changed
        earnings = sales * margin / 100
        cases = (earnings / shares, new_sales * margin / 100 / shares,
                 sales * new_margin / 100 / shares, earnings / new_shares,
                 new_sales * new_margin / 100 / new_shares)
        if any(abs(v) > Decimal("1e20") for v in cases):
            raise ValueError("EPS exceeds the supported range.")
    return changed, tuple(v or Decimal(0) for v in cases)


def _sensitivity_row(change, case, amounts):
    multiple, required, _ = case
    with localcontext() as ctx:
        ctx.prec = 60
        levels, gaps = zip(*(eps_gap_display(eps - required, path=False) for eps in amounts), strict=True)
    origin = levels[0] if levels[-1] == "Below" and levels[0] != "Below" else None
    drivers = "—"
    if origin == "Above":
        alone = [name for name, level in zip(("Sales", "Margin", "Shares"), levels[1:4], strict=True)
                 if level == "Below"]
        drivers = ", ".join(alone) or ("Near alone" if "Near" in levels[1:4] else "Only together")
    return (change.plan.ticker, _multiple(multiple), scenario_dollars(required), *gaps,
            f"{levels[0]} → {levels[-1]}", drivers), origin, levels[-1] == "Below"


def operating_bound(value, prefix="", suffix="", rounding=ROUND_CEILING):
    """Show a minimum (or maximum) operating input without rounding past the requirement."""
    with localcontext() as ctx:
        ctx.prec = 60
        if value is None:
            return "—"
        if value > Decimal("1e20"):
            return "Outside range"
        step = Decimal(1).scaleb(min(-3, value.adjusted() - 2))
        shown = value.quantize(step, rounding=rounding)
        return f"{prefix}{shown:,f}{suffix}" if step >= Decimal("1e-9") else f"{prefix}{shown:E}{suffix}"


def _recovery_cells(sales, margin, shares, required):
    """Each column solves for the full EPS target from the combined hypothetical inputs."""
    with localcontext() as ctx:
        ctx.prec = 60
        revenue, rate = _sales_and_margin_targets(required * shares, sales, margin)
        earnings = sales * margin / 100
        terms = _share_limit(earnings, required, shares)
        limit = operating_bound(terms[0], rounding=ROUND_FLOOR) if terms else ("Outside range" if earnings > 0 else "—")
        return (operating_bound(revenue, "$"), operating_bound(rate, suffix="%"),
                operating_bound(rate - margin if rate is not None else None, "+", " pp"), limit)


def render_operating_sensitivity(st, changes, values, widget_key):
    scope = [(key, c.plan, c.end, c.updated, c.current["filing_ref"], c.current["price_date"])
             for key, c in changes.items()]
    prefix = widget_key + "-stress-" + sha256(repr(scope).encode()).hexdigest()[:24]
    if not st.checkbox("Test the same operating changes across holdings", key=prefix):
        return
    names = [k[0] for k in changes]
    chosen = st.multiselect("Operating plans to test", names, default=names, key=prefix + "-selection")
    if not chosen:
        return
    selected = [key for key in changes if key[0] in chosen]
    prefix += "-" + sha256(repr(selected).encode()).hexdigest()[:16]
    st.caption("Apply each change once to the saved exit assumptions. Sales and share changes are relative. "
               "A margin change of −1 pp takes 20% to 19%. Each company keeps its exit date and EPS targets. "
               "Changes stay in this view and leave saved plans alone.")
    labels = ("Exit sales change (%)", "Earnings margin change (pp)", "Diluted shares change (%)")
    shifts = tuple(col.number_input(label, value=0., step=0.5, key=f"{prefix}-{i}")
                   for i, (col, label) in enumerate(zip(st.columns(3), labels, strict=True)))
    if not any(shifts):
        return
    rows, inputs, crossed, recoveries = [], [], {}, []
    for key in selected:
        change = changes[key]
        try:
            (sales, margin, shares), cases = operating_cases(change.plan.operating, shifts)
        except ValueError as exc:
            st.caption(f"{key[0]} · {exc}")
            continue
        inputs.append((key[0], change.end, scenario_dollars(sales), scenario_rate(margin),
                       f"{shares:,f}", scenario_dollars(cases[0]), scenario_dollars(cases[-1])))
        for case in change.updated:
            row, origin, below = _sensitivity_row(change, case, cases)
            rows.append(row)
            if below:
                recoveries.append((*row[:3], *_recovery_cells(sales, margin, shares, case[1])))
            if origin == "Above" or (origin and key not in crossed):
                crossed[key] = origin
    if not rows:
        return
    for level, label in (("Above", "New EPS shortfall from above target"), ("Near", "Near to below target only")):
        keys = [k for k, origin in crossed.items() if origin == level]
        if keys:
            weight = f" · {scenario_weight(stock_exposure(values, keys)[1])} of all stock value" if values else ""
            st.caption(f"{label} · {', '.join(k[0] for k in keys)}{weight}")
    columns = ("Holding", "Exit P/E", "Required EPS", "Plan gap", "Sales only", "Margin only", "Shares only",
               "Combined gap", "Plan → combined", "What crossed below?")
    st.html(view._wrap(view._table("Operating changes against current EPS targets", columns, rows)))
    st.caption("Each gap is EPS minus the current target. Only together means each change alone left EPS above "
               "target. Near alone means at least one isolated gap was under half a cent and none fell below. "
               "Each holding counts once, with above-to-below taking priority. These tests do not estimate "
               "portfolio losses.")
    if recoveries:
        with st.expander("What would close the EPS gap?"):
            fields = ("Holding", "Exit P/E", "Required EPS", "Sales needed ($M)", "Margin needed",
                      "Margin increase", "Maximum diluted shares (M)")
            st.html(view._wrap(view._table("One change to reach each missed EPS target", fields, recoveries)))
            st.caption("Where combined EPS falls short, read sales, margin and shares "
                       "as separate alternatives. The other two inputs stay at their changed values. "
                       "Sales and margin round up, share limits round down. A dash means that change alone "
                       "cannot produce positive EPS. These thresholds do not establish feasibility.")
    with st.expander("Check the changed exit assumptions"):
        fields = ("Holding", "Exit", "Sales ($M)", "Margin", "Diluted shares (M)", "Plan EPS", "Combined EPS")
        st.html(view._wrap(view._table("Hypothetical exit assumptions", fields, inputs)))
