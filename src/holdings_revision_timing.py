"""Separate the chronology of new filings from any claim about why an owner revised an estimate."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal, localcontext

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_expectations import Expectation, MatchedEstimate, ReportedQuarter
from src.holdings_first_estimates import FirstEstimate, RevisionReplay, _same
from src.reported_earnings import _adjacent_quarters


@dataclass(frozen=True)
class Reaction:
    first: FirstEstimate
    lock: Expectation
    previous: Expectation
    release: ReportedQuarter
    result: ReportedQuarter | None
    match: MatchedEstimate | None

    @property
    def surprise(self):
        return self.release.figures[self.previous.basis] - Decimal(self.previous.usd)

    @property
    def revision(self):
        return Decimal(self.lock.usd) - Decimal(self.first.usd)

    @property
    def direction(self):
        if self.revision == 0:
            return "Unchanged"
        if self.surprise == 0:
            return "Prior exact"
        return "With surprise" if (self.revision > 0) == (self.surprise > 0) else "Against surprise"

    @property
    def boundary(self):
        with localcontext() as precision:
            precision.prec = 60
            return (Decimal(self.lock.usd) + Decimal(self.first.usd)) / 2

    @property
    def score(self):
        if not self.match:
            return "Unscored"
        change = self.match.error_saved(Decimal(self.first.usd))
        return "Closer" if change > 0 else "Farther" if change < 0 else "Tied"


def reactions(cases, details, current, cutoff):
    by_period = defaultdict(list)
    for entry, _, _, quarter in details:
        if quarter:
            by_period[entry.ticker, entry.sec_cik, entry.basis].append((entry, quarter))
    for first, lock, result, _, match, _ in cases:
        key = first.ticker, first.sec_cik
        if not lock or not _same(first, lock) or not current(key):
            continue
        prior = [(entry, report) for entry, report in by_period[(*key, first.basis)]
                 if report.matches(entry) and entry.basis not in report.conflicts
                 and _adjacent_quarters(entry, lock)
                 and _utc_timestamp(entry.saved_at) < _utc_timestamp(first.saved_at)
                 < report.accepted_at < _utc_timestamp(lock.saved_at) <= cutoff]
        if len(prior) == 1:
            yield Reaction(first, lock, *prior[0], result if match else None, match)


def _trace(st, row, token):
    entry, report = row.previous, row.release
    st.text(f"{entry.ticker} · {entry.basis} · Earlier forecast for {entry.end}\n"
            f"Locked {entry.saved_at} · {view.exact_usd(Decimal(entry.usd))}\n"
            f"First estimate for {row.first.end} · {row.first.saved_at} · "
            f"{view.exact_usd(Decimal(row.first.usd))} · {row.first.reason}\n"
            f"Earlier 10-Q accepted {report.accepted_at.isoformat()} · "
            f"{view.exact_usd(report.figures[entry.basis])} · Surprise {view.exact_usd(row.surprise, signed=True)}\n"
            f"Final lock · {row.lock.saved_at} · {view.exact_usd(Decimal(row.lock.usd))} · {row.lock.reason}",
            width="stretch")
    st.link_button(f"Earlier result · {entry.end}", report.period.source_url, key=token+"-earlier")
    if row.revision:
        side = "above" if row.revision > 0 else "below"
        st.caption(f"The final amount is closer only for results {side} {view.exact_usd(row.boundary)}. "
                   "Equality ties the two estimates.")
    if row.match:
        replay = RevisionReplay(Decimal(row.first.usd), row.match.target, row.match.reported)
        st.text(f"Later 10-Q · {view.exact_usd(row.match.reported)} · {row.score} · {replay.direction}\n"
                f"Absolute error · {view.exact_usd(replay.errors[0])} to {view.exact_usd(replay.errors[2])}",
                width="stretch")
        st.link_button(f"Later result · {row.lock.end}", row.result.period.source_url, key=token+"-later")
    else:
        st.caption("The later result is unscored until a current, matching direct 10-Q verifies.")


def render(st, cases, details, current, cutoff, labels):
    rows = tuple(reactions(cases, details, current, cutoff))
    if not rows or not st.checkbox("Did following the prior quarter’s surprise help?", key="hp-revision-timing"):
        return
    st.caption("The prior quarter’s 10-Q arrived between your first and final saves. A surprise is the filed "
               "amount minus your earlier lock. This records direction and timing. It cannot show what you "
               "read or what caused a revision. Each comparison uses the same company and US GAAP definition.")
    grouped = defaultdict(Counter)
    for row in rows:
        counts = grouped[row.lock.basis, row.direction]
        counts[row.score] += 1
        counts["Total"] += 1
    fields = ("Measure", "Revision", "Pairs", "Closer", "Farther", "Tied", "Unscored")
    summary = [(labels[basis], direction, c["Total"], c["Closer"], c["Farther"], c["Tied"], c["Unscored"])
               for (basis, direction), c in grouped.items()]
    st.html(view._wrap(view._table("Revisions after a prior quarter surprise", fields, summary)))
    fields = ("Holding", "Measure", "Prior end", "Surprise", "Forecast end", "Change", "Direction", "Error")
    cases = [(r.first.ticker, labels[r.first.basis], r.previous.end, view.exact_usd(r.surprise, signed=True),
              r.lock.end, view.exact_usd(r.revision, signed=True), r.direction, r.score) for r in rows]
    st.html(view._wrap(view._table("Filing and revision history", fields, cases)))
    token = _scope("reaction", rows)
    chosen = st.selectbox("Trace a revision around an earlier filing", range(len(rows)), key=token,
                          format_func=lambda i: " · ".join((cases[i][0], cases[i][1], cases[i][4])))
    _trace(st, rows[chosen], _scope(token, chosen))
