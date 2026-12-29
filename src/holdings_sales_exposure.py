"""Test whether a quarterly sales shock could cross a valuation threshold without a review."""
from dataclasses import dataclass
from fractions import Fraction
from itertools import pairwise
from math import ceil, floor

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_estimate_benchmark import _amount
from src.holdings_expectations import Expectation
from src.holdings_filing_impact import _percent
from src.holdings_forecast_offsets import _money
from src.holdings_scenarios import scenario_weight

OPEN = "Could a sales miss cut modeled value without triggering review?"
TITLE = "Review coverage at the selected sales cut"
RANGES = "Sales cuts that leave a material decline without a trigger"
LIMIT = "Modeled enterprise value decline (%)"
CUT = "Cut to each unreported estimate (%)"
PERSIST = "Share of the sales change that persists after year one (%)"
GRID = 10000


@dataclass(frozen=True)
class Path:
    entry: Expectation
    mix: Fraction
    target: Fraction
    first: Fraction
    saved: str
    actual: Fraction | None = None

    def factor(self, persistence):
        return (self.first + (1-self.first)*persistence) / self.target

    def outcome(self, cut, persistence, decline):
        amount = self.actual if self.actual is not None else Fraction(self.entry.usd)*(1-Fraction(cut, GRID))
        effect = (amount-self.mix)*self.factor(persistence)
        rule = {True: "Triggered", False: "Quiet", None: "No rule"}[self.entry.test_result(amount)]
        return amount, effect, rule, effect <= -decline

    def uncovered(self, persistence, decline):
        """Inclusive 1 bp steps. A larger cut can activate a Below rule and remove a name."""
        point = Fraction(self.entry.usd)
        if self.actual is not None or not point:
            _, _, rule, hit = self.outcome(0, persistence, decline)
            return (0, GRID) if hit and rule != "Triggered" else None
        low, high = Fraction(0), self.mix - decline/self.factor(persistence)
        if self.entry.review_when == "Below":
            low = Fraction(self.entry.review_usd)
        if self.entry.review_when == "Above":
            high = min(high, Fraction(self.entry.review_usd))
        start = max(0, ceil(GRID*(1-high/point)))
        end = min(GRID, floor(GRID*(1-low/point)))
        if start <= end:
            return start, end


def paths(members, calls, reporting):
    if reporting is not None:
        from src.holdings_reporting_window import classify
        unknown = classify(members, reporting)["Unscored"]
    result = {}
    for key, stamp in members.items():
        if reporting is not None:
            if key[0] in unknown:
                continue
            row = reporting[key]
            if row.result:
                base = row.operating
                if base:
                    result[key[0]] = Path(row.entry, row.result.original, base.target, base.first_cash/base.enterprise,
                                          base.saved, Fraction(row.result.actual))
                continue
            entry, case = row.entry, row.pending
        else:
            call = calls.get(key)
            if not call or (stamp and stamp >= _utc_timestamp(call.entry.saved_at)):
                continue
            entry, case = call.entry, call.case
        if case.first_share and 0 < case.mix < case.target:
            result[key[0]] = Path(entry, case.mix, Fraction(case.target), case.first_share, case.saved)
    return result


def sweep(intervals):
    edges = {0, GRID+1}
    for bounds in intervals.values():
        if bounds:
            edges.update((bounds[0], bounds[1]+1))
    for start, stop in pairwise(sorted(edges)):
        names = sorted(name for name, span in intervals.items() if span and span[0] <= start <= span[1])
        yield start, stop-1, names


def _span(start, end):
    if start == end:
        return f"{start/100:.2f}%"
    return f"{start/100:.2f}% to {end/100:.2f}%"


def render(st, sets, values, token, *, calls=None, reporting=None):
    if not st.checkbox(OPEN, key=token+"-ev-coverage"):
        return
    scope = _scope(token, sets)
    name = st.selectbox("Review rule scope", tuple(sets), key=scope+"-group") if len(sets) > 1 else next(iter(sets))
    members = sets[name]
    cases = paths(members, calls, reporting)
    missing = sorted(k[0] for k in members if k[0] not in cases)

    def describe(names):
        if not names:
            return "—"
        weight = " · "+scenario_weight(stock_exposure(values, names)[1]) if values else ""
        return ", ".join(sorted(names))+weight

    if missing:
        st.caption("Unmeasured · "+describe(missing)+". Check filing timing, business links, the pre-lock model "
                   "and positive cash flows. Missing holdings stay outside the measured results.")
    if not cases:
        return
    scope = _scope(scope, name, cases)
    pending = any(c.actual is None for c in cases.values())
    st.caption("Filed sales stay fixed. The same percentage cut applies to each unreported locked estimate. "
               "Compare sales with the quarterly mix in each original DCF. Hold margins, growth rates and discount "
               "rates fixed. Only the selected fraction of the year-one sales difference affects later cash flows "
               "and terminal value. These inputs are hypothetical and do not change your saved records.")
    columns = st.columns(3 if pending else 2)
    threshold = columns[0].number_input(LIMIT, 0.01, 99.99, 1.0, .25, key=scope+"-limit")
    decline = Fraction(round(100*threshold), GRID)
    persistence = Fraction(columns[1].slider(PERSIST, 0, 100, 50, key=scope+"-lasting"), 100)
    cut = (round(100*columns[2].number_input(CUT, 0.0, 100.0, 10.0, 1.0, key=scope+"-cut")) if pending else 0)
    rows, spans, quiet, absent = [], {}, [], []
    for ticker, case in cases.items():
        sales, effect, rule, hit = case.outcome(cut, persistence, decline)
        if hit and rule == "Quiet":
            quiet.append(ticker)
        if hit and rule == "No rule":
            absent.append(ticker)
        spans[ticker] = case.uncovered(persistence, decline)
        rows.append((ticker, "Filed" if case.actual is not None else "Scenario", _money(case.mix),
                     view.exact_usd(_amount(sales)),
                     _percent(effect), "Met" if hit else "Below", rule))
    headers = ("Stock", "Sales basis", "DCF mix", "Sales", "EV change", "Decline threshold", "Review rule")
    st.html(view._wrap(view._table(TITLE, headers, rows)))
    st.text(f"At or beyond the decline threshold · Quiet rule {describe(quiet)} · No rule {describe(absent)}",
            width="stretch")
    if pending:
        levels = []
        for start, end, names in sweep(spans):
            silent = [n for n in names if cases[n].entry.review_when]
            none = [n for n in names if not cases[n].entry.review_when]
            total = scenario_weight(stock_exposure(values, names)[1]) if values else "—"
            levels.append((_span(start, end), describe(silent), describe(none), total))
        st.html(view._wrap(view._table(RANGES, ("Common cut", "Quiet", "No rule", "Combined weight"), levels)))
    st.caption("Thresholds use unrounded sales and include equal declines. Review rules are strict. A deeper cut "
               "can trigger a review and remove a holding from the uncovered group. Cuts use 0.01% increments. "
               "Weights refer to the entire stock portfolio and measure exposure only. Stock returns can differ.")
    with st.expander("Trace sales sensitivity to the original model and rule"):
        for ticker, case in cases.items():
            entry = case.entry
            st.text(f"{ticker} · DCF saved {case.saved} · Year-one target {_money(case.target)} · "
                    f"First cash flow share {scenario_weight(_amount(100*case.first))}\n"
                    f"Locked {entry.saved_at} · {_money(entry.usd)} · {entry.test_label() or 'No rule'}",
                    width="stretch")
