"""Explore persistence of an annual sales surprise and question it against dated research."""
from math import isclose

from src import holdings_passage_review as local, holdings_review as view
from src.company_research_notes import CompanyNotesScope, load_company_notes
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_dcf_outcomes import persistence_path
from src.holdings_valuation_memory import thesis_window
from src.online_peer_valuation import _positive


def feasible(temporary, persistent, target):
    """With fixed rates and margin, present value is affine in the fraction carried forward."""
    if not _positive(target):
        raise ValueError("Use a positive enterprise value.")
    if min(temporary, persistent) >= target:
        return 0., 1.
    if max(temporary, persistent) < target:
        return None
    crossing = (target - temporary) / (persistent - temporary)
    return (crossing, 1.) if persistent > temporary else (0., crossing)


def _threshold(st, item, low, high, token):
    saved = item.saved_target if _positive(item.saved_target) else None
    target = st.number_input("Enterprise value to meet at the original date (full USD)", value=saved,
                             min_value=0., key=token+"-target")
    if saved is not None:
        st.caption(f"Original assumed enterprise value · {view.money(saved)}. Changes here are temporary.")
    if target is None:
        return
    if not _positive(target):
        st.caption("Use a positive enterprise value within the model limits.")
        return
    region = feasible(low, high, target)
    if region is None:
        st.text("No share of this surprise from 0% to 100% reaches that enterprise value.")
    elif region == (0., 1.):
        st.text("Every share from 0% to 100% reaches that enterprise value.")
    else:
        lower, upper = region
        boundary, direction = (lower, "at least") if high > low else (upper, "at most")
        path = persistence_path(item, boundary)
        st.text(f"Meeting the target requires {direction} {boundary:.4%} of the sales gap to persist. "
                f"At that boundary, year-two sales are {view.money(path.sales[1])} and exit sales are "
                f"{view.money(path.sales[-1])}.", width="stretch")
        st.caption("The displayed boundary is rounded. With a fixed margin and discount rates, the model "
                   "value changes linearly between the endpoints.")


def _observations(item):
    day = _utc_timestamp(item.current["accepted_at"]).date()
    period = item.current["period_end"]
    p = item.progress
    observations = {"A": (day, f"Annual sales for {period} were {view.money(item.actual)}, "
                          f"compared with {view.money(item.base)} in the preceding annual period. "
                          f"Growth was {view.pct(p.growth_pct)}.", "")}
    if p.prior_margin_pct is not None and p.current_margin_pct is not None:
        observations["B"] = (day, f"Annual operating margin for {period} was {view.pct(p.current_margin_pct, signed=False)} "
                             f"compared with {view.pct(p.prior_margin_pct, signed=False)} a year earlier.", "")
    return observations


def _memory(st, issuer, item, root, now):
    if root is None:
        return None
    try:
        notes = load_company_notes(CompanyNotesScope("local", issuer.ticker, issuer.sec_cik), project_root=root)
        window = thesis_window(notes.journal, _utc_timestamp(item.saved), now)
    except (OSError, ValueError, RecursionError, OverflowError):
        st.caption("Could not verify thesis timing. You can still write two interpretations.")
        return None
    if not window:
        st.caption("No earlier thesis on file for this model.")
        return None
    if window.replacement:
        st.caption(f"The thesis in effect at the save was replaced on {window.replacement.recorded_at}. "
                   "Only the earlier version is shown.")
    return window


