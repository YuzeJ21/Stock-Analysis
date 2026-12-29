"""Start from filed quarterly results, distinguish competing explanations and set a future test."""
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from hashlib import sha256

from src import holdings_portfolio_tests as journal, holdings_review as view
from src.company_operating_metrics import _metrics
from src.holdings_business_history import _scope
from src.holdings_explanation_ranges import draft
from src.holdings_hypothesis_ui import _monitor_revision
from src.holdings_portfolio_test_ui import _interval
from src.personal_research_list import _json
from src.reported_earnings import _adjacent_quarters


@dataclass(frozen=True)
class Reading:
    report: object
    revenue: Decimal
    margin: Decimal
    definitions: tuple

    @property
    def period(self):
        return self.report.period

    @property
    def summary(self):
        p = self.period
        return (f"{self.report.identity[0]} · {p.start} to {p.end} · 10-Q {p.accession} · "
                f"Accepted {self.report.accepted_at.isoformat()} · Sales USD {self.revenue:,f} · "
                f"Operating margin {self.margin:,.2f}%")

    @property
    def evidence(self):
        p = self.period
        return (self.summary, p.source_url, self.definitions, str(p.facts["operating_income"].value))


def _reading(company, row):
    _, report, _ = row
    if not report or report.identity != company.key:
        return
    p = report.period
    margin = _metrics((p,)).get("operating_income_ratio")
    if (not margin or p.form != "10-Q" or p.currency != "USD" or "revenue" in report.conflicts
            or p.facts["revenue"].definition[1] == "SalesRevenueGoodsNet"):
        return
    revenue = Decimal(str(p.facts["revenue"].value))
    income = Decimal(str(p.facts["operating_income"].value))
    return Reading(report, revenue, round(100 * income / revenue, 2), margin.definitions)


def series(company):
    """Only the unbroken run ending in the latest period. Never skip a disputed middle quarter."""
    result = []
    for row in reversed(company.reports):
        item = _reading(company, row)
        if not item:
            break
        if result and (item.definitions != result[-1].definitions
                       or not _adjacent_quarters(item.period, result[-1].period)
                       or item.report.accepted_at >= result[-1].report.accepted_at):
            break
        result.append(item)
    return tuple(reversed(result))


def matched(companies):
    columns = [series(c) for c in companies]
    rows = []
    for row in zip(*(reversed(column) for column in columns)):
        if len({(r.period.duration, r.definitions) for r in row}) != 1:
            break
        rows.append(row)
    return tuple(reversed(rows))


def opening(rows):
    items = [item for row in rows for item in row]
    signature = sha256(_json([item.evidence for item in items])).hexdigest()
    return signature, tuple(item.summary for item in items)


def _direction(rows):
    if len(rows) < 2:
        return "A second consecutive, comparable filing is needed to explain a change."
    company = rows[-1][0].report.identity[0]
    peer = rows[-1][1].report.identity[0] if len(rows[0]) == 2 else None
    spread = [row[0].margin - (row[1].margin if peer else 0) for row in rows]
    moves = [right-left for left, right in zip(spread, spread[1:])]
    repeat = len(moves) >= 2 and moves[-1] < 0 and moves[-2] < 0
    label = f"{company} minus {peer}" if peer else company
    lines = [f"{label} · Latest change {view.pct(moves[-1], unit=' pp')}"]
    if repeat:
        lines.append("The operating margin gap fell twice in succession." if peer else
                     "Operating margin fell twice in succession.")
    elif moves[-1] < 0:
        lines.append("One decline alone cannot establish a pattern.")
    if peer:
        own, other = (b.margin-a.margin for a, b in zip(rows[-2], rows[-1], strict=True))
        lines.append(f"{company} moved {view.pct(own, unit=' pp')} and {peer} moved {view.pct(other, unit=' pp')}.")
        if moves[-1] < 0:
            if own >= 0:
                lines.append(f"{peer} improved faster. {company} did not lose operating margin.")
            elif other > 0:
                lines.append(f"{company} weakened while {peer} improved.")
            else:
                lines.append(f"{company} lost more operating margin. {peer} did not improve.")
    return " ".join(lines)


