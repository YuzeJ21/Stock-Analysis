"""Find simultaneous answers across the owner's followed questions without double-counting shared facts."""
from dataclasses import dataclass
from itertools import combinations

from src import holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_business_question import answer, parse
from src.holdings_concentration import stock_exposure
from src.holdings_question_monitor import snapshot
from src.holdings_scenarios import scenario_weight
from src.holdings_shared_theses import _prices, ask_about_results


def _measure(subject):
    # The revenue question and the narrower net sales question can use the same direct statement.
    return "revenue" if subject == "net sales" else subject


def _clauses(parsed):
    parts, window = parsed
    return {(_measure(subject), window): up for subject, up in parts}


def separate(matches, size):
    """Return each qualifying group without recycling a measure across its conditions."""
    for group in combinations(matches, size):
        measures = [name for code in group for name, _ in matches[code]]
        if len(set(measures)) == len(measures):
            yield group


def interaction(left, right):
    a, b = _clauses(left), _clauses(right)
    common = a.keys() & b.keys()
    if any(a[k] != b[k] for k in common):
        return "Opposite directions"
    if common:
        return "Same direction reused"
    return "Separate comparisons"


@dataclass(frozen=True)
class Overlap:
    matched: int
    distinct: int
    ceiling: int
    unknown: int


def observed(tests, results):
    labels = {"Rose": True, "Fell": False, "Flat": None}
    return {(_measure(f.subject), test[1]): labels[f.direction]
            for test, row in zip(tests, results, strict=True) for f in row.facts if f}


def consistent(known, clauses):
    constraints = dict(known)
    return all(constraints.setdefault(k, up) == up for test in clauses for k, up in test.items())


def score(tests, results):
    """Only checked matches count. Missing facts can expand the ceiling but cannot resolve a contradiction."""
    known = observed(tests, results)
    matches, possible = {}, []
    for index, (test, row) in enumerate(zip(tests, results, strict=True)):
        if row.status == "Matches":
            matches[index] = _clauses(test)
        if row.status == "Unknown":
            possible.append(_clauses(test))
    distinct = next((n for n in range(len(matches), 0, -1) if any(separate(matches, n))), 0)
    ceiling = len(matches)
    for size in range(1, len(possible)+1):
        for group in combinations(possible, size):
            if consistent(known, group):
                ceiling = len(matches)+size
                break
    return Overlap(len(matches), distinct, ceiling, len(possible))


def _coverage(st, scores, count, profile, context):
    values, day = _prices(profile, context["checks"], context["now"])
    def weight(names):
        return scenario_weight(stock_exposure(values, names)[1]) if values else "—"

    rows = []
    for minimum in range(1, count+1):
        groups = [[k[0] for k, s in scores.items() if getattr(s, attr) >= minimum]
                  for attr in ("matched", "distinct", "ceiling")]
        rows.append((f"At least {minimum}", ", ".join(groups[0]) or "—", *(weight(names) for names in groups)))
    cols = ("Matches", "Verified holdings", "Verified", "Without reused measures", "Upper bound")
    st.html(view._wrap(view._table("Stock weight across followed questions", cols, rows)))
    st.caption((f"All confirmed stocks at the {day} close. " if values else "Weights need checked closes for all stocks. ")
               + "Each stock counts once per column. The upper bound allows missing comparisons to match only "
               "where checked directions and the other conditions permit. It is not a probability.")


def collect_facts(row, code, observations, links):
    """Use one copy per definition and date pair, independent of how often it was tested."""
    for q in row.reports:
        links[q.period.end] = q.period.source_url
    earlier, latest = row.reports
    for fact in row.facts:
        name = (_measure(fact.subject), fact.basis, earlier.period.duration, latest.period.duration)
        if name not in observations:
            dates = " → ".join(f"{q.period.start} to {q.period.end}" for q in row.reports)
            observations[name] = ([], latest.accepted_at.date(), dates + "\n" + fact.statement)
        observations[name][0].append(code)


