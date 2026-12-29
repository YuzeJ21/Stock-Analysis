"""Explain saved enterprise values with an explicit, reproducible order of changes."""
from dataclasses import fields
from datetime import datetime, time, timezone
from decimal import Decimal
from math import isfinite

from src.holdings_fundamentals import conflicting_facts
from src.holdings_sensitivity import margin_change, render_reverse_cases
from src.holdings_valuation import EPS_CONFLICT, REVENUE_CONFLICT, valuation_row
from src.holdings_valuation_bridge import (
    annual_pair_conflict, compare_saved_annual_pe, monitor_closes, monitor_price_conflict, monitor_split_conflict,
    same_eps_split_history,
)
from src.holdings_valuation_monitor import _point
from src.monitor_brief import _MODEL_FIELDS, assumption_changes
from src.online_peer_valuation import _positive
from src.online_research_tools import _finite, run_online_scenario
from src.online_scenario_ui import _amount, _rate, _table
from src.personal_research_list import _workbench_query
from src.scenario_lab import ScenarioParameters
from src.valuation import discount_projected_fcfs


def _replay(snapshot, row):
    if not row["inputs"]:
        return None
    context = snapshot["context"]
    params = {field.name: row["inputs"][field.name] for field in fields(ScenarioParameters)}
    stored = context["scenario"].get("enterprise_value")
    if type(stored) not in (float, int) or not isfinite(stored):
        return None
    replay = run_online_scenario(context, params)
    if replay["status"] == "calculated" and replay["enterprise_value"] == stored:
        return params, replay


def valuation_comparison(issuer, before, after, *, today, inventory=None, saves=(), check=None):
    """A later save can contain older evidence. Present the observation dates explicitly."""
    history = (before, after, *saves)
    earlier = valuation_row(issuer, before, profile_key="local", today=today, history=history)
    latest = valuation_row(issuer, after, profile_key="local", today=today, inventory=inventory, history=history)
    reason = EPS_CONFLICT if any(r["peer_reason"] == EPS_CONFLICT for r in (earlier, latest)) else ""
    report = dict(earlier=earlier, latest=latest, enterprise_change=None, pe_change=None, pe_reason=reason, annual_change=None)
    if not earlier["observed"] or not latest["observed"]:
        return report
    if earlier["peer"] and latest["peer"]:
        left, right = (r["peer"]["subject"] for r in (earlier, latest))
        prices = monitor_closes(issuer, check, today)
        others = ((point[1], point[2], save["context"]) for save in saves[:10]
                  if save is not before and save is not after and (point := _point(issuer, save, today)))
        if conflict := (annual_pair_conflict(before["context"], after["context"], others)
                        or monitor_split_conflict(left, right, check)
                        or monitor_price_conflict(left, prices) or monitor_price_conflict(right, prices)):
            report["pe_reason"] = conflict
        elif (
            left["price_date"] < right["price_date"]
            and all(left[k] == right[k] for k in ("accession", "filing_ref", "filed", "form",
                                                 "period_start", "period_end", "eps"))
        ):
            if same_eps_split_history(left, right):
                report["pe_change"] = right["multiple"] - left["multiple"]
            else:
                report["pe_reason"] = "Check split history back to the annual period end before comparing P/E."
        elif left["accession"] == right["accession"] and any(
                left[k] != right[k] for k in ("period_start", "period_end", "eps")):
            report["pe_reason"] = "The same filing has conflicting annual periods or diluted EPS. Check both saves."
        elif left["period_end"] != right["period_end"]:
            report["annual_change"] = compare_saved_annual_pe(before, after, inventory)
    old, new = earlier["annual"], latest["annual"]
    # Both selected versions can independently validate while naming different documents
    # for the same accession. A mismatch is not an economic change in the sales base.
    if REVENUE_CONFLICT in (earlier["annual_reason"], latest["annual_reason"]) or (
        old and new and (old.accession == new.accession or old.end == new.end)
        and (old.start, old.end, old.currency, old.facts["revenue"]) !=
            (new.start, new.end, new.currency, new.facts["revenue"])
    ):
        report["enterprise_reason"] = REVENUE_CONFLICT
        return report
    first, last = _replay(before, earlier), _replay(after, latest)
    if not first or not last or earlier["annual"].currency != latest["annual"].currency:
        return report
    if old.end != new.end:
        # Save order can differ from fiscal order. A later comparative can challenge an
        # earlier original without invalidating either standalone annual calculation.
        newer = after if new.end > old.end else before
        cutoff = min(datetime.combine(today, time.max, tzinfo=timezone.utc), datetime.now(timezone.utc))
        retained = {id(s): s for s in history}
        disputed = conflicting_facts(retained.values(), newer["context"]["filing_inventory"],
                                     (old, new), cutoff, annual_comparatives=True)
        if years := sorted(end for end, field in disputed if field == "revenue"):
            report["enterprise_reason"] = (
                f"Annual revenue for {', '.join(years)} differs across filings. "
                "Check the original and comparative amounts before attributing the DCF change.")
            return report
    # Hold assumptions constant on the new annual revenue before varying the owner's inputs.
    bridge = run_online_scenario(after["context"], first[0])
    if bridge["status"] == "calculated":
        start, end = first[1]["enterprise_value"], last[1]["enterprise_value"]
        report.update(enterprise_change=end - start, before_ev=start, after_ev=end,
                      revenue_effect=bridge["enterprise_value"] - start,
                      input_effect=end - bridge["enterprise_value"],
                      assumption_replay=(first[0], last[0], bridge, last[1]),
                      inputs=assumption_changes(before["context"], after["context"]))
    return report


