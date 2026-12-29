"""Distinguish a better two-quarter total from smaller individual forecasting errors."""
from dataclasses import dataclass
from fractions import Fraction
from math import floor

from src import holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_forecast_offsets import _money
from src.holdings_shared_theses import ask_about_results

TITLE = "Did the revision reduce individual misses or offset them?"
ASK = "Challenge my locked explanation with the later filings"


@dataclass(frozen=True)
class Timing:
    actual: tuple[Fraction, Fraction]
    original: tuple[Fraction, Fraction]
    revised: tuple[Fraction, Fraction]

    def gain(self, shift=0):
        first, second = self.actual

        def error(path):
            return abs(first+shift-path[0]) + abs(second-shift-path[1])

        return error(self.original)-error(self.revised)

    @property
    def combined(self):
        return abs(sum(self.actual)-sum(self.original)) - abs(sum(self.actual)-sum(self.revised))

    @property
    def offset(self):
        return self.combined - self.gain()

    def crossings(self):
        """Nearest whole-cent shift in either direction to a strict opposite winner, or to break a tie."""
        a, b = self.actual
        cuts = {-a, b, Fraction()}
        for left, right in (self.original, self.revised):
            cuts.update(x for x in (left-a, b-right) if -a <= x <= b)
        # Each absolute error is affine between its zeroes. On each segment the difference
        # can switch sign only once. Check adjacent cents, even beside a flat tied interval.
        points = sorted(cuts)
        for left, right in zip(points, points[1:]):
            start, end = self.gain(left), self.gain(right)
            if start*end < 0:
                cuts.add(left+(right-left)*start/(start-end))
        neighbors = {Fraction(floor(x*100)+i, 100) for x in cuts for i in (-1, 0, 1)}
        now = self.gain()
        valid = [x for x in neighbors if x and -a <= x <= b and self.gain(x)
                 and (not now or now*self.gain(x) < 0)]
        return (min((x for x in valid if x > 0), default=None),
                max((x for x in valid if x < 0), default=None))


def timing(trial):
    if len(trial.later) != 2:
        return {}
    actual = tuple(Fraction(p.current) for _, p in trial.later)
    shares = tuple(Fraction(p.previous)/trial.previous for _, p in trial.later)
    revised = tuple(x*trial.updated for x in shares)
    return {name: Timing(actual, tuple(x*rest for x in shares), revised)
            for name, rest in (("Hold mix", trial.mix), ("Hold lock", trial.lock))}


def _ask(st, item, trial, scope):
    if not st.checkbox(ASK, key=scope+"-reason"):
        return
    entry = item.entry
    observations, labels = {}, {}
    for code, (report, pair) in zip("AB", trial.later):
        day = report.accepted_at.date()
        line = (f"Reported sales for the quarter ended {report.period.end} were {view.exact_usd(pair.current)}. "
                f"Sales for the quarter ended {pair.prior.period.end} were {view.exact_usd(pair.previous)}.")
        observations[code] = day, line, ""
        labels[code] = "sales through "+report.period.end
        st.text(f"{code} · Accepted {day} UTC · {line}", width="stretch")
    st.caption(f"Starting explanations come from the forecast locked {entry.saved_at}, where available. "
               "Review the two boxes first. Only their text and the dated observations above go to this Mac’s "
               "on-device model when you ask. It may choose a question or abstain. It cannot change the calculations.")
    drafts = tuple(text if text and len(text) <= 400 else "" for text in (entry.reason, entry.alternative))
    ask_about_results(st, _scope(scope, drafts), observations, labels, "What I expected when I locked the forecast",
                      "Ask this Mac about later sales", "hp-revision-timing-challenge", drafts=drafts)


def render(st, item, trial, scope):
    results = timing(trial)
    if results:
        rows, caution = [], []
        for name, row in results.items():
            earlier, later = row.crossings()
            rows.append((name, _money(row.gain(), True), _money(row.offset, True), _money(row.combined, True),
                         _money(earlier) if earlier else "—", _money(-later) if later else "—"))
            if row.combined > 0 and row.gain() <= 0:
                caution.append(name)
        first, last = (q.period.end for q, _ in trial.later)
        fields = ("Against", "Quarterly error saved", "Extra cancellation", "Combined error saved",
                  "Shift to "+first, "Shift to "+last)
        st.html(view._wrap(view._table(TITLE, fields, rows)))
        if caution:
            st.caption("Only the combined forecast improved against " + " and ".join(caution) +
                       ". Offsetting misses account for that gain.")
        st.caption("Quarterly error saved compares the sums of absolute misses. Add extra cancellation to reach "
                   "the combined gain before rounding. Each shift is the smallest hypothetical whole-cent transfer "
                   "between quarters that would reverse the quarterly winner or break a tie. A dash means no such "
                   "transfer. Totals stay fixed. This sensitivity cannot establish that sales actually moved.")
    _ask(st, item, trial, scope)
