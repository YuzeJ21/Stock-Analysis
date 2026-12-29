"""Local regular-session moves around US earnings dates and SEC acceptance times."""
from dataclasses import dataclass
from datetime import date, time
from hashlib import sha256
from math import fsum

from src import holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_analytics import _prices, checked_session_prices
from src.holdings_events import SESSIONS, _MARKET, _market_day
from src.holdings_profile import position_windows
from src.holdings_sessions import (
    adjacent_session, close_time, matches_dates, supported_year, trading_day,
)


@dataclass(frozen=True)
class EventMove:
    reason: str = ""
    start: str = ""
    end: str = ""
    opening: float | None = None
    closing: float | None = None
    change: float | None = None
    spy: float | None = None
    qqq: float | None = None
    dates: tuple[str, ...] = ()


def _measured(prices, funds, days, now):
    if not days[-1]:
        return EventMove("Outside the supported US calendar.")
    if close_time(days[-1]) > now:
        return EventMove(f"Waiting for the {days[-1]} close.")
    stamps = tuple(str(day) for day in days)
    start, end = stamps[0], stamps[-1]

    if not matches_dates(prices, stamps):
        return EventMove(f"Missing or inconsistent closes from {start} to {end}.")
    opening, closing = float(prices[start]), float(prices[end])
    change = (closing / opening - 1) * 100

    def gap(symbol):
        fund = funds.get(symbol)
        if matches_dates(fund, stamps):
            return change - (float(fund[end]) / float(fund[start]) - 1) * 100

    return EventMove(start=start, end=end, opening=opening, closing=closing, change=change,
                     spy=gap("SPY"), qqq=gap("QQQ"), dates=stamps)


def first_event_close(day, timing):
    """First regular close shared by the forward calendar and the historical comparison."""
    if not day or timing not in SESSIONS[1:] or not trading_day(day):
        return None
    return adjacent_session(day, 1) if timing == "After close" else day


def event_moves(position, report, timing, status, benchmarks, *, positions_as_of, now):
    """The first and fifth closes share a baseline. No return is inferred from a filing date."""
    def held(reason):
        return (EventMove(reason),) * 2

    day = _iso_date(report)
    if not day or not supported_year(day):
        return held("Outside the supported US calendar.")
    if day > _market_day(now):
        return held("Waiting for the release date.")
    if timing not in SESSIONS[1:]:
        return held("Check the release timing.")
    if not trading_day(day):
        return held("The entered date is not a US trading day.")
    prices, issue = checked_session_prices(position, status, positions_as_of, now)
    if issue:
        return held(issue)
    first = first_event_close(day, timing)
    start = adjacent_session(first, -1) if first else None
    if not start:
        return held("Outside the supported US calendar.")
    days = [start, first]
    for _ in range(4):
        days.append(adjacent_session(days[-1], 1))
        if not days[-1]:
            break
    funds = {k: _prices(benchmarks.get(k, ()), now.date()) for k in ("SPY", "QQQ")}
    return _measured(prices, funds, days[:2], now), _measured(prices, funds, days, now)


@dataclass(frozen=True)
class EventContribution:
    sheet: str
    issuer_usd: float
    others_usd: float
    issuer_pp: float
    change: float


def contribution_parts(history, key, move, checks, *, now):
    """Compare only recorded, unchanged shares. A later position sheet cannot supply an opening."""
    if not move.dates:
        return None, move.reason or "The stock comparison is unavailable."
    window = position_windows(history, {key: {"start": move.start, "end": move.end}})[key]
    sheet = window["opening"]
    if not sheet or not sheet.confirmed:
        return None, f"No confirmed position sheet for the {move.start} opening close."
    if key not in {p.identity for p in sheet.positions}:
        return None, "The reporting issuer was absent from the opening sheet."
    if window["changes"]:
        return None, f"Recorded shares changed on {window['changes'][0][0]}."
    effective = {s.as_of: s for s in history if move.start < s.as_of <= move.end}
    if any(not s.confirmed for s in effective.values()):
        return None, "An unconfirmed position sheet falls inside this interval."

    values, gains = [], {}
    for position in sheet.positions:
        prices, issue = checked_session_prices(position, checks.get(position.identity), sheet.as_of, now)
        if issue or not matches_dates(prices, move.dates):
            return None, f"{position.ticker} · " + (issue or "Missing matching closes.")
        opening, closing = float(prices[move.start]), float(prices[move.end])
        if position.identity == key and (opening, closing) != (move.opening, move.closing):
            return None, "The reporting stock's prices have changed. Reopen the comparison."
        values.append(position.shares * opening)
        gains[position.identity] = position.shares * (closing - opening)
    return (sheet.as_of, fsum(values), gains), None