def _assumption_steps(context, first, last, opening, ending):
    """Replay changed inputs in two orders on the later revenue. Reuse verified endpoints."""
    changed = [name for name, _ in _MODEL_FIELDS if first[name] != last[name]]
    orders = []
    for order in (changed[:], changed[::-1]):
        if "wacc" in order and "terminal_growth" in order:
            w, t = order.index("wacc"), order.index("terminal_growth")
            if (w < t and last["wacc"] <= first["terminal_growth"]
                    or t < w and last["terminal_growth"] >= first["wacc"]):
                order[w], order[t] = order[t], order[w]
        if order and order not in orders:
            orders.append(order)

    paths = []
    cache = {frozenset(changed): ending}
    for order in orders:
        steps, updated, value = [], first.copy(), opening
        for index, name in enumerate(order, 1):
            updated[name] = last[name]
            applied = frozenset(order[:index])
            if applied not in cache:
                trial = run_online_scenario(context, updated)
                if trial["status"] != "calculated" or not _finite(trial.get("enterprise_value")):
                    return ()
                cache[applied] = trial
            after = cache[applied]
            if not _finite(after["enterprise_value"] - value["enterprise_value"]):
                return ()
            steps.append((name, value, after))
            value = after
        paths.append(steps)
    return paths


def _rate_parts(before, after):
    """For a single rate step, change the rate first and then allow the model to adjust growth."""
    inputs = after["assumptions"]
    if before["assumptions"]["growth_path"] == inputs["growth_path"]:
        return None
    payments, _, terminal = discount_projected_fcfs(
        before["projected_fcfs"], wacc=inputs["wacc"], terminal_growth=inputs["terminal_growth"])
    fixed = sum(payments) + terminal
    if _finite(fixed):
        return fixed - before["enterprise_value"], after["enterprise_value"] - fixed


def _final_growth_change(before, after):
    return " → ".join(_rate(case["assumptions"]["growth_path"][-1]) for case in (before, after))


def _show_assumptions(st, context, replay, key):
    first, last, opening, _ = replay
    if first == last or not st.checkbox("Explain the saved assumption change", key=key):
        return
    paths = _assumption_steps(context, *replay)
    if not paths:
        st.caption("An intermediate case could not be verified. Only the combined change is available.")
        return
    labels = dict(_MODEL_FIELDS)
    columns = ["Saved values", "Change in EV", "EV after step"]
    other = {}
    if len(paths) == 2:
        columns += ["Other order · step", "Other order · change"]
        other = {name: (i, b["enterprise_value"] - a["enterprise_value"])
                 for i, (name, a, b) in enumerate(paths[1], 1)}

    def display(name, value):
        return str(value) if name == "forecast_years" else f"{(Decimal(str(value)) * 100).normalize():f}%"

    def signed(value):
        return ("+" if value > 0 else "") + _amount(value)

    rows, reversals = [], []
    for i, (name, before, after) in enumerate(paths[0], 1):
        value = after["enterprise_value"]
        effect = value - before["enterprise_value"]
        pair = f"{display(name, first[name])} → {display(name, last[name])}"
        cells = [pair, signed(effect), _amount(value)]
        if other:
            step, alternative = other[name]
            cells.extend([str(step), signed(alternative)])
            if effect * alternative < 0:
                reversals.append(labels[name])
        rows.append((f"{i} · {labels[name]}", cells))
    currency = context["scenario_base"]["currency"]
    st.markdown(_table(f"Saved DCF changes by assumption · {currency}", "Step", columns, rows),
                unsafe_allow_html=True)
    st.caption(f"Start at {currency} {_amount(opening['enterprise_value'])} using the later revenue and the earlier assumptions. "
               "Change one input at a time. Each step reruns the applied growth path. "
               "Terminal growth must stay below WACC, which can constrain the order.")
    if other:
        st.caption("The other order starts from the same value and reverses the steps where valid. "
                   "Each change column explains the same total. Compare them separately before rounding.")
    if reversals:
        st.caption(f"The direction of the effect reverses with the order for {', '.join(reversals)}. "
                   "Check how these assumptions interact before attributing the change to one input.")
    rates, offsets = [], []
    for order, steps in zip(("First", "Other"), paths):
        for i, (name, before, after) in enumerate(steps, 1):
            if name not in ("wacc", "terminal_growth") or not (parts := _rate_parts(before, after)):
                continue
            label = f"{order} order · {i}. {labels[name]}" if other else f"{i}. {labels[name]}"
            net = after["enterprise_value"] - before["enterprise_value"]
            rates.append((label, [_final_growth_change(before, after), signed(parts[0]), signed(parts[1]), signed(net)]))
            if net * parts[0] < 0:
                offsets.append(label)
    if rates:
        columns = ["Final forecast growth", "Fixed cash flows", "Growth path effect", "Step change"]
        st.markdown(_table(f"When rates change the growth path · {currency}", "Step", columns, rates),
                    unsafe_allow_html=True)
        st.caption("The model can adjust growth as the discount rate or terminal growth changes. "
                   "First reprice the previous forecast cash flows at the new rate. Then apply the adjusted "
                   "growth path. Together these explain the step above.")
        if offsets:
            st.caption("The growth adjustment reversed the direction of the fixed cash flow effect for "
                       + ", ".join(offsets) + ".")


