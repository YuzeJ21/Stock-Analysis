"""Choose a short research session by unique holding coverage, independently of the reading journal."""
from fractions import Fraction

from src import holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_scenarios import scenario_weight


_ACTIVE = "hp-active-reading-plan"
_CHALLENGES = {"prediction-conflict", "guidance-overlap", "mixed", "portfolio", "follow-up", "followed",
               "shared-thesis", "thesis", "hypothesis", "first-paired-filing", "linked-results", "sales-gap"}


def select(questions, names, values, limit):
    """Exact maximum coverage over the tracked issuers. Prefer fewer questions then earlier ones."""
    bits = {name: 1 << i for i, name in enumerate(names)}
    weights = {bits[n]: Fraction(values[n]) if values else 1 for n in names}
    best = {0: ()}
    seen = set()
    for i, q in enumerate(questions):
        mask = sum(bits[n] for n in set(q.holdings) if n in bits)
        if not mask or mask in seen:
            continue
        seen.add(mask)
        for previous, plan in tuple(best.items()):
            union = previous | mask
            if union == previous or len(plan) >= limit:
                continue
            revised = plan + (i,)
            if union not in best or (len(revised), revised) < (len(best[union]), best[union]):
                best[union] = revised

    def rank(item):
        mask, indexes = item
        return -sum(v for bit, v in weights.items() if mask & bit), len(indexes), indexes

    _, chosen = min(best.items(), key=rank)
    return tuple(questions[i] for i in chosen)


def _size(values, names):
    if not values:
        return str(len(names))
    return scenario_weight(stock_exposure(values, names)[1])


def _show(st, selected, states, values, names, active):
    rows, covered = [], set()
    for i, q in enumerate(selected, 1):
        added = set(q.holdings) - covered
        covered.update(added)
        rows.append((str(i), q.title, states[q.topic], ", ".join(q.holdings), ", ".join(sorted(added)),
                     _size(values, added)))
    title = "Current reading plan" if active else "Proposed reading plan"
    fields = ("#", "Question", "Status", "Holdings", "New to plan", "Added weight" if values else "Added count")
    st.html(view._wrap(view._table(title, fields, rows)))
    label = f"{len(covered)} of {len(names)} holdings"
    if values:
        label += " · " + _size(values, covered) + " of all stocks"
    remaining = ", ".join(n for n in names if n not in covered) or "None"
    st.text(f"{len(selected)} questions · {label}\nOutside this plan · {remaining}", width="stretch")


def _receipt(sheet, selected, values, as_of):
    return _scope("reading-plan", sheet, [(q.topic, q.version, q.holdings) for q in selected],
                  as_of if values else None, sorted(values.items()) if values else None)


def start(st, sheet, plan, states, values, as_of, label, *, detail=None, brief=None):
    receipt = _receipt(sheet, plan, values, as_of)
    if st.button(label, key=_scope(receipt, states, detail, brief, "start")):
        order = tuple(q.topic for q in plan)
        st.session_state[_ACTIVE] = receipt, order, brief
        st.session_state["hp-reading-choice"] = order[0]
        st.rerun()


def reading_order(st, profile, index, states, values, as_of):
    """A plan is session-only. A new source or changed denominator invalidates it before navigation."""
    names = tuple(p.ticker for p in profile.positions)
    if not values or set(values) != set(names):
        values = None
    state = st.session_state
    all_topics = list(index)
    from src.holdings_research_brief import render as render_brief, signature
    if active := state.get(_ACTIVE):
        receipt, order = active[:2]
        brief = active[2] if len(active) > 2 else None
        valid = not brief or brief[2] == signature(index.values(), *brief[:2])
        selected = [index[k] for k in order if k in index]
        if valid and len(order) == len(selected) and receipt == _receipt(profile.revision, selected, values, as_of):
            if brief:
                st.text(f"Research brief for {brief[0]}")
            _show(st, selected, states, values, names, True)
            others = sum(s != "Read" and k not in order for k, s in states.items())
            st.caption(f"{others} other questions remain unread. Pausing saves your place and ends the short plan.")
            st.button("Return to all research questions", key="hp-reading-clear", on_click=state.pop,
                      args=(_ACTIVE, None))
            return list(order)
        state.pop(_ACTIVE, None)
        st.caption("The holdings, prices or selected evidence changed. Rebuild the plan from current questions.")
    render_brief(st, profile, index, states, values, as_of, start)
    if len(index) < 2 or not st.checkbox("Plan a short review across holdings",
                                        key=_scope("plan-daily", profile.revision)):
        return all_topics
    st.caption("Maximize the distinct holdings reached within your question limit. Count a holding once, even "
               "when several questions mention it. Ties favor fewer questions, then changed evidence and Daily "
               "order. Coverage measures what you will look at. It says nothing about expected losses or urgency.")
    if values:
        st.caption(f"Using the full stock value at {as_of} closes. Watchlist names carry no weight.")
    else:
        st.caption("Comparable prices unavailable. The plan maximizes the number of holdings reached.")
    group = st.selectbox("Which questions should the plan cover?",
                         ["Open and changed", "Shared across holdings", "Test my assumptions", "Changed evidence only"],
                         key="hp-reading-filter")
    later = group != "Changed evidence only" and st.checkbox("Include questions kept for later", key="hp-plan-later")
    wanted = ["Changed"]
    if group != "Changed evidence only":
        wanted.append("Open")
    if later:
        wanted.append("Later")
    questions = [q for status in wanted for q in index.values() if states[q.topic] == status]
    eligible = [q for q in questions if len(q.holdings) >= (2 if group == "Shared across holdings" else 1)]
    if group == "Test my assumptions":
        eligible = [q for q in eligible if q.kind in _CHALLENGES]
    if unassigned := [q for q in questions if not q.holdings]:
        st.text("Separate portfolio questions · " + " · ".join(q.title for q in unassigned), width="stretch")
    if not eligible:
        st.caption("No unread questions with matching holdings. The full reading list remains available.")
        return all_topics
    limit = st.selectbox("Maximum questions", range(1, min(len(names), len(eligible))+1), key="hp-plan-limit")
    plan = select(eligible, names, values, limit)
    if not plan:
        return all_topics
    _show(st, plan, states, values, names, False)
    start(st, profile.revision, plan, states, values, as_of, "Use this reading plan")
    return all_topics
