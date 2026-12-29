"""Compare a pair's original disproof test with the same company's later forecast rules."""
from dataclasses import dataclass
from decimal import Decimal

from src import holdings_expectations as forecasts, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_business_question import compare_reports
from src.holdings_fundamentals import quarter_sources
from src.holdings_gap_evidence import readings
from src.holdings_thesis_filings import filing_prediction
from src.holdings_thesis_preview import WarningTest, ranges, warning_baseline


@dataclass(frozen=True)
class Comparison:
    entry: forecasts.Expectation
    test: WarningTest
    first: object
    result: object

    @property
    def quiet(self):
        return tuple(p.label() for p in ranges(self.entry, self.test) if p.fit == ("Warning", "Quiet"))

    def outcome(self, amount):
        triggers = self.test.triggers(amount)
        rule = self.entry.test_result(amount)
        if triggers and rule is False:
            return "Warning missed by rule"
        return ("Warning" if triggers else "No warning") + " · " + {True: "Flagged", False: "Quiet",
                                                                   None: "No rule"}[rule]


def comparisons(link, note, watchlist, entries, now):
    key = link.identity
    if link.ticker not in (note.left, note.right) or key not in watchlist:
        return
    candidates = [e for e in entries if (e.ticker, e.sec_cik) == key and
                  _utc_timestamp(note.saved_at) < _utc_timestamp(e.saved_at) <= now]
    if not candidates:
        return
    first = readings(link, note, watchlist, now)[1][0]
    if not first:
        return
    fact = first.facts[0]
    if fact.subject not in ("net income", "revenue", "net sales"):
        return
    basis = "NetIncomeLoss" if fact.subject == "net income" else fact.basis
    issuer, _, load = watchlist[key]
    record = load()
    inv = record.inventory
    source = quarter_sources({key: record.saves[0]}, {key: record.saves})[key]
    prediction = filing_prediction(link.test)
    initial = first.reports[-1]
    for e in candidates:
        locked = _utc_timestamp(e.saved_at)
        if e.basis != basis or initial.accepted_at >= locked or initial.period.end >= e.start:
            continue
        pair = warning_baseline(issuer, e, source, inv, now, prediction)
        if not pair:
            continue
        prior, details = pair
        test = WarningTest(note.hypothesis, link, *details)
        current, _ = forecasts._direct_quarter(issuer, source, inv, now, e.end)
        result = None
        if current and current.matches(e) and current.accepted_at > locked and basis not in current.conflicts:
            parsed = (((fact.subject, fact.up),), prediction[2])
            answer = compare_reports(key, parsed, inv, prior, current, require_latest=False)
            if not answer.issue and answer.facts[0].basis == fact.basis:
                result = current
        yield Comparison(e, test, first, result)


def detail(st, case, token):
    e, test, reported = case.entry, case.test, case.result
    point = Decimal(e.usd)
    st.text(f"{e.ticker} · {test.condition.test}\n"
            f"{forecasts._BASES[e.basis]} · {e.start} to {e.end} · Compared with {view.exact_usd(test.before)}\n"
            f"Point · {view.exact_usd(point)} · {case.outcome(point)}\n{e.test_label() or 'No dollar rule'}",
            width="stretch")
    st.link_button(f"{e.ticker} · Check baseline {test.start} to {test.end}", test.source,
                   key=_scope(token, "baseline"))
    actual = reported.figures[e.basis] if reported else None
    fields = ("Possible USD", "Pair test", "Dollar rule", "My point")
    if reported:
        fields += ("Reported",)
    rows = []
    for part in ranges(e, test):
        row = (part.label(), *part.fit, "Yes" if part.touches(point, point) else "—")
        if reported:
            row += ("Yes" if part.touches(actual, actual) else "—",)
        rows.append(row)
    st.html(view._wrap(view._table("Where could my rule miss the pair warning?", fields, rows)))
    if case.quiet:
        st.text("Warning without a dollar flag · " + " or ".join(case.quiet), width="stretch")
    if reported:
        st.text(f"Filed · {view.exact_usd(actual)} · {case.outcome(actual)}\n"
                f"{e.range_result(actual)} · Accepted {reported.accepted_at.isoformat()}", width="stretch")
        st.link_button(f"{e.ticker} · Verify result {e.end}", reported.period.source_url,
                       key=_scope(token, "reported"))
    st.caption("Brackets include the endpoint. Parentheses exclude it. Only this company's point or range is "
               "tested. A single company's result cannot establish a shared cause or show what influenced an estimate.")


def history(st, root, group, note, watchlist, now, token):
    try:
        entries, _ = forecasts.expectations(root)
    except (OSError, ValueError, RecursionError):
        st.caption("Unable to verify subsequent estimates.")
        return
    cases = [c for link in group.links for c in comparisons(link, note, watchlist, entries, now)]
    if not cases:
        return
    cases.sort(key=lambda c: c.entry.saved_at, reverse=True)
    fields = ("Company", "Quarter end", "Measure", "Locked UTC", "Possible quiet warning (USD)", "Filed result")
    rows = []
    for c in cases:
        e = c.entry
        gap = " or ".join(c.quiet) or ("None" if e.review_when else "No rule")
        result = c.outcome(c.result.figures[e.basis]) if c.result else "Unverified"
        rows.append((e.ticker, e.end, forecasts._BASES[e.basis], e.saved_at, gap, result))
    st.html(view._wrap(view._table("Did my later estimates cover the original warning?", fields, rows)))
    st.caption("Includes estimates locked after the first later 10-Q for that company. Each comparison uses the "
               "same measure and that forecast's own baseline public before lock. Unverified results remain open.")
    index = st.selectbox("Trace a subsequent forecast", range(len(cases)), key=_scope(token, rows),
                         format_func=lambda i: " · ".join(rows[i][:3]))
    detail(st, cases[index], _scope(token, rows, index))
