"""Explain saved enterprise values with an explicit, reproducible order of changes."""
from dataclasses import fields
from math import isfinite

from src.holdings_valuation import valuation_row
from src.holdings_valuation_bridge import annual_pair_conflict, compare_annual_pe, same_eps_split_history
from src.holdings_valuation_monitor import _point
from src.monitor_brief import assumption_changes
from src.online_research_tools import run_online_scenario
from src.online_scenario_ui import _amount, _table
from src.personal_research_list import _workbench_query
from src.scenario_lab import ScenarioParameters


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
        return params, replay["enterprise_value"]


def valuation_comparison(issuer, before, after, *, today, inventory=None, saves=()):
    """A later save can contain older evidence. Present the observation dates explicitly."""
    earlier = valuation_row(issuer, before, profile_key="local", today=today)
    latest = valuation_row(issuer, after, profile_key="local", today=today, inventory=inventory)
    report = dict(earlier=earlier, latest=latest, enterprise_change=None, pe_change=None, pe_reason="", annual_change=None)
    if not earlier["observed"] or not latest["observed"]:
        return report
    if earlier["peer"] and latest["peer"]:
        left, right = (r["peer"]["subject"] for r in (earlier, latest))
        others = ((point[1], point[2], save["context"]) for save in saves[:10]
                  if save is not before and save is not after and (point := _point(issuer, save, today)))
        if conflict := annual_pair_conflict(before["context"], after["context"], others):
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
            report["annual_change"] = compare_annual_pe(before["context"], after["context"], inventory)
    first, last = _replay(before, earlier), _replay(after, latest)
    if not first or not last or earlier["annual"].currency != latest["annual"].currency:
        return report
    # Hold assumptions constant on the new annual revenue before varying the owner's inputs.
    bridge = run_online_scenario(after["context"], first[0])
    if bridge["status"] == "calculated":
        report.update(enterprise_change=last[1] - first[1], before_ev=first[1], after_ev=last[1],
                      revenue_effect=bridge["enterprise_value"] - first[1],
                      input_effect=last[1] - bridge["enterprise_value"],
                      inputs=assumption_changes(before["context"], after["context"]))
    return report


def render_valuation_history(st, issuer, saves, *, inventory, today):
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
    comparison = valuation_comparison(issuer, before, after, inventory=inventory, today=today, saves=saves)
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
    else:
        st.caption("Enterprise value change requires two reproducible saved DCF scenarios in the same currency.")
    st.button("Open both saved versions", key=key + "-open-" + later + selected,
              on_click=st.query_params.from_dict,
              args=(_workbench_query(issuer, after, before, section="valuation"),))
