"""Compare an annual target with a complete, non-overlapping set of personal quarterly estimates."""
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from src import holdings_expectations as forecasts, holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_guidance import _REVENUE
from src.holdings_shared_theses import ask_about_results


@dataclass(frozen=True)
class Coverage:
    entries: tuple
    required: Decimal
    points: Decimal
    lows: Decimal | None
    highs: Decimal | None
    quiet: Decimal | None

    @property
    def finding(self):
        if self.points >= self.required:
            return "Point estimates meet the target"
        if self.highs is None:
            return "Points fall short · Incomplete ranges"
        if self.highs < self.required:
            return "Even all upper bounds fall short"
        gap = self.required - self.points
        moves = sorted((Decimal(e.high_usd)-Decimal(e.usd) for e in self.entries), reverse=True)
        for count, extra in enumerate(moves, 1):
            gap -= extra
            if gap <= 0:
                return "One quarter above estimate could suffice" if count == 1 else (
                    f"At least {count} quarters must beat estimates")
        raise ValueError("The upper bounds and forecast totals disagree.")


def coverage(year, entries, target, now):
    latest = year.reports[-1]
    basis = latest.period.facts["revenue"].definition[1]
    start = _iso_date(latest.period.end) + timedelta(days=1)
    if now.date() >= year.end:
        raise ValueError("The assumed fiscal year has ended. Check the next annual filing.")
    remaining = sorted((e for e in entries if (e.ticker, e.sec_cik) == latest.identity
                        and e.basis in _REVENUE and _utc_timestamp(e.saved_at) <= now
                        and _iso_date(e.end) >= start and _iso_date(e.start) <= year.end), key=lambda e: e.start)
    for row in remaining:
        if row.basis != basis or _iso_date(row.start) != start or _iso_date(row.end) > year.end:
            raise ValueError(f"Check the dates and exact revenue definition beginning {start}.")
        if Decimal(row.low_usd or row.usd) < 0:
            raise ValueError("Negative sales estimates or ranges cannot support this comparison.")
        start = _iso_date(row.end) + timedelta(days=1)
    if start != year.end + timedelta(days=1) or len(remaining) != 4 - len(year.reports):
        raise ValueError(f"Need consecutive personal sales estimates through {year.end}. Check the period at {start}.")
    points = sum(Decimal(e.usd) for e in remaining)
    required = max(Decimal(0), target - year.filed)
    if not all(e.low_usd for e in remaining):
        return Coverage(tuple(remaining), required, points, None, None, None)
    lows = sum(Decimal(e.low_usd) for e in remaining)
    highs = sum(Decimal(e.high_usd) for e in remaining)
    # With independent closed ranges, the smallest total avoiding every strict rule
    # is the sum of their individual minima, unless one rule triggers throughout.
    quiet = Decimal(0)
    for e in remaining:
        low, high = Decimal(e.low_usd), Decimal(e.high_usd)
        if e.review_when == "Below":
            low = max(low, Decimal(e.review_usd))
        if low > high or e.test_result(low):
            quiet = None
            break
        quiet += low
    return Coverage(tuple(remaining), required, points, lows, highs, quiet)


def _challenge(st, case, year, now, token):
    if not st.checkbox("Challenge the reasoning behind a remaining quarter", key=token+"-reason"):
        return
    selected = st.selectbox("Forecast to challenge", [entry.end for entry in case.entries], key=token+"-end")
    entry = next(e for e in case.entries if e.end == selected)
    stamp = _utc_timestamp(entry.saved_at)
    st.caption(f"Starting from your forecast saved {entry.saved_at}. Edit either explanation for this question "
               "without changing the original. Later filings may challenge earlier reasoning.")
    observations, labels = {}, {}
    for code, report in zip("ABC", year.reports):
        if report.accepted_at > now:
            continue
        period = report.period
        amount = view.exact_usd(report.figures[entry.basis])
        line = f"Reported sales for {period.start} to {period.end} were {amount} under {entry.basis}."
        day = report.accepted_at.date()
        observations[code] = day, line, ""
        labels[code] = period.end
        timing = ("After my estimate" if report.accepted_at > stamp else "Before my estimate"
                  if report.accepted_at < stamp else "Same timestamp · order unknown")
        st.text(f"{code} · Accepted {day} · {timing}\n{line}", width="stretch")
        st.link_button(f"{code} · Open the reported sales source", period.source_url, key=token+code)
    if observations:
        st.caption("Only the two editable explanations and the displayed dated sales sentences go to Apple’s "
                   "on-device model on request. It can point to a question or abstain. The annual target, "
                   "portfolio and journal stay outside the request unless entered in the text boxes.")
        ask_about_results(st, _scope(token, observations, entry), observations, labels,
                          "My explanation for the remaining sales", "Ask this Mac which filing challenges my reasoning",
                          "hp-sales-coverage-answer", drafts=(entry.reason, entry.alternative))