def _show(st, rows, scope):
    names = [r.report.identity[0] for r in rows[-1]]
    fields = ["Fiscal quarter"]
    for name in names:
        fields.extend((f"{name} sales QoQ", f"{name} margin"))
    if len(names) == 2:
        fields.extend(("Sales growth gap", "Margin gap"))
    table = []
    for i, row in enumerate(rows):
        values = [f"{row[0].period.start} to {row[0].period.end}"]
        growth = []
        for j, item in enumerate(row):
            rate = round((item.revenue / rows[i-1][j].revenue - 1)*100, 2) if i else None
            growth.append(rate)
            values.extend((view.pct(rate), view.pct(item.margin, signed=False)))
        if len(row) == 2:
            values.extend((view.pct(growth[0]-growth[1], unit=" pp") if i else "—",
                           view.pct(row[0].margin-row[1].margin, unit=" pp")))
        table.append(values)
    st.html(view._wrap(view._table("Operating performance investigation", fields, table)))
    st.text(_direction(rows), width="stretch")
    st.caption("Changes use displayed precision. Gaps subtract the second company from the first. "
               "Seasonality can affect adjacent quarters. These figures cannot establish market share or cause.")
    with st.expander("Inspect the filings behind this comparison"):
        for row in reversed(rows):
            for item in row:
                st.text(item.summary, width="stretch")
                st.link_button(f"{item.report.identity[0]} · 10-Q · {item.period.end}", item.period.source_url,
                               key=_scope(scope, item.report.identity, item.period.accession))


def _future(st, rows, root, profile, context, scope):
    if not st.checkbox("Set a test for a future quarter", key=scope+"-future"):
        return
    try:
        plans, history, revision = journal.load_tests(root, profile, context["now"])
    except (OSError, ValueError, RecursionError):
        st.warning("The investigation history is unavailable. Your earlier tests are unchanged.")
        return
    event = st.text_input("My explanation for the change", key=scope+"-explain", max_chars=240).strip()
    alternative = st.text_input("Another possible explanation", key=scope+"-alternative", max_chars=240).strip()
    st.caption("Choose one future fiscal period reported directly in a 10-Q. Select a direction that would "
               "challenge your explanation. The comparison period must have been filed before you save.")
    start, end = _interval(st, "Test", context["now"], scope)
    links = []
    for i, item in enumerate(rows[-1]):
        key = item.report.identity
        test = st.selectbox(f"What would challenge my explanation for {key[0]}?", journal.CONDITIONS,
                            index=None, key=_scope(scope, key, start, end))
        if test and start and end:
            links.append(journal.Link(*key, "Company under review" if not i else "Comparison company",
                                      test, start.isoformat(), end.isoformat()))
    if not event or not alternative or len(links) != len(rows[-1]):
        return
    if event.casefold() == alternative.casefold():
        st.caption("Describe a distinct alternative to test.")
        return
    predictions = draft(st, rows[-1], links, scope)
    if predictions is None:
        return
    if history:
        from src.holdings_decision_memory import render_recall
        render_recall(st, plans, history, links, context, event, alternative, scope, predictions=predictions)
    due = st.date_input("Revisit this explanation on (ET)", value=None, min_value=end+timedelta(days=1),
                        key=_scope(scope, end, "due"))
    if not due:
        return
    cache = _monitor_revision(st)
    token = _scope(scope, event, alternative, links, due, revision, cache, predictions)
    approved = st.checkbox("I reviewed these filings, explanations and tests", key=token+"-confirmed")
    st.caption("Save a private copy of this comparison and the original tests. Revisit in Daily research. "
               "No reminders are sent.")
    if st.button("Save investigation", key=token+"-save", disabled=not approved) and approved:
        try:
            plan = journal.save_investigation(root, profile.revision, revision, event, alternative, tuple(links),
                                              due.isoformat(), opening(rows), context, cache, predictions=predictions)
        except (OSError, ValueError, RecursionError):
            st.warning("Could not confirm the save. Check for changed evidence, dates or a duplicate investigation.")
            return
        st.session_state["hp-portfolio-focus"] = profile.revision, journal.reference(plan), links[0].identity
        st.session_state["hp-investigation-saved"] = True
        st.rerun()


def investigate(st, companies, selected, root, profile, context):
    key = _scope("investigation", profile.revision, selected)
    options = [None, *(k for k in companies if k != selected)]
    other = st.selectbox("Compare performance with", options, key=key+"-against",
                         format_func=lambda k: k[0] if k else "Its own history")
    group = [companies[selected]] + ([companies[other]] if other else [])
    st.caption("Choose a company only if its economics make a useful comparison. Start with consecutive "
               "direct quarters. A missing period, a different definition or a year-end gap breaks the series.")
    rows = matched(group)
    if len(rows) < 2:
        st.caption("No comparable consecutive quarters ending with the latest reports. Check the fiscal dates, "
                   "definitions and filings. Each available company is shown separately.")
        for company in group:
            single = matched([company])
            if single:
                _show(st, single, _scope(key, company.key))
            else:
                st.text(f"{company.key[0]} · {company.issue or 'Missing direct sales or operating margin.'}")
        return
    scope = _scope(key, other, opening(rows))
    _show(st, rows, scope)
    _future(st, rows, root, profile, context, scope)
