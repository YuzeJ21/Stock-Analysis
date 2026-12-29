"""Replay a fixed growth surprise against two pre-existing sales estimates."""
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, localcontext
from fractions import Fraction

from src import holdings_expectations as forecasts, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope


@dataclass(frozen=True)
class Sales:
    lock: forecasts.Expectation
    baseline: Decimal
    reported: Decimal

    @property
    def estimate(self):
        return Fraction(self.lock.usd)

    @property
    def surprise(self):
        return (Fraction(self.reported) - self.estimate) / Fraction(self.baseline)


@dataclass(frozen=True)
class Replay:
    earlier: Sales
    later: Sales

    @property
    def errors(self):
        a, b = self.earlier.surprise, self.later.surprise
        if not a or not b:
            return "At least one exact"
        return "Opposite" if a*b < 0 else "Both too high" if a < 0 else "Both too low"

    def amount(self, fraction):
        return scenario(self.earlier, self.later.lock, self.later.baseline, fraction)

    def result(self, fraction):
        amount = self.amount(fraction)
        if amount < 0:
            return "Below zero"
        actual = Fraction(self.later.reported)
        change = abs(amount - actual) - abs(self.later.estimate - actual)
        return "Closer" if change < 0 else "Farther" if change else "Equal error"


def scenario(earlier, lock, baseline, fraction):
    return Fraction(lock.usd) + fraction * earlier.surprise * Fraction(baseline)


def replay(pair, entries, now):
    if pair.stamps[0] >= pair.stamps[1] or pair.stamps[1] > now:
        return None, "No verified order"
    if pair.timing != "Before both":
        return None, "Link not recorded before both filings"
    scores = []
    for row in (pair.first, pair.second):
        prior, current = row.reports
        facts = [f for f in row.facts if f and f.subject in ("revenue", "net sales")]
        if not facts:
            return None, "Ask about revenue or net sales"
        fact = facts[0]
        basis = fact.basis
        if (row.key != prior.identity or row.key != current.identity or fact.before <= 0 or fact.after < 0
                or prior.figures.get(basis) != fact.before or current.figures.get(basis) != fact.after
                or basis in prior.conflicts or basis in current.conflicts):
            return None, f"{row.key[0]} · Verify the two sales figures and a positive baseline"
        locks = [e for e in entries if e.basis == basis and current.matches(e)]
        if len(locks) != 1:
            return None, f"{row.key[0]} · Need one lock for the exact period and sales definition"
        locked = _utc_timestamp(locks[0].saved_at)
        if not prior.accepted_at < locked < pair.stamps[0] or Decimal(locks[0].usd) < 0:
            return None, f"{row.key[0]} · Check the baseline date and lock"
        scores.append(Sales(locks[0], fact.before, fact.after))
    if scores[0].lock.basis != scores[1].lock.basis:
        return None, "Sales definitions differ"
    return Replay(*scores), ""


def _display(value, *, pp=False):
    with localcontext() as ctx:
        ctx.prec = 60
        number = Decimal(value.numerator) / Decimal(value.denominator)
        return f"{number * 100:+,.2f} pp" if pp else f"USD {number:,.2f}"


def _details(st, item):
    for s in (item.earlier, item.later):
        lock = s.lock
        st.text(f"{lock.ticker} · {lock.basis} · Locked {lock.saved_at}\n"
                f"Prior {view.exact_usd(s.baseline)} · Estimate {view.exact_usd(Decimal(lock.usd))} · "
                f"Reported {view.exact_usd(s.reported)}\n"
                f"{lock.range_result(s.reported) or 'No range'} · "
                f"{lock.test_label(s.reported) or 'No review rule'}", width="stretch")
    target = item.later
    rows = []
    for fraction, name in ((0, "Kept my estimate"), (Fraction(1, 2), "Half"), (1, "Full")):
        amount = item.amount(fraction)
        result = item.result(fraction) if fraction else "Reference"
        error = abs(amount - Fraction(target.reported))
        rows.append((name, _display(amount) if amount >= 0 else "—",
                     _display(error) if amount >= 0 else "—", result))
    st.html(view._wrap(view._table(f"Replay for {target.lock.ticker}",
                                  ("Growth surprise applied", "Sales", "Absolute error", "Comparison"), rows)))
    if item.result(1) == "Farther" and item.errors.startswith("Both"):
        st.text("Both estimates missed in the same direction, but copying the whole surprise went too far. "
                "Which business driver could explain the difference in size?")
    elif item.errors == "Opposite":
        st.text("The misses went in opposite directions. Which company-specific assumption should you check first?")


def render_replay(st, root, pairs, selected, now, token):
    if not any(f.subject in ("revenue", "net sales") for f in selected.first.facts):
        return
    if not st.checkbox("Would the first sales surprise have improved my second estimate?",
                       key=_scope(token, "growth-replay", pairs)):
        return
    try:
        entries, _ = forecasts.expectations(root)
    except (OSError, ValueError, RecursionError):
        st.caption("Cannot verify the saved forecasts. Check Forecasts before comparing them.")
        return
    st.caption("For each filing order, compare reported sales with your locked estimates. Divide each difference "
               "by that company’s earlier sales in this question. Apply half or all of the first growth surprise "
               "in percentage points to the second company’s expected growth. Both baselines must have been filed "
               "before their locks and all selected links saved before the first filing.")
    rows, history = [], defaultdict(list)
    for pair in pairs:
        item, issue = replay(pair, entries, now)
        label = f"{pair.first.reports[-1].period.end} · {pair.order}"
        if issue:
            st.caption(f"{label} · {issue}")
            continue
        history[pair.order, item.earlier.lock.basis].append(item)
        rows.append((label, _display(item.earlier.surprise, pp=True), _display(item.later.surprise, pp=True),
                     item.errors, item.result(Fraction(1, 2)), item.result(1)))
        if pair is selected:
            _details(st, item)
    if rows:
        fields = ("Period · Order", "First surprise", "Second surprise", "Estimates", "Half", "Full")
        st.html(view._wrap(view._table("Sales surprises across linked holdings", fields, rows)))
        for (order, basis), group in history.items():
            high, low = (sum(r.errors == label for r in group) for label in ("Both too high", "Both too low"))
            st.text(f"{order} · {basis} · {len(group)} comparable periods · Both too high {high} · Both too low {low}")
        st.caption("Change the filing pair above to inspect its locked amounts. Comparisons use unrounded errors. "
                   "Negative sales scenarios are withheld. Historical replay only. An earlier SEC acceptance "
                   "does not establish when results became public. No forecast is changed.")