def render(st, root, year, target, now, token, *, model=None, entries=None):
    try:
        if entries is None:
            entries = forecasts.expectations(root)[0]
    except (ValueError, OSError, RecursionError):
        st.caption("Cannot verify private forecasts for these periods.")
        return
    try:
        case = coverage(year, entries, target, now)
    except ValueError as exc:
        st.caption(str(exc))
        return
    usd = view.exact_usd
    st.text(f"{case.finding}\nNeeded after filings {usd(case.required)} · My remaining estimates {usd(case.points)} "
            f"· Difference {usd(case.points-case.required, signed=True)}", width="stretch")
    if any(_iso_date(e.end) <= now.date() for e in case.entries):
        st.caption("An estimated period has closed without a verified result here. Its estimate remains hypothetical.")
    rows = []
    for e in case.entries:
        point = Decimal(e.usd)
        needed = max(Decimal(0), case.required - case.points + point)
        if not e.high_usd:
            status = "No range"
        elif Decimal(e.high_usd) < needed:
            status = "Above my high"
        elif Decimal(e.low_usd) >= needed:
            status = "Full range meets"
        else:
            status = "Part of range meets"
        rows.append((e.end, e.saved_at[:10], usd(point), usd(Decimal(e.low_usd)) if e.low_usd else "—",
                     usd(Decimal(e.high_usd)) if e.high_usd else "—", usd(needed), status))
    fields = ("Quarter end", "Saved UTC", "Estimate", "Low", "High", "Needed alone", "Within my range?")
    st.html(view._wrap(view._table("Which quarter could close the gap?", fields, rows)))
    st.caption("Needed alone holds all other estimates at their saved amounts. Bounds are inclusive and can "
               "be combined independently in this exercise. No probability or fourth-quarter actual is inferred.")
    if case.highs is not None:
        st.text(f"All lows to all highs · {usd(case.lows)} to {usd(case.highs)}\n"
                f"Shortfall even at all highs · {usd(max(Decimal(0), case.required-case.highs))}")
        tests = sum(bool(e.review_when) for e in case.entries)
        if tests:
            message = ("At least one rule always triggers within the ranges." if case.quiet is None else
                       "Largest annual miss without a sales trigger · " + usd(max(Decimal(0), case.required-case.quiet)))
            st.text(f"{message}\n{tests} of {len(case.entries)} quarters have sales triggers. "
                    "Ties do not trigger review. Quarters without a rule can use their full range.", width="stretch")
    if model:
        from src.holdings_dcf_progress import price
        scenarios = []
        for label, amount in (("All lows", case.lows), ("My estimates", case.points), ("All highs", case.highs)):
            if amount is not None:
                value = price(model, amount)
                scenarios.append((label, usd(year.filed+amount), view.money(value), view.money(value-model.value, signed=True)))
        fields = ("Sales case", "Full-year sales", "Enterprise value", "vs saved EV")
        st.html(view._wrap(view._table("DCF using all remaining estimates", fields, scenarios)))
        st.caption("Only year-one sales change. Later growth, FCFF margin and rates remain fixed. "
                   "At a negative margin, higher sales can reduce model value.")
    from src.holdings_sales_guidance import render as compare_guidance
    scope = _scope(token, case, year, target)
    compare_guidance(st, root, case, now, scope)
    _challenge(st, case, year, now, scope)