def event_contribution(history, key, move, checks, *, now):
    parts, issue = contribution_parts(history, key, move, checks, now=now)
    if issue:
        return None, issue
    sheet, total, gains = parts
    others = fsum(g for k, g in gains.items() if k != key)
    return EventContribution(sheet, gains[key], others, gains[key] / total * 100,
                             fsum(gains.values()) / total * 100), None


def _amount(value):
    return f"${value:,.2f}" if value >= 1 else f"${value:.5g}"


def filing_window(anchor):
    """Anchor a filing comparison to the SEC acceptance instant, independently of publication."""
    accepted = _utc_timestamp(anchor["accepted_at"])
    day, session = _acceptance_session(accepted)
    return day, session, f'{anchor["form"]} accepted {accepted.astimezone(_MARKET):%H:%M:%S}'


def _acceptance_session(accepted):
    accepted = accepted.astimezone(_MARKET)
    if accepted >= close_time(accepted.date()):
        session = "After close"
    elif accepted.time() < time(9, 30):
        session = "Before open"
    else:
        session = "During trading"
    return str(accepted.date()), session


def _move_cells(move):
    return (f"{move.start} · {_amount(move.opening)}", f"{move.end} · {_amount(move.closing)}",
            view.pct(move.change), view.pct(move.spy, unit=" pp"), view.pct(move.qqq, unit=" pp"))


def render_estimate_moves(st, issuer, accepted, status, benchmarks, *, positions_as_of, now):
    """Use the 10-Q supporting the estimate comparison, never a nearby 8-K or scheduled date."""
    day, session = _acceptance_session(accepted)
    moves = event_moves(issuer, day, session, status, benchmarks, positions_as_of=positions_as_of, now=now)
    render_filing_moves(st, issuer, "10-Q", accepted, moves)


def render_filing_moves(st, issuer, form, accepted, moves):
    day, session = _acceptance_session(accepted)
    stamp = f"SEC accepted this {form} on {day} at {accepted.astimezone(_MARKET):%H:%M:%S} ET · {session}"
    if moves[0].reason and moves[0].reason == moves[1].reason:
        st.caption(f"{stamp} · Price comparison unavailable. {moves[0].reason}")
        return
    st.caption(stamp)
    rows = []
    for label, move in zip(("1 session", "5 sessions"), moves, strict=True):
        if move.reason:
            st.caption(f"{label} · {move.reason}")
        else:
            rows.append((label, *_move_cells(move)))
    if rows:
        columns = ("Window", "From · USD", "To · USD", "Move", "vs SPY", "vs QQQ")
        st.html(view._wrap(view._table(f"{issuer.ticker} · {form} price moves", columns, rows)))
        st.caption("The earnings announcement may have come earlier. Closing prices also reflect other news. "
                   "Fund gaps are in percentage points over the same dates. A dash means missing fund data.")


def render_contributions(st, available, history, checks, now, *, title="Portfolio moves over the same dates"):
    rows = []
    for key, label, move in available:
        name = f"{key[0]} · {label}"
        result, issue = event_contribution(history, key, move, checks, now=now)
        if issue:
            st.caption(f"{name} · {issue}")
            continue
        rows.append((name, f"{move.start} → {move.end}", result.sheet, view.money(result.issuer_usd, signed=True),
                     view.money(result.others_usd, signed=True), view.pct(result.issuer_pp, unit=" pp"),
                     view.pct(result.change)))
    if rows:
        labels = ("Event", "Closes", "Opening sheet", "Stock · USD", "Others · USD", "Stock contribution",
                  "Portfolio move")
        st.html(view._wrap(view._table(title, labels, rows)))
        st.caption("Each row holds shares fixed at the confirmed opening quantities. The stock’s dollar change "
                   "divided by all stocks’ opening value gives its contribution in percentage points. "
                   "Cash, trades and dividends are excluded. Overlapping rows cannot be added.")


