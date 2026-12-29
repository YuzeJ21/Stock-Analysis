"""Compare the owner's current case inputs without creating or persisting assumptions."""

from itertools import combinations
from math import fsum, isclose

from src.holdings_implied_sales import growth_solutions
from src.online_peer_valuation import _positive
from src.online_research_tools import _finite, run_online_scenario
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


def _case_effects(first, last, growth_first, margin_first):
    """Average both input orders. The forecast and terminal split is a separate view of the same change."""
    start, end = first["enterprise_value"], last["enterprise_value"]
    total = end - start
    forecast = fsum(last["discounted_fcfs"]) - fsum(first["discounted_fcfs"])
    terminal = last["discounted_terminal_value"] - first["discounted_terminal_value"]
    growth = margin = None
    if all(c["status"] == "calculated" and _finite(c.get("enterprise_value")) for c in (growth_first, margin_first)):
        g, m = growth_first["enterprise_value"], margin_first["enterprise_value"]
        growth = fsum((g, -start, end, -m)) / 2
        margin = fsum((m, -start, end, -g)) / 2
    return growth, margin, forecast, terminal, total


def _explain_cases(st, currency, pairs, calculated):
    def signed(value):
        return ("+" if _finite(value) and value > 0 else "") + _amount(value)

    rows = []
    for left, right in combinations(pairs, 2):
        g1, m1 = pairs[left]
        g2, m2 = pairs[right]
        effects = _case_effects(calculated[g1, m1], calculated[g2, m2], calculated[g2, m1], calculated[g1, m2])
        rows.append((f"{left} → {right}", [signed(value) for value in effects]))
    labels = ["Growth path", "FCFF margin", "PV of forecast FCFF", "PV of terminal value", "Change in EV"]
    st.markdown(_table(f"Why enterprise values differ · {currency}", "Cases", labels, rows), unsafe_allow_html=True)
    st.caption("Read each row as the second case minus the first. Growth and margin explain the change in "
               "enterprise value (EV). Each effect averages changing that input first and last. "
               "The two present value (PV) columns split the same change by when cash flows occur. "
               "Read the pairs separately. Figures round independently. A dash marks an unavailable comparison.")


def margin_change(later, earlier):
    points = 100 * (later - earlier)
    if isclose(later, earlier, rel_tol=1e-12):
        return "0.00 pp"
    return (f"{points:+.3g} pp" if abs(points) < .01 else f"{points:+.2f} pp").replace("-", "−")


def render_reverse_cases(st, cases, target, currency):
    rows = []
    for name, case in cases.items():
        inputs, result = case["assumptions"], case["reverse_dcf"]
        margin = inputs["fcf_margin"]
        required, gap, checked = "Withheld", "—", "—"
        if result["status"] == "calculated":
            required = _rate(result["required_fcff_margin"])
            gap = margin_change(result["required_fcff_margin"], margin)
            checked = _amount(result["checked_enterprise_value"])
        elif result.get("reason") == "required_margin_exceeds_limit":
            required = f"Above {_rate(result['margin_limit'])} limit"
        rows.append((name, [_rate(inputs["revenue_growth"]), _rate(margin), required, gap, checked]))
    labels = ["Growth input", "My FCFF margin", "Required margin", "Required − mine", "Recalculated EV"]
    st.markdown(_table(f"FCFF margins required at {currency} {_amount(target)} enterprise value", "Case",
                       labels, rows), unsafe_allow_html=True)
    st.caption("Each row keeps the case’s applied revenue path, discount rate, terminal growth and horizon. "
               "Only the FCFF margin changes. The last column checks your assumed enterprise value (EV) "
               "by running the model at the required margin. Gaps are in percentage points. "
               "The model cannot establish whether the business can sustain that margin.")


def _growth_inputs(path, inputs):
    def rate(value):
        if value < inputs["wacc"] and _rate(value) == _rate(inputs["wacc"]):
            return f"Just below {_rate(inputs['wacc'])}"
        return _rate(value)

    def display(formatter):
        if path.low == path.high:
            return formatter(path.low)
        return f"{formatter(path.low)} to {formatter(path.high)}"

    return [display(rate), display(lambda g: margin_change(g, inputs["revenue_growth"]))]


def _reverse_sales(st, context, cases, target, currency):
    rows = []
    for name, case in cases.items():
        inputs = case["assumptions"]
        paths = growth_solutions(context, inputs, target)
        label = f"{name} · {_rate(inputs['fcf_margin'])} FCFF margin · {_rate(inputs['revenue_growth'])} growth"
        if not paths:
            reason = "Could not verify" if paths is None else "Outside growth limits"
            if paths == () and inputs["fcf_margin"] <= 0:
                reason = "Positive EV needs a positive margin"
            rows.append((label, [reason, "—", "—", "—", "—", "—"]))
            continue
        for n, path in enumerate(paths, 1):
            growth = " → ".join(map(_rate, path.applied))
            title = f"{label} · Path {n}" if len(paths) > 1 else label
            rows.append((title, [*_growth_inputs(path, inputs), growth, _amount(path.first_sales),
                                 _amount(path.exit_sales), _amount(path.checked_ev)]))
    labels = ["Growth input", "Input − mine", "Applied annual growth", "Year 1 sales", "Exit sales", "Checked EV"]
    st.markdown(_table(f"Sales paths to {currency} {_amount(target)} enterprise value", "My case", labels, rows),
                unsafe_allow_html=True)
    st.caption("Each case keeps your FCFF margin, discount rate, terminal growth and horizon. The model tests "
               "growth inputs from −50% to 40%. Final forecast growth has a −10% floor and resets when the "
               "input reaches the discount rate. Different inputs can produce the same enterprise value. "
               "A range means every input in it produces the same one-year path. Gaps are in percentage points. "
               "Sales and EV use the annual filing currency. These paths are hypothetical.")


def render_dcf_sensitivity(st, context, cases, *, key):
    """Each case uses the same annual filing, WACC, terminal growth and forecast horizon."""
    first = next(iter(cases.values()))
    currency, inputs = first["currency"], first["assumptions"]
    if (target := inputs.get("assumed_enterprise_value")) is not None:
        render_reverse_cases(st, cases, target, currency)
        if st.checkbox("What sales growth would support this EV at my margins?", key=key + ":sales"):
            _reverse_sales(st, context, cases, target, currency)
    fixed = {key: inputs[key] for key in ("wacc", "terminal_growth", "forecast_years")}
    pairs = {name: (case["assumptions"]["revenue_growth"], case["assumptions"]["fcf_margin"])
             for name, case in cases.items()}
    calculated = {pairs[name]: case for name, case in cases.items()}

    def value(growth, margin):
        result = calculated.get((growth, margin))
        if result is None:
            result = run_online_scenario(context, dict(fixed, revenue_growth=growth, fcf_margin=margin))
            calculated[growth, margin] = result
        return _amount(result["enterprise_value"]) if result["status"] == "calculated" else "—"

    _grid(st, pairs, title=f"Enterprise value by growth and FCFF margin · {currency}",
          row_label="Growth input", row_format=_rate, column_format=lambda m: f"{_rate(m)} margin", value=value)
    if len(pairs) > 1 and st.checkbox("Explain what separates my DCF cases", key=key + ":effects"):
        _explain_cases(st, currency, pairs, calculated)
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
