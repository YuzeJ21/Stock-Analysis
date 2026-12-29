"""Test a fixed set of sales read-through assumptions using only earlier completed reporting cycles."""
from dataclasses import dataclass
from fractions import Fraction

from src import holdings_portfolio_tests as journal, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_sales_readthrough import ordered
from src.holdings_sales_surprises import Sales, _display, scenario


_SHARES = tuple(Fraction(i, 2) for i in range(-2, 3))


def _group(pair):
    return tuple((leg.link.identity, leg.link.test, leg.entry.basis) for leg in pair)


def _period(pair):
    return tuple((leg.entry.start, leg.entry.end) for leg in pair)


def _earlier(previous, current):
    return (previous[1].actual is not None and _group(previous) == _group(current)
            and all(a.entry.end < b.entry.start for a, b in zip(previous, current, strict=True))
            and _utc_timestamp(previous[1].stamp) < _utc_timestamp(current[0].stamp))


def _amount(pair, share):
    a, b = pair
    return scenario(Sales(a.entry, a.baseline, a.actual), b.entry, b.baseline, share)


def _error(pair, share):
    later = pair[1]
    return abs(_amount(pair, share) - Fraction(later.actual)) / Fraction(later.baseline)


@dataclass(frozen=True)
class Trial:
    pair: tuple
    prior: tuple
    losses: tuple
    share: Fraction
    reason: str

    @property
    def effect(self):
        if self.pair[1].actual is None:
            return "Pending"
        if not self.share:
            return "Kept lock"
        difference = _error(self.pair, self.share) - _error(self.pair, 0)
        return "Closer" if difference < 0 else "Farther" if difference > 0 else "Same error"


def _independent(pairs):
    """First completed observation wins. Later matches cannot displace an earlier sample."""
    def order(pair):
        return _utc_timestamp(pair[1].stamp), _utc_timestamp(pair[0].stamp), _period(pair)

    selected = []
    for pair in sorted(pairs, key=order):
        if any(a.entry.start <= b.entry.end and b.entry.start <= a.entry.end
               for previous in selected for a, b in zip(previous, pair, strict=True)):
            continue
        selected.append(pair)
    return tuple(selected)


def trial(current, history):
    """The second company's current result is only used after the simulated share has been chosen."""
    prior = _independent(pair for pair in history if _earlier(pair, current))
    if len(prior) < 2:
        return Trial(current, prior, (), Fraction(0), "Need two prior pairs")
    losses = []
    for share in _SHARES:
        if any(_amount(pair, share) < 0 for pair in prior):
            losses.append((share, None))
        else:
            losses.append((share, sum(_error(pair, share) for pair in prior) / len(prior)))
    best = min(error for _, error in losses if error is not None)
    winners = [share for share, error in losses if error == best]
    if len(winners) > 1:
        share, reason = Fraction(0), "Tie · kept lock"
    elif _amount(current, winners[0]) < 0:
        share, reason = Fraction(0), "Negative sales · kept lock"
    else:
        share, reason = winners[0], "Lowest earlier error"
    return Trial(current, prior, tuple(losses), share, reason)


def _history(current, plans, entries, context):
    found, skipped = {}, set()
    for plan in plans.values():
        links = {link.identity: link for link in plan.links}
        pair = tuple(links.get(leg.link.identity) for leg in current)
        if not all(link and link.test == leg.link.test and link.end < leg.entry.start
                   for link, leg in zip(pair, current, strict=True)):
            continue
        dates = tuple((link.start, link.end) for link in pair)
        if dates in found:
            continue
        readings = {link.ticker: (journal.observe(plan, link, **context), None) for link in pair}
        legs, _ = ordered(plan, pair, readings, entries, context)
        if legs and _earlier(legs, current):
            found[dates] = legs
        else:
            skipped.add(dates)
    selected = _independent(found.values())
    return selected, len(skipped | found.keys()) - len(selected)


def _share(value):
    return f"{int(value * 100):+d}%" if value else "0%"


def render(st, current, plans, entries, context, key):
    if not st.checkbox("Would an earlier pattern have helped on the next result?", key=key+"-past"):
        return
    history, skipped = _history(current, plans, entries, context)
    if skipped:
        st.caption(f"{skipped} earlier period pairs excluded. Check the original locks, filings, definitions "
                   "and order of acceptance. When either company’s quarters overlap, only the first completed "
                   "pair counts.")
    if len(history) < 2:
        st.caption(f"Found {len(history)} of the two earlier completed pairs needed. Keep the locked amount as "
                   "the reference. No comparison is scored.")
        return
    trials = [trial(pair, history) for pair in (*history, current)]
    st.caption("For each row use earlier, nonoverlapping quarters with the same issuers, tests, definitions "
               "and reporting order. Both prior originals had to be public before that row’s first filing. "
               "Repeated tests of the same quarters count once. This is a historical simulation using current "
               "evidence. It cannot establish what you expected at the time.")
    rows = []
    for item in trials:
        a, b = item.pair
        rows.append((a.entry.end, b.entry.end, len(item.prior), _share(item.share), item.reason,
                     _display(_amount(item.pair, item.share)), item.effect))
    a, b = current
    fields = (f"{a.entry.ticker} end", f"{b.entry.ticker} end", "Earlier pairs", "Share", "Why",
              "Simulated sales", "vs lock")
    st.html(view._wrap(view._table("Sales estimates tested in filing order", fields, rows)))
    scored = [t for t in trials if t.losses and t.pair[1].actual is not None]
    if scored:
        before = sum(_error(t.pair, 0) for t in scored) / len(scored)
        after = sum(_error(t.pair, t.share) for t in scored) / len(scored)
        st.text(f"Later results scored · {len(scored)} · Closer {sum(t.effect == 'Closer' for t in scored)} · "
                f"Farther {sum(t.effect == 'Farther' for t in scored)} · "
                f"Unchanged {sum(t.effect in ('Same error', 'Kept lock') for t in scored)}\n"
                f"Mean absolute growth error · Locked {_display(before, pp=True)} · "
                f"Simulated {_display(after, pp=True)}", width="stretch")
    else:
        st.caption("No later outcome to score yet. The pending quarter is excluded from all averages.")
    inspectable = [t for t in trials if t.losses]
    index = st.selectbox("Inspect the earlier sample", range(len(inspectable)), index=len(inspectable)-1,
                         format_func=lambda i: inspectable[i].pair[1].entry.end, key=_scope(key, trials))
    inspected = inspectable[index]
    amounts = [(_share(share), _display(error, pp=True) if error is not None else "Excluded · negative sales")
               for share, error in inspected.losses]
    st.html(view._wrap(view._table("Errors available before this result",
                                  ("Share tested", "Mean absolute growth error"), amounts)))
    st.caption("Each earlier absolute sales error is divided by that company’s prior sales. Ties and negative "
               "simulated sales leave the lock unchanged. The shares are fixed for this exercise. "
               "A small sample cannot establish a reliable relationship.")
    with st.expander("Check earlier filing dates and inputs"):
        for pair in inspected.prior:
            for leg in pair:
                st.text(f"{leg.entry.ticker} · {leg.entry.end} · Locked {leg.entry.saved_at} · "
                        f"Expected USD {leg.entry.usd} · Filed USD {leg.actual:,f}", width="stretch")
                st.link_button(f"{leg.entry.ticker} · Accepted {leg.stamp}", leg.source,
                               key=_scope(key, leg, "filed"))
                st.link_button(f"{leg.entry.ticker} · Prior sales USD {leg.baseline:,f}", leg.prior.period.source_url,
                               key=_scope(key, leg, "prior"))
