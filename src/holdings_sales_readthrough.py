"""Compare linked sales forecasts before and after the second 10-Q without rewriting a lock."""
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from math import ceil, floor

from src import holdings_expectations as forecasts, holdings_portfolio_tests as journal, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_business_history import _scope
from src.holdings_open_forecasts import _match
from src.holdings_sales_surprises import Sales, Replay, _display, scenario
from src.holdings_staggered_results import Awaiting, waiting_inventory


@dataclass(frozen=True)
class SalesCue(Awaiting):
    complete: bool

    @property
    def button(self):
        verb = "Replay" if self.complete else "Test"
        return f"{verb} {self.pending} sales after {self.filed} · {self.end}"

    @property
    def prompt(self):
        if self.complete:
            return f"Both results available · Replay {self.pending} sales"
        return f"First result available · Test {self.pending} sales"

    @property
    def question(self):
        title = (f"Did the {self.filed} surprise carry through to {self.pending}?"
                 if self.complete else f"What could the {self.filed} sales surprise mean for {self.pending}?")
        return (title + " · " + self.end,
                "Compare the first reported growth difference with the other company’s original forecast.",
                "Compare linked sales")


def cue(plan, readings, entries, context):
    if (len(plan.links) != 2 or isinstance(plan, journal.RangeInvestigation)
            or not all(link.test.startswith("Revenue ") for link in plan.links)):
        return
    if all(current and previous and current.evidence == previous.evidence
           for current, previous in readings.values()):
        return
    legs, _ = ordered(plan, plan.links, readings, entries, context)
    if not legs:
        return
    first, other = legs
    # A routine refresh of an unchanged pending inventory is not new evidence.
    facts = tuple((leg.entry, leg.prior.period.accession, leg.prior.accepted_at, leg.baseline,
                   reading.evidence if (reading := readings[leg.link.ticker][0]) else None) for leg in legs)
    return SalesCue(journal.reference(plan), first.entry.ticker, other.entry.ticker, other.entry.end,
                    _scope("linked-sales", facts), other.actual is not None)


@dataclass(frozen=True)
class Leg:
    link: journal.Link
    entry: forecasts.Expectation
    prior: forecasts.ReportedQuarter
    actual: Decimal | None
    stamp: str
    source: str

    @property
    def baseline(self):
        return self.prior.figures[self.entry.basis]


def _leg(plan, link, reading, entries, context):
    item, issue = _match(plan, link, entries, context, include_closed=True)
    if not item:
        return None, issue
    entry, prior = item
    basis = entry.basis
    if prior.figures[basis] <= 0 or Decimal(entry.usd) < 0 or basis in prior.conflicts:
        return None, "Need positive prior sales and a nonnegative forecast"
    if reading:
        test = reading.test
        anchor = original_period_filing(context["inventories"][link.identity], link.end)
        if (not anchor or test.revenue_basis != basis or test.after < 0 or test.before != prior.figures[basis]
                or test.sources[0][0] != prior.period.end or test.sources[-1][0] != entry.end
                or test.starts != (prior.period.start, entry.start)):
            return None, "Verify the sales definition and comparison periods"
        return Leg(link, entry, prior, test.after, anchor["accepted_at"], anchor["source_url"]), ""
    waiting = waiting_inventory(link, context)
    if not waiting:
        return None, "Need a current check after quarter close with no later filing or amendment"
    return Leg(link, entry, prior, None, waiting["observed_at"], ""), ""


def ordered(plan, pair, readings, entries, context):
    a, b = pair
    if (a.test.split()[-1] != b.test.split()[-1] or a.end < b.start or b.end < a.start):
        return None, "Need overlapping quarters and the same growth window"
    legs = []
    for link in pair:
        leg, issue = _leg(plan, link, readings[link.ticker][0], entries, context)
        if issue:
            return None, link.ticker + " · " + issue
        legs.append(leg)
    if legs[0].entry.basis != legs[1].entry.basis:
        return None, "Sales definitions differ"
    first, second = sorted(legs, key=lambda leg: _utc_timestamp(leg.stamp))
    accepted = _utc_timestamp(first.stamp)
    if first.actual is None or accepted >= _utc_timestamp(second.stamp):
        return None, "Need a distinct first filing and a later check or filing for the second company"
    if max(_utc_timestamp(row.saved_at) for row in (plan, first.entry, second.entry)) >= accepted:
        return None, "The event and both forecasts must predate the first filing"
    return (first, second), ""


def rule_window(source, entry, baseline):
    """Signed percentages of the first surprise, on a 0.01 percentage point grid. Never round the sales test."""
    if not entry.review_when:
        return "No rule"
    point = Fraction(entry.usd)
    step = source.surprise * Fraction(baseline) / 10000
    if not step:
        return "Throughout" if entry.test_result(point) else "Never"
    lo, hi = -10000, 10000
    if step > 0:
        lo = max(lo, ceil(-point / step))
    else:
        hi = min(hi, floor(-point / step))
    edge = (Fraction(entry.review_usd) - point) / step
    if (entry.review_when == "Above") == (step > 0):
        lo = max(lo, floor(edge) + 1)
    else:
        hi = min(hi, ceil(edge) - 1)
    if lo > hi:
        return "Never"
    return f"{lo / 100:+.2f}% to {hi / 100:+.2f}%"