def _render_windows(st, requests, positions, checks, benchmarks, profile, now, *, filing=False):
    title = "Price moves around SEC acceptance" if filing else "Price moves around earnings"
    st.markdown(f"**{title}**")
    rows, gaps, available = [], [], []
    for key, (stamp, timing, origin) in requests.items():
        moves = event_moves(positions[key], stamp, timing, checks.get(key), benchmarks,
                            positions_as_of=profile.as_of, now=now)
        if moves[0].reason == moves[1].reason and moves[0].reason:
            gaps.append(f"{key[0]} · {stamp} · {moves[0].reason}")
            continue
        for label, move in zip(("1 session", "5 sessions"), moves, strict=True):
            if move.reason:
                gaps.append(f"{key[0]} · {label} · {move.reason}")
            else:
                available.append((key, label, move))
                rows.append((f"{key[0]} · {label}", f"{origin} · {stamp} · {timing}", *_move_cells(move)))
    if rows:
        labels = ("Holding", "Event · ET", "From · USD", "To · USD", "Move", "vs SPY", "vs QQQ")
        st.html(view._wrap(view._table(title, labels, rows)))
        st.caption("Before-open and intraday events use the previous close. Events at or after the close use "
                   "that day’s close. Each move ends at the first or fifth regular close. The fund columns show "
                   "stock return minus fund return in percentage points over identical dates. A dash means "
                   "a fund lacks matching data.")
        st.caption("These USD closing-price moves include other market news and exclude dividends. "
                   "Yahoo adjustment history is unverified.")
    for message in gaps:
        st.caption(message)
    if available and st.checkbox("Show portfolio contribution over the same dates", key="hp-event-contribution"):
        render_contributions(st, available, profile.history, checks, now)


def render_event_moves(st, profile, dates, checks, benchmarks, summaries, now, *, filings):
    positions = {p.identity: p for p in profile.positions}
    if filings and st.checkbox("Compare closes around SEC results filings", key="hp-filing-moves"):
        st.caption(f"{len(filings)} of {len(positions)} holdings have a verified Item 2.02 filing time. "
                   "The latest linked filing may follow the earnings announcement. A Form 8-K/A is an amendment.")
        windows = {key: filing_window(anchor) for key, anchor in filings.items()}
        _render_windows(st, windows, positions, checks, benchmarks, profile, now, filing=True)
        return
    today = _market_day(now)
    requests, conflicts = {}, {}
    for key in positions:
        event = dates.get(key)
        if not event or event.report > str(today):
            continue
        release = summaries.get(key)
        if release and str(release["end"]) == event.period and str(release["released"]) != event.report:
            conflicts[key] = (f"{key[0]} · Your disclosure lists {release['released']}, while the scheduled "
                              f"date was {event.report}. Check the actual date and time below.")
            continue
        requests[key] = event.report, event.session, "Scheduled date"

    if st.checkbox("Review an actual earnings release", key="hp-release-review"):
        key = st.selectbox("Reporting stock", list(positions), format_func=lambda k: k[0], key="hp-release-company")
        scope = sha256(repr((key, profile.revision, dates.get(key))).encode()).hexdigest()[:20]
        st.caption("Use the date and timing on the issuer’s results announcement. This comparison stays in "
                   "this session and leaves your scheduled date unchanged.")
        if disclosure := summaries.get(key):
            st.link_button(f"Your saved disclosure · {disclosure['released']}", disclosure["history"][-1]["source"],
                           key="hp-release-source-" + scope)
        left, right = st.columns(2)
        actual = left.date_input("Actual release date (ET)", value=None, min_value=date(2025, 1, 1), max_value=today,
                                 key="hp-release-date-" + scope)
        timing = right.selectbox("Actual release timing (ET)", SESSIONS, key=f"hp-release-session-{scope}-{actual}",
                                 disabled=actual is None)
        if actual:
            requests.pop(key, None)
            if timing in SESSIONS[1:]:
                requests[key] = str(actual), timing, "Owner-entered release"
                conflicts.pop(key, None)
            else:
                st.caption("Choose the release timing to compare completed closes.")
    for message in conflicts.values():
        st.caption(message)
    if not requests:
        return
    if any(origin == "Scheduled date" for _, _, origin in requests.values()):
        st.caption("Scheduled dates can change. Confirm the release date and time with the issuer.")
    _render_windows(st, requests, positions, checks, benchmarks, profile, now)
