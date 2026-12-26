"""Compare the owner's current case inputs without creating or persisting assumptions."""

from src.online_peer_valuation import _positive
from src.online_research_tools import run_online_scenario
from src.online_scenario_ui import _amount, _rate, _table


def _grid(st, pairs, *, title, row_label, row_format, column_format, value):
    """Cross only distinct inputs from complete cases. Mark their original pairings."""
    rows = sorted({x for x, _ in pairs.values()})
    columns = sorted({y for _, y in pairs.values()})
    if len(rows) < 2 or len(columns) < 2:
        return
    cells = []
    for x in rows:
        line = []
        for y in columns:
            names = [name for name, pair in pairs.items() if pair == (x, y)]
            line.append(" · ".join([value(x, y), *names]))
        cells.append((row_format(x), line))
    st.markdown(_table(title, row_label, [column_format(y) for y in columns], cells), unsafe_allow_html=True)
    st.caption("Named cells show your cases. Other cells combine inputs from those cases. "
               "A dash means the result falls outside the model limits.")


def render_earnings_sensitivity(st, pairs):
    def value(eps, multiple):
        amount = eps * multiple
        return f"{amount:,.2f}" if _positive(amount) else "—"

    _grid(st, pairs, title="EPS and P/E sensitivity · USD per assumed share", row_label="EPS (USD)",
          row_format=lambda x: f"{x:g}", column_format=lambda y: f"{y:g}×", value=value)


def _projection_column(result):
    """Follow the model's applied growth rates, including tapering and zero-margin cases."""
    assumptions = result["assumptions"]
    revenue = assumptions["source_revenue"]
    column = []
    for rate, flow in zip(assumptions["growth_path"], result["projected_fcfs"], strict=True):
        revenue *= 1 + rate
        column.append(f"{_amount(revenue)} · {_amount(flow)}")
    column.extend([_amount(sum(result["discounted_fcfs"])), _amount(result["discounted_terminal_value"]),
                   _amount(result["enterprise_value"]),
                   _rate(result["terminal_value_contribution"]) if result["enterprise_value"] > 0 else "—"])
    return column


def render_dcf_sensitivity(st, context, cases):
    """Each case uses the same annual filing, WACC, terminal growth and forecast horizon."""
    first = next(iter(cases.values()))
    currency, inputs = first["currency"], first["assumptions"]
    fixed = {key: inputs[key] for key in ("wacc", "terminal_growth", "forecast_years")}
    pairs = {name: (case["assumptions"]["revenue_growth"], case["assumptions"]["fcf_margin"])
             for name, case in cases.items()}
    calculated = {pairs[name]: case for name, case in cases.items()}

    def value(growth, margin):
        result = calculated.get((growth, margin))
        if result is None:
            result = run_online_scenario(context, dict(fixed, revenue_growth=growth, fcf_margin=margin))
        return _amount(result["enterprise_value"]) if result["status"] == "calculated" else "—"

    _grid(st, pairs, title=f"Enterprise value by growth and FCFF margin · {currency}",
          row_label="Growth input", row_format=_rate, column_format=lambda m: f"{_rate(m)} margin", value=value)
    with st.expander("Compare annual projections"):
        st.caption(f"Starting revenue · {currency} {_amount(inputs['source_revenue'])} for the year ended "
                   f"{inputs['source_period_end']}. Each year shows revenue · FCFF before discounting, "
                   "using the applied annual growth rates above.")
        labels = [f"Year {year + 1}" for year in range(inputs["forecast_years"])]
        labels.extend(["PV of forecast FCFF", "PV of terminal value", "Enterprise value", "Terminal share of EV"])
        columns = [_projection_column(case) for case in cases.values()]
        rows = list(zip(labels, zip(*columns, strict=True), strict=True))
        st.markdown(_table(f"Hypothetical revenue and FCFF · {currency}", "Forecast", cases, rows),
                    unsafe_allow_html=True)
        st.caption("Present value (PV) uses your discount rate. Terminal share is shown only for positive "
                   "enterprise value (EV).")
