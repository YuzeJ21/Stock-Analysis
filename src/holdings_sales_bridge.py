"""Separate the reported sales base and owner inputs at one hypothetical enterprise value."""
from dataclasses import dataclass
from math import expm1, fsum, log1p

from src.holdings_implied_sales import SalesPath, growth_solutions
from src.holdings_sensitivity import margin_change
from src.online_scenario_ui import _amount, _rate, _table


def _annualized(path):
    return expm1(fsum(log1p(growth) for growth in path) / len(path))


@dataclass(frozen=True)
class Step:
    label: str
    change: str
    sales: float
    paths: tuple[SalesPath, ...] | None


def sales_steps(before, after, first, last, target):
    """Only growth is free. Keep WACC and terminal growth together to avoid crossing the model boundary."""
    def stage(label, change, context, inputs):
        paths = growth_solutions(context, inputs, target)
        if paths:
            # Different one-year inputs can produce exactly the same growth path.
            paths = tuple({path.applied: path for path in paths}.values())
        return Step(label, change, context["scenario_base"]["revenue"], paths)

    base = before["scenario_base"]["revenue"]
    updated = after["scenario_base"]["revenue"]
    stages = [stage("Earlier save", before["scenario_base"]["period_end"], before, first)]
    if updated != base:
        stages.append(stage("Reported sales", after["scenario_base"]["period_end"], after, first))
    inputs = first.copy()
    for label, fields, formatter in (
        ("FCFF margin", ("fcf_margin",), _rate),
        ("WACC / terminal growth", ("wacc", "terminal_growth"), _rate),
        ("Forecast years", ("forecast_years",), str),
    ):
        if all(inputs[f] == last[f] for f in fields):
            continue
        change = " / ".join(formatter(inputs[f]) for f in fields)
        change += " → " + " / ".join(formatter(last[f]) for f in fields)
        inputs.update({f: last[f] for f in fields})
        stages.append(stage(label, change, after, inputs))
    return tuple(stages)


def _path_name(path):
    return " → ".join(map(_rate, path.applied))


def render_sales_bridge(st, before, after, cases, target, currency, key):
    if not st.checkbox("Explain changes in required sales growth", key=key+"-explain"):
        return
    earlier, later = (case["assumptions"] for case in cases.values())
    stages = sales_steps(before, after, earlier, later, target)
    rows, chosen = [], []
    for index, step in enumerate(stages):
        prefix = [step.change, _amount(step.sales)]
        if not step.paths:
            reason = "Could not verify" if step.paths is None else "No path in model limits"
            rows.append((step.label, [*prefix, reason, "—", "—", "—"]))
            chosen.append(None)
            continue
        for number, path in enumerate(step.paths, 1):
            title = step.label if len(step.paths) == 1 else f"{step.label} · Path {number}"
            rows.append((title, [*prefix, _path_name(path), _rate(_annualized(path.applied)),
                                 _amount(path.exit_sales), _amount(path.checked_ev)]))
        if len(step.paths) == 1:
            chosen.append(step.paths[0])
        else:
            choice = st.selectbox(f"Which path for {step.label.lower()}?", range(1, len(step.paths)+1), index=None,
                                  format_func=lambda n, paths=step.paths: f"Path {n} · {_path_name(paths[n-1])}",
                                  key=f"{key}-{target}-{index}")
            chosen.append(step.paths[choice-1] if choice is not None else None)
    fields = ["Period end or change", "Sales base", "Annual rates applied", "Sales CAGR", "Exit sales", "Checked EV"]
    st.markdown(_table(f"Sales required at {currency} {_amount(target)} EV", "Change in order", fields, rows),
                unsafe_allow_html=True)
    st.caption("Each step changes only the named inputs. The final step uses the later save. Growth is solved anew "
               "at each step, so changing your growth input alone only changes the gap to your forecast. "
               "CAGR is compound annual growth using the applied rates. Exit years can differ.")
    if not all(chosen):
        if any(not step.paths for step in stages):
            st.caption("A step has no verified path at this value. No growth change is attributed.")
        else:
            st.caption("Several sales paths work at this value. Choose one for each open step to compare them.")
        return
    required = [_annualized(path.applied) for path in chosen]
    forecast = [_annualized(case["growth_path"]) for case in (earlier, later)]
    rows = [(label, [_rate(mine), _rate(needed), margin_change(needed, mine)])
            for label, mine, needed in zip(("Earlier", "Later"), forecast, (required[0], required[-1]), strict=True)]
    st.markdown(_table("How far is my sales forecast from the required path?", "Save",
                       ["My applied CAGR", "Required CAGR", "Required − mine"], rows), unsafe_allow_html=True)
    effects = [f"{s.label} · {margin_change(required[i], required[i-1])}" for i, s in enumerate(stages) if i]
    st.text("Required sales CAGR change · " + margin_change(required[-1], required[0])
            + ("\n" + " · ".join(effects) if effects else ""), width="stretch")
    st.caption("Percentage point effects depend on the order shown and the paths chosen. A change of path can shift "
               "the result independently of the changed input. Your saved cases stay unchanged.")
