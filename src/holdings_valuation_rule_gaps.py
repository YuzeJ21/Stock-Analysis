"""Test quiet alternative-only revenue outcomes against both valuation models."""
from dataclasses import dataclass, replace
from decimal import Decimal, localcontext

from src import holdings_expectations as forecasts, holdings_portfolio_tests as journal, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_portfolio_valuation import _multiple, _numbers
from src.holdings_prediction_alignment import _matching
from src.holdings_prediction_rules import alternatives, unflagged
from src.holdings_quarter_requirements import _next
from src.holdings_scenarios import scenario_weight
from src.holdings_staggered_results import Band


@dataclass(frozen=True)
class Outcome:
    span: Band
    cash: bool
    earnings: tuple[bool, ...]
    within: bool
    tail: Decimal

    @property
    def gaps(self):
        return int(not self.cash) + self.earnings.count(False)


def split(span, cuts):
    """A requirement is met on equality, even at an isolated right endpoint."""
    for cut in sorted(set(cuts)):
        if cut <= span.low:
            continue
        if cut > span.high or cut == span.high and not span.right:
            break
        yield replace(span, high=cut, right=False)
        span = replace(span, low=cut, left=True)
    yield span


def outcomes(path, pair, entry, tail):
    if not entry.review_when or entry.basis != pair.basis or tail < 0:
        raise ValueError("Check the locked rule, definition and following sales.")
    with localcontext() as ctx:
        ctx.prec = 60
        outside = path.case.year.filed + tail
        cash = path.first - outside
        levels = tuple(h.sales - outside for h in path.hurdles)
        lower, upper = Decimal(entry.low_usd or entry.usd), Decimal(entry.high_usd or entry.usd)
        for piece in alternatives(pair):
            quiet = unflagged(piece, entry)
            if quiet is None:
                continue
            for interval in split(quiet, (cash, *levels)):
                yield Outcome(interval, interval.low >= cash, tuple(interval.low >= x for x in levels),
                              interval.touches(lower, upper), tail)


def _company(st, path, entry, matches, scope):
    year = path.case.year
    tail = Decimal(0)
    if entry.end != year.end.isoformat():
        raw = st.number_input(f"{entry.ticker} · Sales after {entry.end} through {year.end} (USD)",
                              min_value=0., value=None, key=scope+"-tail")
        if raw is None:
            return None, "Enter remaining later sales"
        try:
            tail, = _numbers(raw)
        except ValueError:
            return None, "Check remaining later sales"
    tallies = []
    for _, plan, pair in matches:
        rows = tuple(outcomes(path, pair, entry, tail))
        tallies.extend((plan, pair, row) for row in rows)
    return tallies, ""


def _show(st, name, path, entry, tallies):
    fields = ("Test saved UTC", "Sales without review (USD)", "Touches forecast", "DCF target",
              *(_multiple(h.multiple) + " EPS" for h in path.hurdles))
    rows, sources = [], {}
    for plan, pair, item in tallies:
        stamp = plan.saved_at
        sources[stamp] = plan, pair
        status = tuple("Met" if ok else "Miss" for ok in (item.cash, *item.earnings))
        rows.append((stamp, item.span.label(), "Yes" if item.within else "No", *status))
    st.text(f"{name} · {entry.basis} · {entry.start} to {entry.end} · Locked {entry.saved_at}\n"
            f"{entry.test_label()} · {entry.range_label or 'Point only'} · USD {entry.usd}", width="stretch")
    st.html(view._wrap(view._table(f"{name} · Valuation gaps without review", fields, rows)))
    for stamp, (plan, pair) in sources.items():
        a, b, c, d = pair.values
        timing = "Before lock" if _utc_timestamp(stamp) < _utc_timestamp(entry.saved_at) else "At or after lock"
        st.text(f"{stamp} · {timing}\nOriginal · {plan.event} · USD {a:,f} to {b:,f}\n"
                f"Alternative · {plan.question} · USD {c:,f} to {d:,f}", width="stretch")
    st.caption("An interval touches the forecast when it contains the locked point or intersects your range. "
               "Square brackets include an endpoint. Parentheses exclude it. Exactly meeting a valuation target "
               "satisfies it. Equality at the review threshold stays quiet.")


def render_gaps(st, root, profile, paths, keys, values, context, token, review_sources, *, preferred=None):
    now = context["now"]
    if not st.checkbox("Which alternative sales outcomes could miss valuation targets without review?",
                       key=token+"-quiet"):
        return
    try:
        plans, _, _ = journal.load_tests(root, profile, now)
        entries, _ = forecasts.expectations(root)
    except (OSError, ValueError, RecursionError):
        st.caption("Check the private forecast and investigation histories before testing review gaps.")
        return
    st.caption("Test the next open quarter after the latest filed results. Each scenario needs a locked strict "
               "sales rule and a matching pair of explanations. This applies today’s two valuation models. "
               "If more quarters remain, supply their combined sales separately.")
    names = [k[0] for k in keys]
    groups = {label: [] for label in ("All three can miss", "Some can miss", "Targets met throughout",
                                      "No unflagged alternative", "Unknown")}
    details, reasons = {}, []
    for name in names:
        path = paths.get(name)
        try:
            if not path:
                raise ValueError("No common valuation path")
            _, end, entry, _ = _next(path.case.year, entries, (), now)
            if end <= now.date().isoformat():
                raise ValueError("Next quarter already closed")
            if not entry or not entry.review_when:
                raise ValueError("No locked sales review condition")
            matches = tuple(_matching(plans, entry))
            if not matches:
                raise ValueError("No matching investigation ranges")
            scope = _scope(token, name, path, entry, matches)
            rows, issue = _company(st, path, entry, matches, scope)
            if issue:
                raise ValueError(issue)
        except ValueError as exc:
            reasons.append(f"{name} · {exc}")
            groups["Unknown"].append(name)
            continue
        if not rows:
            groups["No unflagged alternative"].append(name)
            continue
        worst = max(row.gaps for _, _, row in rows)
        groups["All three can miss" if worst == 3 else "Some can miss" if worst else "Targets met throughout"].append(name)
        details[name] = path, entry, rows
    rows = [(label, ", ".join(members) or "None", scenario_weight(stock_exposure(values, members)[1]))
            for label, members in groups.items()]
    st.html(view._wrap(view._table("Valuation exposure outside review rules",
                                  ("Possible gaps", "Holdings", "All stocks"), rows)))
    st.caption("Each holding counts once under its largest simultaneous shortfall count across the selected "
               "tests. All three means one amount could miss the DCF target and both EPS targets. Weights use "
               "the full stock portfolio. A possibility says nothing about its probability or value at risk.")
    for reason in reasons:
        st.caption(reason)
    if details:
        initial = 0 if preferred is None else list(details).index(preferred) if preferred in details else None
        name = st.selectbox("Inspect unflagged sales amounts", list(details), index=initial,
                            key=_scope(token, details, preferred))
        if name in details:
            _show(st, name, *details[name])
            if review_sources:
                from src.holdings_candidate_resilience import render
                render(st, root, profile, *details[name], values, context, review_sources, _scope(token, name))
