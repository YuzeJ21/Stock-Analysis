"""Compare revision outcomes over the same fiscal windows, with a common information cutoff."""
from dataclasses import dataclass, replace

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_forecast_offsets import _money
from src.holdings_revision_learning import verdict
from src.holdings_scenarios import scenario_weight

OPEN = "Compare only the same later quarters across holdings"
TITLE = "Which changes stood up to the same filing window?"
EXPOSURE = "Shared direction and accuracy on matching periods"
HOLDS = "Outside this comparison"
BETTER = "Closer on both tests"
WORSE = "Worse on both tests"
MIXED = "Mixed or tied"


@dataclass(frozen=True)
class Result:
    trial: object

    @property
    def direction(self):
        t = self.trial
        if t.updated > max(t.mix, t.lock):
            return "Raised"
        if t.updated < min(t.mix, t.lock):
            return "Cut"
        return "Mixed or flat"

    @property
    def separate(self):
        rows = [self.trial.compare((pair,)) for pair in self.trial.later]
        return tuple(sum(row[i] for row in rows) for i in (3, 4))

    @property
    def status(self):
        gains = (*self.trial.result[3:5], *self.separate)
        return BETTER if min(gains) > 0 else WORSE if max(gains) < 0 else MIXED


def _dates(q, pair):
    return q.period.start, q.period.end, pair.prior.period.start, pair.prior.period.end


def windows(measured, members, cases, filed):
    """Use consecutive prefixes. No later quarter can replace a gap or set an earlier winner."""
    candidates, holds = {}, {}
    for key, stamp in members.items():
        trial = measured.get(key)
        if not trial:
            holds[key] = "No matched follow-up"
            continue
        case, item = cases[key], filed[key]
        if stamp and stamp >= min(_utc_timestamp(case.before.saved), _utc_timestamp(item.entry.saved_at)):
            holds[key] = "Business link came too late"
            continue
        base = (case.locked.annual_start, case.locked.filing["period_end"], item.entry.start, item.entry.end,
                item.result.prior.period.start, item.result.prior.period.end, item.entry.basis)
        for n in range(1, len(trial.later)+1):
            prefix = trial.later[:n]
            window = (base, tuple(_dates(q, p) for q, p in prefix))
            candidates.setdefault(window, {})[key] = replace(trial, later=prefix)
    groups = {}
    for window, trials in candidates.items():
        if len(trials) < 2:
            continue
        first = min(t.later[0][0].accepted_at for t in trials.values())
        # An issuer cannot join with an updated estimate that could have seen a peer's result.
        valid = {k: Result(t) for k, t in trials.items() if _utc_timestamp(cases[k].after.saved) < first}
        outside = {k: holds.get(k, "Different dates or basis" if k not in trials else "Revision after a peer result")
                   for k in members if k not in valid}
        groups[window] = valid, outside, first
    return groups


def _summary(st, results, values):
    rows = []
    for direction in ("Raised", "Cut", "Mixed or flat"):
        names = {k[0]: r.status for k, r in results.items() if r.direction == direction}
        if not names:
            continue
        cells = []
        for label in (BETTER, WORSE, MIXED):
            group = sorted(n for n, status in names.items() if status == label)
            weight = " · "+scenario_weight(stock_exposure(values, group)[1]) if group and values else ""
            cells.append((", ".join(group) or "—")+weight)
        rows.append((direction, *cells))
    st.html(view._wrap(view._table(EXPOSURE, ("Remaining sales", BETTER, WORSE, MIXED), rows)))
    st.caption("Raised or cut requires the revision to move beyond both original remainders. The accuracy tests "
               "use combined sales and the sum of individual quarterly misses against both baselines. With one "
               "quarter the two tests coincide. Weights use the full stock portfolio where available.")


def render(st, cases, filed, measured, sets, values, token):
    if len(measured) < 2 or not st.checkbox(OPEN, key=token+"-aligned"):
        return
    name = st.selectbox("Compare subsequent sales within", tuple(sets), index=len(sets)-1, key=token+"-subset")
    groups = windows(measured, sets[name], cases, filed)
    if not groups:
        st.caption("Need two eligible revisions with matching annual bases, original quarterly dates and sales tags.")
        return

    def label(window):
        base, periods = window
        return (f"{periods[0][0]} to {periods[-1][1]} · prior {periods[0][2]} to {periods[-1][3]} · "
                f"{base[-1]} · {len(groups[window][0])} holdings")

    order = sorted(groups, key=lambda w: (-len(groups[w][0]), -len(w[1]), w))
    window = st.selectbox("Consecutive follow-up periods", order, format_func=label, key=_scope(token, name, order))
    results, outside, cutoff = groups[window]
    if outside:
        st.html(view._wrap(view._table(HOLDS, ("Company", "Reason"), [(k[0], v) for k, v in outside.items()])))
    if len(results) < 2:
        st.caption("Fewer than two revisions were saved before the earliest follow-up filing in this group.")
        return
    st.caption(f"All included models were saved before the first subsequent result at {cutoff.isoformat()}. "
               "A company with more filings is evaluated only through the selected end. The first window covers "
               "the most eligible companies, then the most consecutive quarters.")
    rows = []
    for k, row in results.items():
        trial = row.trial
        _, actual, revised, _, _, total = trial.result
        rows.append((k[0], cases[k].after.saved, row.direction, _money(actual), _money(revised),
                     total, verdict(*row.separate), row.status))
    fields = ("Stock", "Revised UTC", "Remainder", "Filed", "Revised path", "Combined", "Separate", "Result")
    st.html(view._wrap(view._table(TITLE, fields, rows)))
    _summary(st, results, values)