def _common_ev(st, comparison, currency, key):
    """Offer only explicit owner targets. Never substitute either forward model's output."""
    options = {}
    for source in ("latest", "earlier"):
        value = comparison[source]["inputs"].get("assumed_enterprise_value")
        if _positive(value) and value not in options.values():
            name = "Later" if source == "latest" else "Earlier"
            options[f"{name} save · {currency} {value:,}"] = value
    if options:
        choice = st.selectbox("Enterprise value for both saves", [*options, "Enter another value"],
                              key=key + "-source")
        if choice in options:
            return options[choice]
    target = st.number_input(f"Enterprise value to test (full {currency})", value=None, min_value=0.,
                             key=key + "-amount", help="Use the enterprise value in whole currency units. "
                             "Share price and equity market value are different measures.")
    if target is not None and not _positive(target):
        st.warning("Enter a positive enterprise value within the model limits.")
        return None
    return target


def _show_required_margins(st, before, after, comparison, key):
    if not st.checkbox("Compare required FCFF margins and sales growth at one enterprise value", key=key):
        return
    currency = comparison["latest"]["annual"].currency
    target = _common_ev(st, comparison, currency, key)
    if target is None:
        return
    first, last, *_ = comparison["assumption_replay"]

    def calculate(context, params):
        return run_online_scenario(context, params, assumed_enterprise_value=target)

    cases = {"Earlier": calculate(before, first), "Later": calculate(after, last)}
    if any(case["status"] != "calculated" for case in cases.values()):
        st.caption("The reverse comparison could not be reproduced. Check both saves.")
        return
    render_reverse_cases(st, cases, target, currency)
    from src.holdings_sales_bridge import render_sales_bridge
    render_sales_bridge(st, before, after, cases, target, currency, key)
    a, b = (case["assumptions"] for case in cases.values())
    if (a["revenue_growth"] == b["revenue_growth"] and a["forecast_years"] == b["forecast_years"]
            and a["growth_path"] != b["growth_path"]):
        st.caption("Same growth input, different applied paths. The rate assumptions changed final forecast "
                   "growth · " + _final_growth_change(*cases.values()) + ".")
    if any(case["reverse_dcf"]["status"] != "calculated" for case in cases.values()):
        st.caption("Both saves need a verified required margin to measure the change.")
        return
    start, end = (case["reverse_dcf"]["required_fcff_margin"] for case in cases.values())
    detail = f"Required margin change · {margin_change(end, start)}"
    if before["scenario_base"]["revenue"] != after["scenario_base"]["revenue"]:
        bridge = calculate(after, first).get("reverse_dcf")
        if bridge and bridge["status"] == "calculated":
            middle = bridge["required_fcff_margin"]
            detail += (f" · Revenue effect · {margin_change(middle, start)}"
                       f" · Other inputs · {margin_change(end, middle)}. Apply the later revenue first.")
        else:
            detail += " · The intermediate margin could not be verified, so the split is unavailable."
    st.caption(detail)
    st.caption("The assumed enterprise value stays fixed. Changing your own margin alone changes the gap "
               "to the required margin. It leaves the requirement unchanged.")


