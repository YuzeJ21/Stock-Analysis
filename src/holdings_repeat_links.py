"""Compare persistence thresholds for reviewed links on operating and common-equity bases."""
from dataclasses import dataclass
from decimal import Decimal, localcontext
from fractions import Fraction
from math import ceil

from src import holdings_capital_history as store, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_drivers import reviewed_business_groups
from src.holdings_equity_stress import _input
from src.holdings_scenarios import scenario_weight


@dataclass(frozen=True)
class Boundary:
    start: Decimal
    temporary: Decimal
    lasting: Decimal
    tick: int | None

    @property
    def label(self):
        if self.start <= 0:
            return "No starting residual"
        if self.tick is None:
            return "No crossing"
        return "One year suffices" if not self.tick else f"{self.tick/100:.2f}%"

    @property
    def flagged(self):
        return self.tick is not None


def boundary(row, limit, capital=None):
    """First hundredth of a percent of the later shift that produces at least this decline."""
    with localcontext() as ctx:
        ctx.prec = 80
        claims = capital.net if capital else Decimal(0)
        start, first, last = (amount-claims for amount in (row.original, row.temporary, row.persistent))
        tick = None
        if start > 0:
            line = Fraction(start) * (1-Fraction(str(limit))/100)
            if first <= line:
                tick = 0
            elif last <= line:
                tick = ceil((Fraction(first)-line)*10000 / (Fraction(first)-Fraction(last)))
        return Boundary(start, first, last, tick)


def _relative(ev, common):
    if common is None or common.start <= 0:
        return "Unknown"
    if common.lasting <= 0:
        return "Residual exhausted"
    if not common.flagged and not ev.flagged:
        return "Neither crosses"
    if common.flagged and not ev.flagged:
        return "Equity only"
    if not common.flagged:
        return "EV only"
    if common.tick < ev.tick:
        return "Equity sooner"
    return "Equity later" if common.tick > ev.tick else "Same step"


def _weights(st, values, groups, operating, equity):
    sets = []
    for i, group in enumerate(groups, 1):
        names = {link.ticker for link in group.links}
        sets.append((f"#{i}", names))
    if len(sets) > 1:
        sets.append(("All selected once", set.union(*(names for _, names in sets))))
    rows = []
    for label, names in sets:
        def weight(members):
            return scenario_weight(stock_exposure(values, members)[1])

        for measure, results in (("EV", operating), ("Common equity", equity)):
            known = {n for n in names if n in results and results[n].start > 0}
            one = {n for n in known if results[n].tick == 0}
            full = {n for n in known if results[n].flagged}
            unknown = names - known
            rows.append((label, measure, weight(names), weight(one), weight(full), weight(unknown), weight(full | unknown)))
    fields = ("Link", "Measure", "Linked", "One year", "Lasting", "Unknown", "Lasting + unknown")
    st.html(view._wrap(view._table("Stock exposure if linked sales errors repeat", fields, rows)))
    st.caption("All weights use the full confirmed stock portfolio. Overlapping groups can include the same holding. "
               "The combined row counts it once. The last column includes every unmeasured linked holding.")


def _price(amount, capital):
    if amount <= 0:
        return "Exhausted"
    value = amount / Decimal(capital.shares)
    return "<$0.01" if value < Decimal(".01") else view.money(value)


def render(st, profile, root, summaries, now, cases, results, outcomes, values, day, limit, *, matches=None):
    keys = {p.identity for p in profile.positions}
    eligible = []
    try:
        saved, _ = store.history(root)
        eligible = [r for r in saved if r.identity in keys and r.ticker in cases
                    and r.matches(r.identity, cases[r.ticker]) and _utc_timestamp(r.saved_at) <= now]
    except (OSError, ValueError, RecursionError):
        st.caption("Private capital history unavailable. You can still enter temporary assumptions.")
    scope = _scope("repeat-links", profile.revision, day, values, results, limit, eligible, matches,
                   [(name, case.snapshot_sha256, outcomes[name].saved) for name, case in cases.items()])
    groups = reviewed_business_groups(
        st, root, profile, summaries, keys, now, prefix="hp-repeat-groups", inputs=scope,
        explanation="Check the saved events, roles and disclosures. The comparison uses each company's own error. "
                    "A shared explanation remains a hypothesis.")
    if not groups:
        if groups == ():
            st.caption("Select a current saved link to compare the same businesses on both valuation bases.")
        return
    token = _scope(scope, groups)
    linked = {}
    for i, group in enumerate(groups, 1):
        st.text(f"#{i} · {group.event} · Saved {group.saved_at}", width="stretch")
        for link in group.links:
            linked.setdefault(link.ticker, []).append(i)
    st.caption(f"At the {day} close, flag declines of at least {limit:g}% from each model’s own starting value. "
               "Use an exact saved capital basis or temporary company-wide assumptions in full USD and whole shares. "
               "Keep nonoperating assets, senior claims and the share count fixed. No prices are inferred.")
    operating, equity, rows, amounts = {}, {}, [], []
    for name, ids in sorted(linked.items()):
        labels = " + ".join(f"#{i}" for i in ids)
        if name not in results:
            rows.append((name, labels, "—", "Unknown", "Unknown", "No replay"))
            continue
        earlier = _utc_timestamp(outcomes[name].saved)
        known = [f"#{i}" for i in ids if _utc_timestamp(groups[i-1].saved_at) < earlier]
        matching = tuple(r for r in eligible if r.ticker == name)
        capital = _input(st, name, cases[name], token+"-"+name, saved=matching)
        ev = operating[name] = boundary(results[name], limit)
        common = None
        if capital:
            common = equity[name] = boundary(results[name], limit, capital)
            amounts.append((name, *(_price(x, capital) for x in (common.start, common.temporary, common.lasting))))
        rows.append((name, labels, ", ".join(known) or "None", ev.label, common.label if common else "Unknown",
                     _relative(ev, common)))
    fields = ("Stock", "Links", "Saved before old model", "EV", "Common equity", "Effect of claims")
    st.html(view._wrap(view._table("How long must the error persist to cross the threshold?", fields, rows)))
    st.caption("The first year always changes. Each percentage is the smallest share of the remaining change "
               "in later cash flows and terminal value needed to cross, in 0.01% steps. Later links are retrospective. "
               "Missing capital or a nonpositive starting residual leaves equity exposure unknown.")
    _weights(st, values, groups, operating, equity)
    if amounts:
        st.html(view._wrap(view._table("Assumed common equity per company share",
                                      ("Stock", "Starting", "One year", "Lasting"), amounts)))
        st.caption("An exhausted residual means claims meet or exceed model EV plus separate assets. "
                   "It does not imply a negative share price.")
    if matches and st.checkbox("Which shared risks also show up in new sales reports?", key=token+"-sales"):
        from src.holdings_linked_sales import render as show
        show(st, groups, matches, results, operating, equity, values, day, limit, token)