def _evidence(st, key, saved, results, current, scope):
    observations, links, rows = {}, {}, []
    for code, baseline, row, check in zip("ABCD"[:len(saved)], saved, results, current, strict=True):
        earlier = next((r for r in baseline.results if r.identity == key), None)
        prior = earlier.status if earlier else "Outside portfolio"
        change = ("New holding" if not earlier else "Same evidence" if check == earlier else "Evidence changed")
        rows.append((code, baseline.saved_at[:10], prior, earlier.end if earlier and earlier.end else "—",
                     row.status, change))
        if row.issue:
            st.caption(f"{code} · {row.issue}")
            continue
        collect_facts(row, code, observations, links)
    cols = ("Question", "Saved UTC", "At save", "Earlier end", "Now", "Evidence")
    st.html(view._wrap(view._table("My separate comparison dates", cols, rows)))
    st.caption("Each baseline is the one you chose for that question. They can have different dates. "
               "The overlap above uses only the current checked answers.")
    with st.container(horizontal=True):
        for end, link in sorted(links.items()):
            st.link_button(f"{key[0]} · Overlap 10-Q · {end}", link, key=_scope(scope, end))
    passages, labels = {}, {}
    for code, (uses, day, text) in zip("ABCDEFGH", observations.values()):
        labels[code] = f"observation {code} · used in {', '.join(uses)}"
        passages[code] = day, text, ""
        st.text(f"Observation {code} · Questions {', '.join(uses)} · Latest acceptance {day} UTC\n{text}",
                width="stretch")
    if len(passages) >= 2 and st.checkbox("Challenge my explanation across these results", key=scope+"-challenge"):
        st.caption("Repeated measures appear once per window. Only the selected observations with dates and your "
                   "two explanations go to Apple’s on-device model on request. It can select an observation or abstain.")
        if len(passages) > 4:
            chosen = st.multiselect("Observations to challenge", list(passages), max_selections=4,
                                    format_func=labels.get, key=scope+"-facts")
            if len(chosen) < 2:
                return
            passages = {code: passages[code] for code in chosen}
        ask_about_results(st, _scope(scope, passages), passages, labels, "Why might these results occur together?",
                          "Ask this Mac about overlapping results", "hp-overlap-challenge")


def render(st, companies, profile, context, active, revision, *, history=None, root=None):
    token = _scope("joint-questions", profile.revision, revision)
    selected = st.multiselect("Followed questions to compare", sorted(active), max_selections=4, key=token)
    if len(selected) < 2 or any(q not in active for q in selected):
        st.caption("Choose two to four followed questions. Nothing is written to their histories.")
        return
    tests = tuple(parse(q) for q in selected)
    if len({(frozenset(parts), window) for parts, window in tests}) != len(tests):
        st.caption("Two selections ask the same question in a different order. Keep one of them.")
        return
    codes = "ABCD"[:len(tests)]
    for code, q in zip(codes, selected, strict=True):
        st.text(f"{code} · {q}", width="stretch")
    for i, j in combinations(range(len(tests)), 2):
        relation = interaction(tests[i], tests[j])
        if relation != "Separate comparisons":
            st.caption(f"{codes[i]} and {codes[j]} · {relation} for the same measure and window.")
    results, scores, rows = {}, {}, []
    for key, company in companies.items():
        results[key] = tuple(answer(company, t, context["inventories"].get(key), context["incomplete"]) for t in tests)
        counts = scores[key] = score(tests, results[key])
        rows.append((key[0], *(r.status for r in results[key]), counts.matched, counts.distinct, counts.ceiling))
    cols = ("Holding", *codes, "Matches", "Without reuse", "At most")
    st.html(view._wrap(view._table("Overlapping business questions", cols, rows)))
    st.caption("Without reuse counts the largest group of matches with no measure in common, even across time "
               "windows. Revenue and net sales count as one measure. Different measures can still be related. "
               "Each holding uses its own latest checked direct quarter.")
    _coverage(st, scores, len(selected), profile, context)
    if history and st.checkbox("Test a sales cut where business patterns overlap",
                               key=_scope(token, selected, "cash-flow")):
        from src.holdings_question_valuation import render_valuation
        render_valuation(st, tests, results, companies, profile, history, context, _scope(token, selected, results))
    if st.checkbox("Which holdings entered or left the overlap?", key=_scope(token, selected, "movement")):
        from src.holdings_question_movement import render_movement
        render_movement(st, tests, results, companies, profile, context, _scope(token, selected, results))
        return
    names = {k[0]: k for k in results}
    name = st.selectbox("Trace overlapping results for", list(names), key=_scope(token, selected))
    if name in names:
        key = names[name]
        current = tuple(snapshot({key: result})[0] for result in results[key])
        if root is not None and st.checkbox("What was public when I made an earlier judgment?",
                                            key=_scope(token, key, selected, "judgment")):
            from src.holdings_overlap_memory import render_memory
            render_memory(st, root, profile, key, tests, results[key], context, _scope(token, selected, key, current))
            return
        _evidence(st, key, [active[q] for q in selected], results[key], current,
                  _scope(token, selected, key, current))
