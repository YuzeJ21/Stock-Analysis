"""Replay research priorities using only the evidence saved with each successive decision."""
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from itertools import groupby, pairwise

from src import holdings_candidate_challenge as challenge, holdings_research_priority as memory, holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_analytics import checked_session_prices
from src.holdings_business_history import _scope
from src.holdings_candidate_history import matched, series
from src.holdings_events import _market_day
from src.holdings_priority_inbox import Comparison
from src.holdings_sessions import adjacent_session, close_time, matches_dates, supported_year, trading_day


TITLE = "Research decisions against the reports saved at each review"


@dataclass(frozen=True)
class Interval:
    test: Comparison
    following: memory.Priority | None
    status: str

    @property
    def action(self):
        if not self.following:
            return "Still open"
        before, after = self.test.earlier.focus, self.following.focus
        if after == "Undecided":
            return "Undecided"
        if before == "Undecided":
            return "Chose a focus"
        return "Kept" if before == after else "Switched"


def replay(prior, current, verified, now):
    """The newest comparison may inform only the active priority. Never fill a gap from a later save."""
    result = []
    for row, following in zip(prior, (*prior[1:], None), strict=True):
        saved = row.candidate, row.holding
        endpoint = (following.candidate, following.holding) if following else current
        cutoff = _utc_timestamp(following.saved_at) if following else now
        issue = memory.comparison_issue(row, endpoint)
        status = "Later pair"
        if (not _utc_timestamp(row.saved_at) < cutoff <= now or saved not in verified or endpoint not in verified
                or any(_utc_timestamp(p.accepted) > cutoff for p in endpoint)):
            status = "Unverified"
            issue = "Check both original filing pairs, comparative figures and timestamps. No result is assigned."
        elif saved == endpoint:
            status = "Same reports"
        elif issue:
            status = "Not comparable"
        result.append(Interval(Comparison(row, endpoint, issue), following, status))
    return tuple(result)


@dataclass(frozen=True)
class Move:
    label: str
    start: str
    end: str
    candidate: Decimal
    holding: Decimal

    @property
    def spread(self):
        return self.candidate - self.holding


def _boundary(stamp, *, opening):
    day = _market_day(stamp)
    if not supported_year(day):
        return
    if trading_day(day) and (close_time(day) > stamp) == opening:
        return day
    return adjacent_session(day, 1 if opening else -1)


def _phase(days, reports):
    # A filing at or after the close first enters the next regular close.
    start, end = map(close_time, days)
    during = [ticker for ticker, stamp in reports if start <= stamp < end]
    if during:
        return "Filing · " + " and ".join(during)
    known = [ticker for ticker, stamp in reports if stamp < start]
    if len(known) == 1:
        return f"After {known[0]} only"
    return "After both filings" if known else "Before both filings"


def moves(interval, companies, checks, as_of, now):
    """Compare prices only. No trade, portfolio quantity or substituted date is assumed."""
    test = interval.test
    if tuple((c.ticker, c.sec_cik) for c in companies) != test.earlier.pair:
        return (), "The companies changed."
    paths = []
    for i, company in enumerate(companies):
        status = checks.get(test.earlier.pair[i])
        if not isinstance(status, Mapping):
            return (), f"{company.ticker} · Check the closing prices."
        prices, issue = checked_session_prices(company, status, as_of if i else status.get("close_date"), now)
        if issue:
            return (), f"{company.ticker} · {issue}"
        paths.append(prices)
    if paths[0].index[-1] != paths[1].index[-1]:
        return (), "Check both companies on the same closing date."
    first = _boundary(_utc_timestamp(test.earlier.saved_at), opening=True)
    last = (_boundary(_utc_timestamp(interval.following.saved_at), opening=False)
            if interval.following else _iso_date(paths[0].index[-1]))
    if not first or not last or first >= last or close_time(last) > now:
        return (), "Need two completed sessions inside the decision interval."
    dates = [first]
    while dates[-1] < last:
        dates.append(adjacent_session(dates[-1], 1))
    stamps = tuple(map(str, dates))
    if not all(matches_dates(path, stamps) for path in paths):
        return (), f"Need every matching close from {first} to {last}."

    def span(label, start, end):
        values = []
        for path in paths:
            a, b = Decimal(str(path[str(start)])), Decimal(str(path[str(end)]))
            values.append((b-a) * 100 / a)
        return Move(label, str(start), str(end), *values)

    rows = [span("Full interval", first, last)]
    if not test.issue:
        reports = [(p.ticker, _utc_timestamp(p.accepted)) for p in test.current]
        for label, windows in groupby(pairwise(dates), key=lambda pair: _phase(pair, reports)):
            group = list(windows)
            rows.append(span(label, group[0][0], group[-1][1]))
    return tuple(rows), ""


