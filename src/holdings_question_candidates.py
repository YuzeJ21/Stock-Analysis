"""Compare explicitly selected research candidates against one historical portfolio question."""
from dataclasses import replace
from decimal import Decimal, localcontext

from src import holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_business_question import Answer, answer
from src.holdings_business_review import _company
from src.holdings_concentration import stock_exposure
from src.holdings_fundamentals import quarter_sources
from src.holdings_research_priority import eligible
from src.holdings_scenarios import scenario_weight


def checked_candidate(key, watchlist, context):
    issuer, _, load = watchlist[key]
    record = load()
    if not record.statement or not record.saves or not record.inventory:
        return None, record.issue or "Verify saved Workbench filings."
    period, accepted = record.statement
    if period.form != "10-Q":
        return None, "The newest filing is annual. No earlier quarter substituted."
    source = quarter_sources({key: record.saves[0]}, {key: record.saves})[key]
    company = _company(issuer, source, record.inventory, context["checks"].get(key, {}), "Checked", (), (),
                       context["now"])
    if (company.key != key or not company.latest or company.latest.accepted_at != accepted
            or company.latest.period.end != period.end or company.latest.period.source_url != period.source_url):
        return None, "The direct quarter and the latest checked filing differ."
    return (company, source, record.inventory), ""


def _read(key, watchlist, context, parsed):
    checked, issue = checked_candidate(key, watchlist, context)
    if not checked:
        return Answer(key, (), (), issue)
    company, _, inventory = checked
    return answer(company, parsed, inventory, context["incomplete"])


def difference(left, right):
    if left.issue or right.issue:
        return "Incomplete"
    if tuple(q.period.duration for q in left.reports) != tuple(q.period.duration for q in right.reports):
        return "Dates differ"
    if tuple((f.subject, f.basis) for f in left.facts) != tuple((f.subject, f.basis) for f in right.facts):
        return "Definition differs"
    return ""


def _latest(row, inventory):
    """Avoid comparing an older held quarter with a watchlist company's newest statement."""
    if row.issue:
        return row
    end = row.reports[-1].period.end
    if (not inventory or any((r["period_end"] or "") >= end for r in
                             inventory["periods"]["annual"] + inventory.get("metadata_gaps", []))):
        return replace(row, issue="Check the latest filing.")
    return row


def exposure(values, held, original, candidate, share):
    """Matched filing windows only. The rest of the basket stays in the denominator."""
    if (not 0 < share <= 100 or set(values) != {k[0] for k in held} or original not in held
            or candidate.key[0] in values or difference(held[original], candidate)):
        raise ValueError("Check the reference holding, filing dates and business definitions.")
    comparable = {key for key, a in held.items() if not difference(a, candidate)}
    matching = {k[0] for k in comparable if held[k].status == "Matches"}
    other = {k[0] for k in held.keys()-comparable}
    with localcontext() as ctx:
        ctx.prec = 128
        total = sum(values.values())
        before, _ = stock_exposure(values, matching)
        unknown, _ = stock_exposure(values, other)
        amount = values[original[0]] * share / 100
        after = before - (amount if original[0] in matching else 0)
        if candidate.status == "Matches":
            after += amount
        return tuple(v * 100 / total for v in (amount, before, after, unknown))


def _effects(st, results, held, values, day, token):
    references = {k[0]: k for k, a in held.items() if any(not difference(a, c) for c in results)}
    if not references:
        st.caption("A hypothetical comparison requires a holding and candidate with both filing periods "
                   "and definitions aligned.")
        return
    if not values:
        st.caption("All holdings need verified closes and split history to test a change in exposure.")
        return
    name = st.selectbox("Reference holding for a hypothetical change", list(references), index=None,
                        key=token+"-reference")
    if name not in references:
        return
    key = references[name]
    amount = st.number_input(f"Portion of {name} to compare (%)", .01, 100., value=None,
                             key=_scope(token, name, "portion"))
    if amount is None:
        return
    rows = []
    for candidate in results:
        issue = difference(held[key], candidate)
        if issue:
            rows.append((candidate.key[0], "—", "—", "—", "—", issue))
        else:
            weight, before, after, outside = exposure(values, held, key, candidate, Decimal(str(amount)))
            rows.append((candidate.key[0], *(scenario_weight(v) for v in (weight, before, after, outside)),
                         view.pct(after - before, unit=" pp")))
    cols = ("Candidate", "Compared weight", "Matches now", "Matches after", "Outside comparison", "Change")
    st.html(view._wrap(view._table("Exposure to the same reported pattern", cols, rows)))
    st.caption(f"Each row separately redirects the same dollar amount of {name} at the {day} close. "
               "Only companies on the candidate’s exact dates and definitions count as matches. All confirmed "
               "stocks stay in the denominator. Outside comparison includes missing and mismatched results. "
               "Matching a historical pattern says nothing about expected returns or a shared cause.")


def render_candidates(st, profile, watchlist, context, parsed, held, values, day, scope):
    choices = {key[0]: key for key in watchlist if any(eligible((key, k), profile, watchlist) for k in held)}
    if not choices:
        st.caption("No unheld companies are available in the research list.")
        return
    picked = st.multiselect("Unheld businesses to check", list(choices), key=_scope(scope, tuple(choices.values())))
    if not picked or any(name not in choices for name in picked):
        return
    results = [_read(choices[name], watchlist, context, parsed) for name in picked]
    held = {k: _latest(row, context["inventories"].get(k)) for k, row in held.items()}
    token = _scope(scope, "candidates", held, results)
    rows = []
    for candidate in results:
        aligned = [a for a in held.values() if not difference(a, candidate)]
        same = [a.key[0] for a in aligned if a.status == candidate.status]
        opposite = [a.key[0] for a in aligned if a.status != candidate.status]
        issues = [f"{k[0]} · {reason}" for k, a in held.items() if (reason := difference(a, candidate))]
        moves = [f.direction if f else "—" for f in candidate.facts] or ["—"]*len(parsed[0])
        rows.append((candidate.key[0], *moves, candidate.status, ", ".join(same) or "—", ", ".join(opposite) or "—",
                     candidate.issue or ", ".join(issues) or "—"))
    cols = ("Watchlist", *(s.capitalize() for s, _ in parsed[0]), "Result", "Same answer", "Different answer",
            "Cannot compare")
    st.html(view._wrap(view._table("Business question on the watchlist", cols, rows)))
    st.caption("Same answer means both match or both fail the complete question. Two exceptions can fail for "
               "different reasons. These companies are excluded from your saved comparison and stock weights.")
    for a in results:
        if len(a.reports) != 2:
            continue
        st.text(f"{a.key[0]} · Latest 10-Q accepted {a.reports[-1].accepted_at.date()} UTC\n{a.text}", width="stretch")
        with st.container(horizontal=True):
            for r in a.reports:
                st.link_button(f"{a.key[0]} · Watchlist 10-Q · {r.period.end}", r.period.source_url,
                               key=_scope(token, a.key, r.period.end))
    _effects(st, results, held, values, day, token)
