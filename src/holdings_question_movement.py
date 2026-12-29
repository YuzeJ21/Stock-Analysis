"""Compare overlapping business patterns at adjacent checked quarters using one current stock basket."""
from dataclasses import dataclass

from src import holdings_review as view
from src.holdings_concentration import stock_exposure
from src.holdings_question_overlap import _clauses, separate
from src.holdings_question_trends import _changed, trace
from src.holdings_scenarios import scenario_weight
from src.holdings_shared_theses import _prices


@dataclass(frozen=True)
class Movement:
    before: tuple
    after: tuple
    old: tuple
    new: tuple
    gaps: tuple

    @property
    def status(self):
        if self.gaps:
            return "Unknown"
        if self.before and self.after:
            return "Repeated group" if set(self.before) & set(self.after) else "Different group"
        if self.after:
            return "Entered"
        return "Left" if self.before else "Below both"


def groups(tests, rows, size):
    matched = {code: _clauses(test) for code, test, row in zip("ABCD", tests, rows) if row.status == "Matches"}
    return tuple(" + ".join(g) for g in separate(matched, size))


def movement(company, tests, results, context, minimum):
    paths = [trace(company, row, test, context) for test, row in zip(tests, results, strict=True)]
    gaps = tuple(f"{code} · {path.stop}" for code, path in zip("ABCD", paths) if len(path.sequence) < 2)
    if gaps:
        return Movement((), (), (), (), gaps)
    old = tuple(path.sequence[1] for path in paths)
    return Movement(groups(tests, old, minimum), groups(tests, results, minimum), old, results, ())


def _weights(st, cases, profile, context):
    values, day = _prices(profile, context["checks"], context["now"])
    group = {status: [name for name, case in cases.items() if case.status == status]
             for status in ("Entered", "Left", "Repeated group", "Different group", "Below both", "Unknown")}
    if not values:
        st.caption("Holdings can still be compared. Stock weights need current checked closes for every holding.")
        return
    def weight(names):
        return stock_exposure(values, names)[1]

    before = weight([name for name, case in cases.items() if case.before])
    after = weight([name for name, case in cases.items() if case.after])
    st.text(f"Verified on both dates · Qualifying weight {scenario_weight(before)} → {scenario_weight(after)} · "
            f"Change {view.pct(after-before, unit=' pp')}", width="stretch")
    rows = [(status, ", ".join(names) or "—", scenario_weight(weight(names))) for status, names in group.items()]
    st.html(view._wrap(view._table("Current stock weight by overlap change", ("Group", "Holdings", "Weight"), rows)))
    st.caption(f"Both comparisons use all stocks at the {day} close. Unknown holdings stay in the denominator "
               "and out of both qualifying amounts. This isolates changes in the business tests from changes "
               "in portfolio size or prices.")


def render_movement(st, tests, results, companies, profile, context, token):
    possible = {code: _clauses(test) for code, test in zip("ABCD", tests)}
    choices = [n for n in range(1, len(tests)+1) if any(separate(possible, n))]
    minimum = st.selectbox("Minimum matches without reusing a measure", choices,
                           index=min(1, len(choices)-1), key=token+"-threshold")
    cases = {k[0]: movement(company, tests, results[k], context, minimum) for k, company in companies.items()}
    st.caption("Compare each latest direct quarter with the preceding one. A group is a set of matching "
               "questions without shared measures. Repeated means at least one qualifying group persisted. "
               "Different means the threshold still holds, but every qualifying group changed.")
    rows = []
    for name, case in cases.items():
        if case.gaps:
            rows.append((name, "—", "—", "—", "—", case.status))
            continue
        rows.append((name, case.old[0].reports[-1].period.end, ", ".join(case.before) or "None",
                     case.new[0].reports[-1].period.end, ", ".join(case.after) or "None", case.status))
    cols = ("Holding", "Previous end", "Earlier groups", "Current end", "Current groups", "Change")
    st.html(view._wrap(view._table("Overlap between adjacent quarters", cols, rows)))
    _weights(st, cases, profile, context)
    name = st.selectbox("Explain the overlap change for", list(cases), key=token+"-trace")
    case = cases[name]
    if case.gaps:
        st.caption("A complete result requires both comparisons for every selected question. "
                   "No missing quarter is inferred.")
        for gap in case.gaps:
            st.caption(gap)
        return
    rows, links = [], {}
    for code, old, new in zip("ABCD", case.old, case.new):
        rows.append((code, old.status, new.status, _changed(old, new)))
        with st.expander(f"{name} · Compare the two answers to {code}"):
            st.text(old.text + "\n\n" + new.text, width="stretch")
        for q in old.reports+new.reports:
            links[q.period.end] = q.period.source_url
    st.html(view._wrap(view._table("Directions behind the overlap change",
                                   ("Question", "Earlier", "Latest", "Measure"), rows)))
    with st.container(horizontal=True):
        for end, url in sorted(links.items()):
            st.link_button(f"{name} · Overlap history · {end}", url, key=token+name+end)