def _interpretations(st, window, token):
    left = right = ""
    if window:
        st.text(f"Thesis before this save · {window.thesis.recorded_at}\n{window.thesis.summary}", width="stretch")
        for kind in ("assumption", "counter_thesis"):
            old = next((r for r in reversed(window.before) if r.entry_type == kind), None)
            if old:
                label = "Assumption" if kind == "assumption" else "Counterargument"
                st.text(f"{label} · {old.recorded_at}\n{old.summary}", width="stretch")
                if kind == "assumption":
                    left = old.summary
                else:
                    right = old.summary
        left = left or window.thesis.summary
        st.caption("The latest entries before the model was saved are starting points. Their dates cannot show "
                   "which reasoning you used. Edit the two interpretations here without changing the journal.")
    why = st.text_area("Why might the sales difference last?", value=left, key=token+"-why")
    other = st.text_area("What could make it temporary?", value=right, key=token+"-other")
    return why.strip(), other.strip()


def _question(st, issuer, item, root, now, scope):
    observations = _observations(item)
    for code, (day, paragraph, _) in observations.items():
        st.text(f"{code} · 10-K accepted {day} UTC\n{paragraph}", width="stretch")
    p = item.progress
    if "B" in observations:
        if p.growth_pct > 0 and p.current_margin_pct < p.prior_margin_pct:
            st.text("Sales rose while operating margin fell. What would have to change for the extra sales "
                    "to convert to cash at the assumed rate?")
        if p.growth_pct < 0 and p.current_margin_pct > p.prior_margin_pct:
            st.text("Sales fell while operating margin rose. How much of the sales decline reflects a shift in mix?")
        st.caption("Operating margin and the assumed FCFF margin measure different things. Cash conversion "
                   "remains an assumption.")
    else:
        st.caption("No comparable operating margins. Sales alone cannot establish profitability.")
    if not st.checkbox("Compare two explanations with my earlier thesis", key=scope+"-memory"):
        return
    window = _memory(st, issuer, item, root, now)
    token = _scope(scope, window, observations)
    why, other = _interpretations(st, window, token)
    if not why or not other or why.casefold() == other.casefold():
        st.caption("Give two distinct explanations to request a question.")
        return
    st.caption("Only the two text boxes and the dated annual observations above go to Apple’s on-device model "
               "when requested. It may select a question or abstain. The model cannot change the valuation, "
               "choose a persistence rate or update your notes.")
    ticket = _scope(token, why, other)
    state = "hp-dcf-local-question"
    if st.button("Ask this Mac which observation to challenge", key=ticket+"-ask"):
        st.session_state[state] = ticket, local.select_passage(why, other, observations)
        st.rerun()
    saved, result = st.session_state.get(state, (None, None))
    if saved != ticket:
        return
    if isinstance(result, tuple) and result[0] in observations and result[1] in local._TESTS:
        code, reason = result
        question, action = local._TESTS[reason]
        st.text(f"Question about {code} · {question}\n{action}", width="stretch")
    else:
        st.caption(local._HOLDS.get(result, local._HOLDS["unavailable"]))


def render_challenge(st, issuer, item, root, now, revision):
    if isclose(item.actual, item.expected[0], rel_tol=1e-12):
        st.caption("Reported sales matched the applied year-one projection. There is no gap to carry forward.")
        return
    token = _scope(issuer.ticker, issuer.sec_cik, item, revision)
    st.caption("Year one always uses reported sales. At 0% persistence, year two returns to the original sales "
               "path. At 100%, the later growth rates apply to the reported base. Between them, each later "
               "year retains the chosen share of the difference. No cash-flow assumptions change.")
    pct = st.slider("Share of the sales gap that persists after year one (%)", 0, 100, 50, key=token+"-share")
    paths = {n: persistence_path(item, n / 100) for n in sorted({0, pct, 100})}
    rows = [(f"{n}%", view.money(path.sales[1]), view.money(path.sales[-1]), view.money(path.value),
             view.money(path.value - item.original, signed=True)) for n, path in paths.items()]
    fields = ("Persists", "Year-two sales", "Exit sales", "Enterprise value", "vs saved EV")
    st.html(view._wrap(view._table("Persistence of the sales gap", fields, rows)))
    _threshold(st, item, paths[0].value, paths[100].value, token)
    _question(st, issuer, item, root, now, token)
