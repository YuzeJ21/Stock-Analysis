"""Open a staggered portfolio reporting window while the outstanding filings can still be checked."""
from dataclasses import dataclass

from src import holdings_expectations as forecasts
from src.holdings_business_history import _scope
from src.holdings_daily_session import Question
from src.holdings_reporting_window import Window, classify, closed_locks, readings, show
from src.holdings_staggered_results import waiting_inventory


@dataclass(frozen=True)
class Cue:
    period: tuple
    filed: tuple
    pending: tuple
    evidence: str
    receipt: str

    @property
    def title(self):
        return f"Compare staggered sales results · {self.period[1]}"

    @property
    def route(self):
        return {"hp-section": "Valuation", "hp-reporting-review": self}

    def reading(self):
        return Question.build(("sales-window", self.period), self.evidence, self.title,
                              f"Reported · {', '.join(self.filed)}. No 10-Q at the latest check · "
                              f"{', '.join(self.pending)}. Compare each with the model saved before lock.",
                              "Check the reporting window", holdings=self.filed+self.pending, **self.route)


def _cue(profile, period, results):
    groups = classify(dict.fromkeys(p.identity for p in profile.positions), results)
    filed = tuple(sorted(groups["My estimate"] + groups["Model mix"] + groups["Tied"]))
    pending = tuple(sorted(groups["Pending"]))
    if not filed or not pending:
        return
    # A refresh can invalidate navigation without giving the owner another reading assignment.
    facts = []
    for key, item in sorted(results.items()):
        if key[0] in filed:
            row = item.result
            details = (row.saved, row.original, row.actual, row.previous, row.prior.period.accession,
                       row.report.period.accession, row.report.accepted_at)
        elif key[0] in pending:
            row = item.pending
            details = row.saved, row.mix, row.target, row.previous.period.accession
        else:
            continue
        facts.append((key, item.entry, row.filing["accession"], details))
    return Cue(period, filed, pending, _scope(facts), _scope("daily-window", profile.revision, period, results))


def discover(profile, entries, versions, context, state):
    if not profile.confirmed or profile.unmatched:
        return ()
    locks = closed_locks(profile, entries, context["now"])
    by_period, latest = {}, {}
    for lock in locks:
        key = lock.ticker, lock.sec_cik
        if not versions.get(key) or key in context["incomplete"]:
            continue
        by_period.setdefault((lock.start, lock.end), set()).add(key)
        inventory = context["inventories"].get(key) or {}
        report = (inventory.get("latest") or {}).get("quarterly")
        if report and report.get("form") == "10-Q":
            latest[key] = report.get("period_end")
    cues = []
    for period, keys in sorted(by_period.items(), reverse=True):
        # Skip model replay unless separate holdings could supply both halves.
        if len(keys) < 2 or not any(latest.get(k) == period[1] for k in keys):
            continue
        if not any(waiting_inventory(Window(k, period[1]), context) for k in keys):
            continue
        cue = _cue(profile, period, readings(profile, locks, period, context, versions, state))
        if cue:
            cues.append(cue)
    return tuple(cues)


def render(st, target, profile, root, versions, context, summaries):
    from src.holdings_daily_revisions import Recheck, render as recheck
    from src.holdings_reporting_board import Report, target as from_board
    st.button("Return to Valuation", key="hp-exit-reporting", on_click=st.session_state.pop,
              args=("hp-reporting-review", None))
    try:
        entries, _ = forecasts.expectations(root)
        locks = closed_locks(profile, entries, context["now"])
        if isinstance(target, Recheck):
            return recheck(st, target, profile, locks, versions, context)
        if isinstance(target, Report) and target.open_quarter:
            from src.holdings_open_benchmark import render as review_open
            return review_open(st, profile, root, context, versions, entries, summaries, focus=target)
        results = readings(profile, locks, target.period, context, versions, st.session_state)
        focus = target.name if isinstance(target, Report) else None
        current = (from_board(profile, target.period, focus, results) if focus else _cue(profile, target.period, results))
        valid = profile.confirmed and not profile.unmatched and current == target
    except (ValueError, OSError, RecursionError):
        valid = False
    if not valid:
        st.warning("This reporting window changed. Reopen Daily Research or check the latest results in Valuation.")
        return
    st.subheader(target.title)
    show(st, profile, root, context, locks, summaries, target.period, results, versions, focus=focus)
