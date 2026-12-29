"""Test an immediate DCF revision against only the original quarters accepted afterward."""
from dataclasses import dataclass
from fractions import Fraction

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_dcf_progress import year_one
from src.holdings_filing_impact import _percent
from src.holdings_forecast_offsets import _money
from src.holdings_revision_learning import verdict
from src.holdings_scenarios import scenario_weight

OPEN = "Did later quarters support my first revision?"
TITLE = "Sales reported after the revision"
EXPOSURE = "Where are later reports challenging the revised path?"
DETAIL = "Check each later quarter separately"
STATES = ("Improved against both", "Worse against both", "Depends on baseline", "Tied against both", "Unscored")


@dataclass(frozen=True)
class Evidence:
    later: tuple
    previous: Fraction
    mix: Fraction
    lock: Fraction
    updated: Fraction

    def compare(self, pairs):
        share = sum(Fraction(p.previous) for _, p in pairs) / self.previous
        actual = sum(Fraction(p.current) for _, p in pairs)
        expected = self.updated * share
        error = abs(expected - actual)
        a = abs(self.mix*share-actual) - error
        b = abs(self.lock*share-actual) - error
        return share, actual, expected, a, b, verdict(a, b)

    @property
    def result(self):
        return self.compare(self.later)


def follow(case, item):
    basis = case.locked
    index = len(basis.earlier_reports)
    if not basis.next_acceptance or len(basis.matched) <= index+1:
        return
    prior, later = basis.matched[:index+1], basis.matched[index+1:]
    name = item.result.report.identity
    tag = item.entry.basis
    if (prior[-1][0] != item.result.report or prior[-1][1].prior != item.result.prior
            or later[0][0].accepted_at != basis.next_acceptance
            or not item.stamp < _utc_timestamp(case.after.saved) < basis.next_acceptance):
        return
    # Matched receipts already passed the contiguous date, original filing and same-tag checks.
    if any(q.identity != name or p.prior.identity != name or q.figures[tag] != p.current
           or p.previous != p.prior.figures[tag] or p.previous < 0 or p.current < 0
           or p.prior.accepted_at >= _utc_timestamp(case.before.saved) for q, p in basis.matched):
        return
    previous = basis.annual_sales - sum(Fraction(p.previous) for _, p in prior)
    if any(p.previous == 0 for _, p in later) or sum(Fraction(p.previous) for _, p in later) > previous:
        return
    actual = Fraction(item.result.actual)
    left = case.prior.target - basis.earlier_sales
    mix = left - (actual-case.prior.surprise)
    lock = left - Fraction(item.entry.usd)
    updated = Fraction(year_one(case.after)[1]) - basis.earlier_sales - actual
    if min(mix, lock, updated) < 0:
        return
    return Evidence(later, previous, mix, lock, updated)


def _exposures(st, sets, values, measured, filed, cases):
    def show(keys):
        if not keys:
            return "—"
        names = sorted(k[0] for k in keys)
        return ", ".join(names) + (" · " + scenario_weight(stock_exposure(values, names)[1]) if values else "")

    rows = []
    for name, members in sets.items():
        states = {label: [] for label in STATES}
        for key, stamp in members.items():
            trial = measured.get(key)
            if trial and stamp and stamp >= min(_utc_timestamp(filed[key].entry.saved_at),
                                                _utc_timestamp(cases[key].before.saved)):
                trial = None
            states[trial.result[-1] if trial else "Unscored"].append(key)
        rows.append((name, *(show(states[label]) for label in STATES)))
    st.html(view._wrap(view._table(EXPOSURE, ("Scope", *STATES), rows)))
    st.caption("Each company uses its own follow-up dates. Weights cover the whole current stock basket where "
               "available. A business link must predate both the lock and the pre-filing DCF. Holdings with no "
               "comparable follow-up stay unscored.")


def render(st, cases, filed, sets, values, token, *, direct=False):
    if not direct and not st.checkbox(OPEN, key=token+"-later"):
        return
    measured = {k: trial for k, case in cases.items() if (trial := follow(case, filed[k]))}
    if not measured:
        st.caption("Check the later quarters, their prior-year sales and the remaining sales in each forecast.")
        return
    rows = []
    for key, trial in measured.items():
        share, actual, expected, a, b, label = trial.result
        rows.append((key[0], trial.later[-1][0].period.end, _percent(share), _money(actual), _money(expected),
                     _money(a, True), _money(b, True), label))
    headers = ("Stock", "Through", "Prior remainder covered", "Reported", "Revised path",
               "Error saved vs mix", "Error saved vs lock", "Interim result")
    st.html(view._wrap(view._table(TITLE, headers, rows)))
    st.caption("Only new 10-Qs after the first revision count. Each path assigns the same last-year share of "
               "remaining sales to those quarters. Positive error saved means closer to their combined reported sales. "
               "Timing shifts can offset each other. The closing 10-K will determine full-year accuracy.")
    _exposures(st, sets, values, measured, filed, cases)
    from src.holdings_revision_cohorts import render as aligned
    aligned(st, cases, filed, measured, sets, values, token)
    key = st.selectbox("Check the follow-up filings", tuple(measured), format_func=lambda k: k[0], key=token+"-later-name")
    trial = measured[key]
    scope = _scope(token, key, trial)
    if direct:
        case, item = cases[key], filed[key]
        st.text(f"DCF before filing {case.before.saved} · Sales target {_money(case.prior.target)}\n"
                f"10-Q accepted {item.stamp.isoformat()} · Filed {_money(item.result.actual)} · "
                f"First revised target {_money(year_one(case.after)[1])}", width="stretch")
        with st.container(horizontal=True):
            st.link_button("Annual base · "+case.prior.filing["period_end"], case.prior.filing["source_url"],
                           key=scope+"-base")
            for q in (item.result.prior, *case.locked.earlier_reports, item.result.report):
                st.link_button("Original · "+q.period.end, q.period.source_url, key=scope+"-direct-"+q.period.end)
    st.text(f"{key[0]} · First revision {cases[key].after.saved}\n"
            f"Remaining sales · Last year {_money(trial.previous)} · Hold mix {_money(trial.mix)} · "
            f"Hold lock {_money(trial.lock)} · Revised {_money(trial.updated)}", width="stretch")
    rows = []
    for q, pair in trial.later:
        share, actual, expected, a, b, label = trial.compare(((q, pair),))
        rows.append((q.period.end, _money(pair.previous), _money(trial.mix*share), _money(trial.lock*share),
                     _money(expected), _money(actual), label))
        with st.container(horizontal=True):
            for receipt in (pair.prior, q):
                p = receipt.period
                st.link_button(key[0]+" · Original 10-Q · "+p.end, p.source_url, key=scope+p.end)
    st.html(view._wrap(view._table(DETAIL, ("End", "Prior sales", "Hold mix", "Hold lock", "Revised",
                                           "Reported", "Quarter alone"), rows)))
    if len(rows) > 1 and len({row[-1] for row in rows}) > 1:
        st.caption("The separate quarters disagree. Check whether sales shifted between periods before carrying "
                   "this revision into another estimate.")
    from src.holdings_revision_offsets import render as timing
    timing(st, filed[key], trial, scope)
