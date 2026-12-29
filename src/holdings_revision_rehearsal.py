"""Recall a comparable decision without treating the later sales as known in today's draft."""
from dataclasses import dataclass
from fractions import Fraction

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_draft_benchmark import closer
from src.holdings_filing_impact import _percent
from src.holdings_forecast_offsets import _money

TITLE = "What would justify repeating last year’s change to remaining sales?"


@dataclass(frozen=True)
class Repeat:
    original: Fraction
    adjustment: Fraction
    gain: Fraction
    current: Fraction

    @property
    def revised(self):
        return self.current * (1 + self.adjustment)

    @property
    def hurdle(self):
        return closer(self.revised, self.current)


def alternatives(entry, case):
    """Hold this forecast window out of both remainders, so an earnings surprise cannot win by itself."""
    prior, learning = case.prior, case.learning
    if (not prior or not learning or prior.report != case.previous or prior.closing.filing != case.filing
            or len(case.filed) != prior.closing.reports.index(prior.report)
            or _utc_timestamp(learning.after) >= _utc_timestamp(case.saved)
            or any(q.accepted_at >= _utc_timestamp(entry.saved_at) for q in case.filed)):
        return {}
    left = Fraction(case.target) - sum(Fraction(q.figures[entry.basis]) for q in case.filed)
    results = {}
    for name, then, now in (("DCF mix", learning.mix, case.mix),
                            ("My estimate", learning.lock, Fraction(entry.usd))):
        opening = learning.unchanged(then)
        remaining = left-now
        if opening <= 0 or remaining <= 0:
            continue
        results[name] = Repeat(opening, learning.updated / opening - 1, learning.gain(then), remaining)
    return results


def render(st, entry, case, token):
    options = alternatives(entry, case)
    if not options:
        return
    history = case.learning
    rows = [(name, _money(r.original), _money(r.gain, True), _percent(r.adjustment), _money(r.current),
             _money(r.revised), r.hurdle) for name, r in options.items()]
    fields = ("Quarter assumption", "Prior remainder", "Prior error saved", "Prior change",
              "Current remainder", "If repeated", "Sales after this quarter to improve")
    st.html(view._wrap(view._table(TITLE, fields, rows)))
    st.caption(f"At the same point last year you revised remaining sales to {_money(history.updated)}. "
               f"Actual remaining sales were {_money(history.actual)}. {history.verdict}. Each row repeats the "
               "percentage adjustment from its own baseline. The hurdle excludes ties. The coming quarter itself "
               "is excluded from both forecasts. This comparison leaves your estimate and DCF unchanged.")
    if len(options) < 2:
        st.caption("A replay needs positive remaining sales in both starting forecasts.")
    with st.expander("Trace last year’s revision and the assumption to recheck"):
        prior = case.prior
        st.text(f"Before {history.before} · Target {_money(history.prior_target)}\n"
                f"After {history.after} · Target {_money(history.new_target)}\n"
                f"Earlier reported {_money(history.known)} · Quarter {_money(history.quarter)} · "
                f"Closing year {_money(history.annual)}", width="stretch")
        for q in prior.closing.reports:
            if q.accepted_at < prior.report.accepted_at:
                st.link_button("Earlier sales · "+q.period.end, q.period.source_url, key=token+"-history-"+q.period.end)
        if prior.entry.reason:
            st.text("My earlier assumption · "+prior.entry.reason, width="stretch")
        if prior.entry.alternative:
            st.text("Earlier alternative · "+prior.entry.alternative, width="stretch")
        if any(r.gain < 0 for r in options.values()):
            st.caption("Last year at least one unchanged forecast did better. Which new observation would justify "
                       "changing the rest of this year?")
        else:
            st.caption("What would show that the next sales difference lasts beyond this quarter?")
