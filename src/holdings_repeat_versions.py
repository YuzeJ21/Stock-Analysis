"""Hold the reported sales and prior-year mix fixed when comparing dated revisions to the model."""
from dataclasses import dataclass, replace
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal, localcontext
from fractions import Fraction

from src import holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_dcf_progress import progress_for_year, verified_dcf
from src.holdings_hurdle_store import anniversary
from src.holdings_remaining_sales import PartialYear
from src.holdings_repeat_evidence import totals
from src.holdings_repeat_next import ceiling
from src.holdings_repeat_scenario import replay

TITLE = "Did changing the model change the reading?"
_EARLY = "Before quarter end"
_LAG = "Before 10-Q"
_AFTER = "At or after 10-Q"


@dataclass(frozen=True)
class Revision:
    period: str
    saved: str
    target: Decimal
    quarter: Decimal
    lower: Decimal
    nearer: str
    score: str
    threshold: Decimal
    exposure: str


def _fit(period, target, starting, observed, base):
    if period != _EARLY:
        return "Unscored"
    prior = observed.result.pairs[0][1].previous
    actual = Fraction(observed.result.actual) * Fraction(base)
    old = abs(Fraction(starting) * Fraction(prior) - actual)
    new = abs(Fraction(target) * Fraction(prior) - actual)
    return "Closer" if new < old else "Farther" if new > old else "Same error"


def _revision(period, model, original, item, observed):
    # The trial must have room for sales already filed at the decision. A later model that
    # cannot cover the actual quarter is not a comparable replay.
    reports = original.quarters
    q, _ = observed.result.pairs[0]
    if not reports or reports[-1] != q:
        raise ValueError
    year = PartialYear(reports, original.filed, anniversary(_iso_date(model.annual.end), 1))
    result = replay(item, model, year)
    progress = progress_for_year(model, year)
    test = totals(progress, observed.result.pairs, result.revised)
    with localcontext() as ctx:
        ctx.prec = 64
        earlier = replace(year, reports=reports[:-1], filed=year.filed-test.actual)
        threshold = ceiling(replace(progress, year=earlier), result.revised, test.pairs[0][1].previous)
    at_lock = replace(observed.test, maximum=threshold)
    score = _fit(period, result.target, original.target, observed, progress.base)
    return Revision(period, model.saved, result.target, test.original, test.replay, test.closer, score,
                    threshold, at_lock.original[0])


def compare(key, observed, original, item, case, saves, context, state, revision):
    """Take the last eligible version per interval. Never give hindsight credit to later forecasts."""
    q, _ = observed.result.pairs[0]
    lock = _utc_timestamp(observed.test.entry.saved_at)
    end = datetime.combine(_iso_date(q.period.end), time.min, tzinfo=timezone.utc)
    now = context["now"]
    if not _utc_timestamp(case.saved) < lock < end <= q.accepted_at <= now:
        return (), ()
    tick = timedelta(microseconds=1)
    windows = ((_EARLY, lock+tick, end-tick), (_LAG, end, q.accepted_at-tick), (_AFTER, q.accepted_at, now))
    rows, missing = [], []
    for period, start, stop in windows:
        if not any(s.get("context", {}).get("scenario") and (stamp := _utc_timestamp(s.get("saved_at")))
                   and start <= stamp <= stop for s in saves):
            continue
        model, _ = verified_dcf(key, saves, context, state, revision, saved_through=stop)
        if (not model or model.filing != case.filing or not start <= _utc_timestamp(model.saved) <= stop):
            missing.append(period)
            continue
        try:
            rows.append(_revision(period, model, original, item, observed))
        except (ValueError, TypeError, ArithmeticError, KeyError, IndexError, AttributeError):
            missing.append(period)
    return tuple(rows), tuple(missing)


def render(st, cue, observed, original, item, case, saves, context, revision):
    lock = _utc_timestamp(observed.test.entry.saved_at)
    if not any(s.get("context", {}).get("scenario") and (stamp := _utc_timestamp(s.get("saved_at")))
               and lock < stamp <= context["now"] for s in saves):
        return
    if not st.checkbox("Compare later models with the one I had at lock", key=cue.receipt+"-versions"):
        return
    rows, missing = compare(cue.key, observed, original, item, case, saves, context, st.session_state, revision)
    for label in missing:
        st.caption(f"{label} · Cannot verify a comparable model on the same annual filing for this interval.")
    if not rows:
        return
    at_lock = Revision("At lock", case.saved, original.target, observed.result.original, observed.result.replay,
                       observed.result.closer, "Baseline", observed.test.maximum, observed.test.original[0])
    cells = [(r.period, r.saved, view.money(r.target), view.money(r.quarter), view.money(r.lower),
              r.nearer, view.exact_usd(r.threshold), r.exposure, r.score) for r in (at_lock, *rows)]
    fields = ("Version", "Saved UTC", "Annual target", "Quarter mix", "Lower path", "Nearer", "Lower up to",
              "Rule with original ranges", "Error vs lock")
    st.html(view._wrap(view._table(TITLE, fields, cells)))
    st.caption(f"Reported sales stay at {view.exact_usd(observed.result.actual)}. Each row uses the last verified "
               "model in that window, the same year-ago quarterly share and the same prior sales error. "
               "The rule comparison keeps the ranges available at lock. Only a revision after lock and before "
               "the quarter-end date in UTC is scored on absolute error in modeled quarterly sales. "
               "Changes from quarter end onward are shown for context. Your locked estimate stays unchanged.")