def _show(st, first, second, key):
    early = Sales(first.entry, first.baseline, first.actual)
    target = second.entry
    replay = Replay(early, Sales(target, second.baseline, second.actual)) if second.actual is not None else None
    for leg in (first, second):
        lock = leg.entry
        st.text(f"{lock.ticker} · {lock.start} to {lock.end} · {lock.basis} · Locked {lock.saved_at}\n"
                f"Prior {view.exact_usd(leg.baseline)} · Expected {view.exact_usd(Decimal(lock.usd))}",
                width="stretch")
        st.link_button(f"{lock.ticker} · Prior 10-Q ended {leg.prior.period.end}", leg.prior.period.source_url,
                       key=key+lock.sec_cik+"-prior")
        if leg.actual is not None:
            st.link_button(f"{lock.ticker} · Filed {view.exact_usd(leg.actual)} · Accepted {leg.stamp}", leg.source,
                           key=key+lock.sec_cik+"-filed")
        else:
            st.caption(f"No {lock.end} filing for {lock.ticker} in the inventory checked {leg.stamp}.")
    st.text(f"{early.lock.ticker} · Sales growth versus my expectation · {_display(early.surprise, pp=True)}")
    st.caption("Apply a share of that difference in growth rates to the other company’s own prior sales. "
               "Negative shares reverse the direction. A shared event cannot establish that one business caused "
               "the other result. The two original forecasts stay fixed.")
    custom = st.number_input("Share of the first growth surprise to test (%)", min_value=-100., max_value=100.,
                             value=None, step=.01, key=key+"-share")
    fractions = [Fraction(-1), Fraction(0), Fraction(1, 2), Fraction(1)]
    if custom is not None:
        fractions = sorted(set(fractions + [Fraction(str(custom)) / 100]))
    rows = []
    for f in fractions:
        value = scenario(early, target, second.baseline, f)
        label = f"{float(f) * 100:+.2f}%" if f else "Locked"
        if value < 0:
            rows.append((label, "Below zero", "—", "—", "—", "—"))
            continue
        location = "No range"
        if target.low_usd:
            location = "Below" if value < Decimal(target.low_usd) else "Above" if value > Decimal(target.high_usd) else "In"
        challenge = value > second.baseline if " rises " in second.link.test else value < second.baseline
        rule = {None: "No rule", True: "Triggered", False: "Quiet"}[target.test_result(value)]
        result = (replay.result(f) if f else "Reference") if replay else "Pending"
        rows.append((label, _display(value), location, "Yes" if challenge else "No", rule, result))
    st.text(f"{target.ticker} · {second.link.test} · {target.range_label or 'No forecast range'}\n"
            f"{target.test_label() or 'No review rule'}", width="stretch")
    st.html(view._wrap(view._table(f"Sales scenarios for {target.ticker} after {early.lock.ticker}",
                                  ("Share applied", "Sales", "vs range", "Challenge", "Rule", "Error vs lock"), rows)))
    st.text("Shares that trigger review · " + rule_window(early, target, second.baseline))
    st.caption("Review uses unrounded sales from −100% to +100% in 0.01 percentage point steps, excluding "
               "negative sales. Equality stays quiet. The displayed dollars are rounded. " +
               ("This is a retrospective replay. Closer or farther compares absolute errors against the second 10-Q."
                if replay else "Hypothetical results stay unscored until the second filing is verified."))


def render(st, root, plan, readings, context, prefix, *, focus=None, plans=None):
    links = [link for link in plan.links if link.test.startswith("Revenue ")]
    if not focus and (len(links) < 2 or not any(readings[link.ticker][0] for link in links)):
        return
    key = prefix+"-sales"
    if focus:
        st.session_state[key] = True
    if not st.checkbox("What would the first sales surprise mean for another holding?", key=key):
        return
    try:
        entries, _ = forecasts.expectations(root)
    except (OSError, ValueError, RecursionError):
        st.caption("Cannot verify locked forecasts.")
        return
    if focus and cue(plan, readings, entries, context) != focus:
        st.warning("The linked sales comparison changed. Reopen Daily research to check the latest filings.")
        return
    pair = tuple(links)
    if len(links) > 2:
        choices = [link for link in links if readings[link.ticker][0]]
        a = st.selectbox("Company with a result", choices, format_func=lambda link: link.ticker, key=prefix+"-known")
        b = st.selectbox("Compare sales with", [link for link in links if link != a],
                         format_func=lambda link: link.ticker, key=prefix+"-other")
        pair = a, b
    ordered_pair, issue = ordered(plan, pair, readings, entries, context)
    if issue:
        st.caption("Sales comparison unavailable · " + issue)
        return
    token = _scope(prefix, ordered_pair)
    _show(st, *ordered_pair, token)
    if plans and len(plans) >= 3:
        from src.holdings_sales_learning import render as historical
        historical(st, ordered_pair, plans, entries, context, token)
