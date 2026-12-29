"""Reopen a challenged quarterly DCF revision without exposing forecasts in the reading list."""
from dataclasses import dataclass

from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_daily_session import Question
from src.holdings_filing_revisions import compare
from src.holdings_reporting_window import closed_locks, readings
from src.holdings_revision_evidence import follow, render as show
from src.holdings_shared_theses import _prices


@dataclass(frozen=True)
class Recheck:
    period: tuple
    names: tuple
    evidence: str
    receipt: str

    @property
    def title(self):
        return f"Recheck the sales revision · {self.period[1]}"

    @property
    def route(self):
        return {"hp-section": "Valuation", "hp-reporting-review": self}

    def reading(self):
        return Question.build(("quarterly-revision", self.period), self.evidence, self.title,
                              f"{', '.join(self.names)} · Later filings favor an earlier forecast or disagree "
                              "across quarters. Check the seasonal comparison before the year closes.",
                              "Check the later filings", holdings=self.names, **self.route)


def _review(profile, locks, period, versions, context, state):
    items = readings(profile, locks, period, context, versions, state)
    cases, evidence, pins = {}, [], []
    for key, item in sorted(items.items()):
        if not item.result or not item.operating or not item.operating.next_acceptance:
            continue
        try:
            case = compare(key, item, versions[key], context, state, profile.revision)
            path = follow(case, item)
        except (KeyError, ValueError, TypeError, AttributeError, IndexError, ArithmeticError, RecursionError):
            continue
        if not path:
            continue
        rows = [path.compare((pair,)) for pair in path.later]
        if min(path.result[3:5]) >= 0 and len({row[-1] for row in rows}) == 1:
            continue
        cases[key] = case
        # Cache refresh times expire the route but cannot create a second reading assignment.
        dates = tuple((q.period.accession, q.accepted_at, q.period.end, p.prior.period.accession,
                       p.previous, p.current) for q, p in case.locked.matched)
        evidence.append((key, item.entry, case.before.saved, case.after.saved, case.before.filing["accession"],
                         path.mix, path.lock, path.updated, path.previous, dates))
        pins.append((key, case.before.snapshot_sha256, case.after.snapshot_sha256, item))
    if not cases:
        return None, {}, {}
    names = tuple(k[0] for k in cases)
    cue = Recheck(period, names, _scope(evidence), _scope("recheck", profile.revision, pins))
    return cue, cases, {key: items[key] for key in cases}


def discover(profile, entries, versions, context, state):
    if not profile.confirmed or profile.unmatched:
        return ()
    locks = closed_locks(profile, entries, context["now"])
    periods = set()
    for entry in locks:
        key = entry.ticker, entry.sec_cik
        if key in context["incomplete"] or not versions.get(key):
            continue
        try:
            inv = context["inventories"][key]
            base = inv["latest"]["annual"]["period_end"]
            end = inv["latest"]["quarterly"]["period_end"]
            if not base < entry.start <= entry.end < end:
                continue
            receipts = {q["period_end"]: _utc_timestamp(q["accepted_at"]) for q in inv["periods"]["quarterly"]
                        if q["form"] == "10-Q" and entry.end <= q["period_end"] <= end}
            first, following = receipts[entry.end], receipts[min(d for d in receipts if d > entry.end)]
            if any(s["context"].get("scenario") and first < _utc_timestamp(s["saved_at"]) < following
                   for s in versions[key]):
                periods.add((entry.start, entry.end))
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    cues = []
    for period in sorted(periods, reverse=True):
        cue, _, _ = _review(profile, locks, period, versions, context, state)
        if cue:
            cues.append(cue)
    return tuple(cues)


def render(st, target, profile, locks, versions, context):
    cue, cases, items = _review(profile, locks, target.period, versions, context, st.session_state)
    if not profile.confirmed or profile.unmatched or cue != target:
        st.warning("This sales revision changed. Reopen Daily Research for the current comparison.")
        return
    st.subheader(cue.title)
    values, day = _prices(profile, context["checks"], context["now"])
    st.caption("Only challenged revisions appear here. " + (f"Current stock weights use the {day} close."
                                                          if values else "Stock weights unavailable."))
    show(st, cases, items, {"Challenged": dict.fromkeys(cases)}, values, cue.receipt, direct=True)
