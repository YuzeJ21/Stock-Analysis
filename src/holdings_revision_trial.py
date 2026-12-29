"""Test a revision habit on later filings without using the target result to choose the habit."""
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal

from src import holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_expectations import Expectation, ReportedQuarter
from src.holdings_first_estimates import FirstEstimate, RevisionReplay, _same
from src.holdings_forecast_rehearsal import _original
from src.holdings_measure_guidance import similar_quarter_length
from src.holdings_shared_theses import ask_about_results

_OPTIONS = ("First", "Half", "Final")


@dataclass(frozen=True)
class Revision:
    first: FirstEstimate
    lock: Expectation
    report: ReportedQuarter

    @property
    def amounts(self):
        return RevisionReplay(Decimal(self.first.usd), Decimal(self.lock.usd), self.report.figures[self.lock.basis])

    @property
    def observation(self):
        case = self.amounts
        return (f"{self.lock.basis} · {self.lock.start} to {self.lock.end} · "
                f"First {view.exact_usd(case.first)} · Half {view.exact_usd(case.half)} · "
                f"Final {view.exact_usd(case.final)} · Filed {view.exact_usd(case.reported)} · "
                f"Closest by absolute error · {case.closest}")


def _eligible(cases, inventories):
    for first, lock, report, _, match, _ in cases:
        if not lock or not match or not _same(first, lock) or not report:
            continue
        inv = inventories.get((lock.ticker, lock.sec_cik))
        if (inv and _original(report, lock, inv) and report.matches(lock)
                and _utc_timestamp(first.saved_at) < _utc_timestamp(lock.saved_at) < report.accepted_at
                and Decimal(first.usd) != Decimal(lock.usd)):
            yield Revision(first, lock, report)


def _cohort(entry):
    before = _utc_timestamp(entry.saved_at).date() < _iso_date(entry.start)
    return entry.ticker, entry.sec_cik, entry.basis, before


def earlier(target, revisions):
    """Inspect only periods known at the final save. Use each original filing at most once."""
    cutoff = _utc_timestamp(target.saved_at)
    start, end = _iso_date(target.start), _iso_date(target.end)
    history = [r for r in revisions if r.lock.end < target.start and r.report.accepted_at < cutoff
               and _cohort(r.lock) == _cohort(target) and similar_quarter_length(r.lock, start, end)]
    history.sort(key=lambda r: r.lock.end, reverse=True)
    unique, boundary = [], target.start
    for row in history:
        if row.lock.end < boundary:
            unique.append(row)
            boundary = row.lock.start
            if len(unique) == 4:
                break
    return tuple(unique)


def pick(history):
    if len(history) < 2:
        return "Too little history"
    votes = Counter(r.amounts.closest for r in history)
    leaders = [option for option in _OPTIONS if votes[option] == max(votes[x] for x in _OPTIONS)]
    if len(leaders) != 1:
        return "No unique leader"
    return leaders[0] if votes[leaders[0]] >= 2 else "Fewer than two wins"


@dataclass(frozen=True)
class Trial:
    target: Revision
    history: tuple[Revision, ...]

    @property
    def choice(self):
        return pick(self.history)

    @property
    def estimate(self):
        case = self.target.amounts
        return (case.first, case.half, case.final)[_OPTIONS.index(self.choice)]

    @property
    def score(self):
        if self.choice not in _OPTIONS:
            return "Unscored"
        if self.choice == "Final":
            return "Same forecast"
        case = self.target.amounts
        gap = case.errors[2] - abs(self.estimate - case.reported)
        return "Closer" if gap > 0 else "Farther" if gap < 0 else "Tied"


def _trace(st, trial):
    target, history = trial.target, trial.history
    lock = target.lock
    token = _scope("revision-choice", trial)
    st.text(f"First save · {target.first.saved_at} · {view.exact_usd(target.amounts.first)}\n"
            f"Final save · {lock.saved_at} · {view.exact_usd(target.amounts.final)}", width="stretch")
    passages, labels = {}, {}
    for code, row in zip("ABCD", history):
        day = row.report.accepted_at
        passages[code] = day.date(), row.observation, ""
        labels[code] = row.lock.end
        st.text(f"{code} · Accepted {day.isoformat()}\n{row.observation}", width="stretch")
        st.link_button(f"Earlier 10-Q · {row.lock.end}", row.report.period.source_url, key=token+code)
    if history and st.checkbox("Question my revision using earlier results only", key=token+"-challenge"):
        st.caption("Only the two explanations below and the lettered earlier observations with dates go to "
                   "Apple’s on-device model on request. Edit the text first to omit private details. The later "
                   "result stays outside the packet. The model can select a question or abstain.")
        ask_about_results(st, token, passages, labels, "Explanation at my final save",
                          "Ask this Mac about my earlier revisions", "hp-revision-trial-question",
                          drafts=(lock.reason, lock.alternative))
    if trial.choice in _OPTIONS:
        a = target.amounts
        st.text(f"{trial.choice} · {view.exact_usd(trial.estimate)} · Filed {view.exact_usd(a.reported)}\n"
                f"Absolute error · Replay {view.exact_usd(abs(trial.estimate-a.reported))} · "
                f"Final {view.exact_usd(a.errors[2])} · First {view.exact_usd(a.errors[0])}", width="stretch")
        st.link_button(f"Later 10-Q · {lock.end}", target.report.period.source_url, key=token+"-later")


def render(st, cases, inventories, labels):
    revisions = tuple(_eligible(cases, inventories))
    if len(revisions) < 2 or not st.checkbox("Would earlier revision habits have helped later?",
                                            key="hp-revision-trial"):
        return
    trials = [Trial(row, earlier(row.lock, revisions)) for row in revisions]
    counts = Counter(t.score for t in trials)
    unchanged = sum(1 for first, lock, _, _, match, _ in cases if match and Decimal(first.usd) == Decimal(lock.usd))
    st.caption("For each later lock, use up to four earlier changed forecasts for the same company, measure and "
               "timing (before or during the quarter). Comparable quarters must be separate and their original "
               "10-Qs public before that lock. First, halfway and final earn one win when uniquely closest. "
               "The replay requires a unique leader with at least two wins. The later result only scores it.")
    st.text(f"Compared with final · {counts['Closer']} closer · {counts['Farther']} farther · "
            f"{counts['Tied']} tied · {counts['Same forecast']} same forecast\n"
            f"{counts['Unscored']} without a clear earlier pattern · {unchanged} unchanged · "
            f"{len(cases)-len(revisions)-unchanged} without a verified pair", width="stretch")
    rows = []
    for t in trials:
        entry, case = t.target.lock, t.target.amounts
        amount = view.exact_usd(t.estimate) if t.choice in _OPTIONS else "—"
        rows.append((entry.ticker, labels[entry.basis], entry.end, len(t.history), t.choice, amount,
                     view.exact_usd(case.reported), t.score))
    fields = ("Holding", "Measure", "Later end", "Earlier pairs", "Earlier pattern", "Replay", "Filed", "vs final")
    st.html(view._wrap(view._table("Revision habits on later filings", fields, rows)))
    st.caption("A historical exercise. Small samples and changing conditions can produce misleading patterns. "
               "The dates show when filings became public, not when you saw them.")
    chosen = st.selectbox("Trace a revision habit", range(len(trials)), key=_scope("trial-list", trials),
                          format_func=lambda i: " · ".join(rows[i][:3]))
    _trace(st, trials[chosen])