def _show_moves(st, item, companies, checks, profile, now, token):
    rows, issue = moves(item, companies, checks, profile.as_of, now)
    if issue:
        st.caption(f"Price comparison unavailable. {issue}")
        return
    a, b = item.test.earlier.pair
    header = ("Window", "From", "To", a[0], b[0], f"{a[0]} minus {b[0]}")
    cells = [(m.label, m.start, m.end, view.pct(m.candidate), view.pct(m.holding),
              view.pct(m.spread, unit=" pp")) for m in rows]
    st.html(view._wrap(view._table("Prices during this research decision", header, cells)))
    st.caption("Start at the first regular close strictly after the decision. End at the last close by the next "
               "decision or the latest checked close for an open question. Price changes exclude dividends. "
               "The full interval compounds changes. Spreads across windows do not add.")
    if item.test.issue:
        st.caption("A price lead cannot resolve the filing question. No filing windows assigned.")
    else:
        spread = round(rows[0].spread, 2)
        lead = (f"{a[0] if spread > 0 else b[0]} led by {abs(spread):,.2f} pp" if spread
                else "The price changes tied at display precision")
        st.text(f"{lead} over the full interval. Filing condition · {item.test.main}.")
        st.caption("A filing window ends at the first regular close strictly after SEC acceptance. Only windows "
                   "inside these dates appear. Other developments can affect both prices.")
    for key in (a, b):
        st.link_button(f"{key[0]} · Closing prices", checks[key]["price_url"], key=_scope(token, "prices", key))


def render(st, prior, current, records, companies, checks, profile, now, prefix):
    if not st.checkbox("Review earlier research decisions for this pair", key=prefix+"-history"):
        return
    pair = prior[-1].pair
    histories = [series(k, r, now) for k, r in zip(pair, records, strict=True)]
    verified = matched(*histories)
    intervals = replay(prior, current, verified, now)
    closed = [i for i in intervals if i.following and i.test.earlier.focus == pair[1][0]]
    switched = [i for i in closed if i.action == "Switched"]
    tested = [i for i in switched if not i.test.issue and i.test.main != "Missing measure"]
    if closed:
        st.caption(f"I put {pair[1][0]} ahead of {pair[0][0]} in {len(closed)} completed reviews. "
                   f"I switched to {pair[0][0]} in {len(switched)}. Of those switches, {len(tested)} had a "
                   f"verified later comparison and {sum(i.test.main == 'Newly met' for i in tested)} had a newly "
                   "met condition. Research priorities do not establish investment results or explain my choices.")
    rows = []
    for item in intervals:
        old, later = item.test.earlier, item.following
        condition = f"{old.metric} · {'above' if old.above else 'below'}"
        counter = f"{old.counter_metric} · {item.test.other}" if hasattr(old, "counter_metric") else "—"
        rows.append((old.saved_at[:10], old.focus, later.saved_at[:10] if later else "Today",
                     later.focus if later else "—", item.action, item.status, condition, item.test.main, counter))
    fields = ("Saved UTC", "First", "Next UTC", "Next focus", "Decision", "Reports", "Candidate vs holding",
              "Revisit condition", "Other case")
    st.html(view._wrap(view._table(TITLE, fields, rows)))
    st.caption("Each row ends at the next save for this pair. Only the open row uses today’s evidence. "
               "This history also rechecks the saved values and sources against up to three consecutive periods. "
               "A saved comparison can remain readable when its earlier filings can no longer be verified. "
               "Conditions are reasons to revisit a question. They are independent of the company chosen.")
    token = _scope(prefix, intervals, verified)
    index = st.selectbox("Inspect a research decision", range(len(rows)), index=max(0, len(rows)-2),
                         format_func=lambda n: f"{intervals[n].test.earlier.saved_at} · {rows[n][1]}", key=token)
    item = intervals[index]
    old, later = item.test.earlier, item.following
    st.text(f"Original reason · {old.why}\nReview by · {old.due} ET"
            + (f"\nEarlier lesson · {old.lesson}" if old.lesson else ""), width="stretch")
    challenge.recall(st, old, None if item.test.issue else item.test.current)
    if later:
        st.text(f"Next decision · {later.saved_at} · {later.why}\nNext lesson · {later.lesson}", width="stretch")
    if item.test.issue:
        st.caption(item.test.issue)
    else:
        from src.holdings_research_priority_ui import _table
        from src.holdings_priority_path import render_path
        snapshots = [("Original", (old.candidate, old.holding))]
        middle = render_path(st, item, verified, _scope(token, index, "path"))
        if middle:
            snapshots.append(("Between", middle))
        snapshots.append(("Next" if later else "Now", item.test.current))
        _table(st, snapshots, _scope(token, index), title="Reports behind the selected research decision")
    _show_moves(st, item, companies, checks, profile, now, _scope(token, index))
