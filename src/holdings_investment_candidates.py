"""Test the same hypothetical shift against both current and previous cumulative cash statements."""
from decimal import Decimal, localcontext
from fractions import Fraction
from math import ceil

from src import holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_interim_cash import review
from src.holdings_question_candidates import checked_candidate
from src.holdings_research_priority import eligible
from src.holdings_scenarios import scenario_weight


def difference(held, candidate):
    for label, a, b in zip(("Latest", "Earlier"), held, candidate, strict=True):
        if not a or not b:
            return f"{label} pair missing"
        if a.operations <= 0 or b.operations <= 0:
            return f"{label} operating cash not positive"
        if a.period.duration != b.period.duration:
            return f"{label} dates differ"
        for name in ("cash_from_operations", "capital_expenditures"):
            if a.period.facts[name].definition != b.period.facts[name].definition:
                return f"{label} definitions differ"
    return ""


def limits(held, candidate):
    """Whole percentages where both candidate results clear the limit and both held results exceed it."""
    if difference(held, candidate):
        return None

    def first_clear(row):
        return ceil(100 * Fraction(row.spending) / Fraction(row.operations))

    low = max(map(first_clear, candidate))
    high = min(1000, min(map(first_clear, held))-1)
    return (low, high) if low <= high else None


def exposure(values, held, source, candidate, portion, limit):
    if (set(values) != {k[0] for k in held} or source not in held or not 0 < portion <= 100 or
            not 0 <= limit <= 1000 or difference(held[source], candidate)):
        raise ValueError("Check the holding, weights and cumulative dates.")
    matched = {k: pair for k, pair in held.items() if not difference(pair, candidate)}
    with localcontext() as ctx:
        ctx.prec = 128
        outside = stock_exposure(values, {k[0] for k in held.keys()-matched.keys()})[1]
        shifted = values[source[0]] * portion / 100
        total = sum(values.values())
        rows = []
        for i, row in enumerate(candidate):
            high = {k[0] for k, pair in matched.items() if pair[i].above(limit)}
            before = stock_exposure(values, high)[0]
            change = shifted * (int(row.above(limit)) - int(source[0] in high))
            rows.append((before * 100 / total, (before+change) * 100 / total, change * 100 / total))
        return rows, outside, shifted * 100 / total


def _current(pair, inventory):
    new, _ = pair
    if not new or not inventory or any((row["period_end"] or "") >= new.period.end
                                       for row in inventory["periods"]["annual"] + inventory.get("metadata_gaps", [])):
        return None, None
    return pair


def compare(st, profile, results, watchlist, context, values, day, limit, token):
    names = {k[0]: k for k in watchlist if any(eligible((k, h), profile, watchlist) for h in results)}
    if not names:
        st.caption("No unheld businesses in the research list.")
        return
    choice = st.selectbox("Compare cumulative spending with", list(names), index=None, key=_scope(token, tuple(names)))
    if choice not in names:
        return
    key = names[choice]
    checked, issue = checked_candidate(key, watchlist, context)
    if not checked or key in context["incomplete"]:
        st.caption(issue or "Check the latest filing.")
        return
    candidate = review(*checked, context["now"])
    for item in candidate:
        if item:
            st.text(f"{choice} · {item.observation}", width="stretch")
            st.link_button(f"{choice} · Investment filing · {item.period.end}", item.period.source_url,
                           key=_scope(token, key, item.period))
    held = {k: _current(pair, context["inventories"].get(k)) for k, pair in results.items()}
    if all(candidate):
        from src.holdings_candidate_conversion import render as conversion
        conversion(st, key, watchlist[key][0], checked, candidate, held, context, values, day, token)
    if issue := difference(candidate, candidate):
        st.caption(f"{choice} · {issue}. Need two checked, comparable periods with positive operating cash.")
        return
    references, rows = {}, []
    for k, pair in held.items():
        if issue := difference(pair, candidate):
            rows.append((k[0], "—", "—", "—", "—", issue))
            continue
        references[k[0]] = k
        span = limits(pair, candidate)
        label = "None" if not span else f"{span[0]}% to {span[1]}%"
        ratios = [view.pct(x.share, signed=False) for x in (pair[1], candidate[1], pair[0], candidate[0])]
        rows.append((k[0], *ratios, label))
    cols = ("Holding", "Earlier held", f"Earlier {choice}", "Latest held", f"Latest {choice}", "Lower exposure in both")
    st.html(view._wrap(view._table("Investment share across both filing periods", cols, rows)))
    st.caption("PP&E as a share of operating cash. The last column shows every whole percentage limit from "
               "0% through 1,000% where the holding exceeds the limit in both periods and the candidate "
               "stays at or below it in both. The comparison uses unrounded amounts.")
    if not references:
        return
    if not values:
        st.caption("Check all stock closes to model a different mix.")
        return
    scope = _scope(token, key, candidate, held, values, day)
    name = st.selectbox("Reference holding for spending exposure", list(references), index=None, key=scope)
    if name not in references:
        return
    portion = st.number_input(f"Share of {name} to compare with {choice} (%)", min_value=.01, max_value=100.,
                              value=None, key=_scope(scope, name))
    if portion is None:
        return
    changes, outside, weight = exposure(values, held, references[name], candidate, Decimal(str(portion)), limit)
    rows = [(item.period.end, scenario_weight(before), scenario_weight(after), view.pct(delta, unit=" pp"))
            for item, (before, after, delta) in zip(candidate, changes, strict=True)]
    cols = ("Cumulative end", "Above limit today’s mix", "Hypothetical mix", "Change")
    st.html(view._wrap(view._table("Spending exposure in both periods", cols, rows[::-1])))
    st.caption(f"Limit {limit}% · Shift {scenario_weight(weight)} of stock weight from {name} to {choice} "
               f"at the {day} close. Both rows use today’s positions and the same matched companies. "
               f"{scenario_weight(outside)} stays outside the comparison, included in the denominator. "
               "The exercise changes no holdings and does not estimate returns.")