def render_valuation_history(st, issuer, saves, *, inventory, today, check=None):
    if len(saves) < 2:
        st.caption("Save two Workbench versions for this company to compare valuations.")
        return
    versions = {s["snapshot_id"]: s for s in saves[:10]}
    ids = list(versions)
    key = "hp-compare-" + ids[0]

    def label(sid):
        save = versions[sid]
        scenario = save["context"].get("scenario")
        hint = " · Scenario saved" if isinstance(scenario, dict) and scenario.get("status") == "calculated" else ""
        return f"{save['saved_at'][:16]} UTC · {sid[:10]}{hint}"

    st.markdown("#### Valuation history")
    later = ids[0]
    if len(ids) > 2:
        later = st.selectbox("Later valuation save", ids[:-1], key=key + "-later", format_func=label)
    historical = later != ids[0]
    if historical:
        st.caption("Historical pair · The latest save and active scenario inputs stay unchanged.")
    selected = st.selectbox("Compare later save with" if historical else "Compare latest save with",
                            ids[ids.index(later) + 1:], key=key + "-" + later, format_func=label)
    before, after = versions[selected], versions[later]
    comparison = valuation_comparison(issuer, before, after, inventory=inventory, today=today, saves=saves, check=check)
    left, right = comparison["earlier"], comparison["latest"]
    if not left["observed"] or not right["observed"]:
        st.caption("Comparison held. Check the filing and issuer behind both saves.")
        return
    rows = [("Saved", [s["saved_at"][:10] for s in (before, after)]),
            ("Observed", [str(r["observed"]) for r in (left, right)]),
            ("Annual revenue period", [r["annual"].end if r["annual"] else "—" for r in (left, right)])]
    subjects = [r["peer"]["subject"] if r["peer"] else None for r in (left, right)]
    if any(subjects):
        rows.extend([
            ("USD close", [f"{s['price']:,.2f} · {s['price_date']}" if s else "—" for s in subjects]),
            ("Annual diluted EPS · USD", [f"{s['eps']:,.2f} · {s['period_end']}" if s else "—" for s in subjects]),
            ("Annual P/E", [f"{s['multiple']:.2f}×" if s else "—" for s in subjects]),
        ])
    st.markdown(_table("Historical evidence by save", "Evidence", ["Earlier", "Later"], rows), unsafe_allow_html=True)
    if comparison["pe_change"] is not None:
        st.caption(f"Annual P/E changed by {comparison['pe_change']:+.2f}× on unchanged reported EPS.")
    elif comparison["pe_reason"]:
        st.caption(comparison["pe_reason"])
    elif change := comparison["annual_change"]:
        if change.eps_growth is not None:
            st.caption(f"The later 10-K reports a {change.eps_growth:+.2%} change in diluted EPS "
                       "and repeats the earlier reported figure.")
        if change.reason:
            st.caption("P/E attribution unavailable. " + change.reason)
        else:
            values = [f"{v:+.2f}×" for v in (change.price_effect, change.earnings_effect, change.total)]
            st.markdown(_table("Annual P/E change", "Measure", ["Price effect", "EPS effect", "Net change"],
                               [("Annual P/E", values)]), unsafe_allow_html=True)
            st.caption("First apply the later close to the earlier EPS, then use the later EPS. "
                       "The saved price histories cover both dates without a disclosed intervening split.")
        with st.container(horizontal=True):
            for name, subject in zip(("Earlier", "Later"), subjects):
                st.link_button(f"{name} filing · {subject['filed']}", subject["filing_ref"],
                               key=f"{key}-{name}-{later}-{selected}")
    elif left["peer"] or right["peer"]:
        st.caption("P/E change needs two eligible closes in date order and comparable annual earnings.")
    if comparison["enterprise_change"] is not None:
        currency = right["annual"].currency
        st.markdown(_table(f"Hypothetical enterprise value · {currency}", "Earlier",
                           ["Revenue effect", "Assumption effect", "Later", "Change"],
                           [(_amount(comparison["before_ev"]), [_amount(comparison[k]) for k in (
                               "revenue_effect", "input_effect", "after_ev", "enterprise_change")])]),
                    unsafe_allow_html=True)
        st.caption(comparison["inputs"] or "The five model inputs are unchanged at displayed precision.")
        st.caption("First apply the earlier assumptions to the later saved revenue, then change the "
                   "assumptions. Save order can differ from filing order. K, M, B and T indicate scale.")
        _show_assumptions(st, after["context"], comparison["assumption_replay"], f"{key}-inputs-{selected}-{later}")
        _show_required_margins(st, before["context"], after["context"], comparison, f"{key}-ev-{selected}-{later}")
    elif reason := comparison.get("enterprise_reason"):
        st.caption(reason)
    else:
        st.caption("Enterprise value change requires two reproducible saved DCF scenarios in the same currency.")
    st.button("Open both saved versions", key=key + "-open-" + later + selected,
              on_click=st.query_params.from_dict,
              args=(_workbench_query(issuer, after, before, section="valuation"),))
