"""Prepare for groups of owner-entered releases without inferring missing times or forecasts."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from src import holdings_events as events, holdings_expectations as forecasts, holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure, stock_values
from src.holdings_event_moves import first_event_close
from src.holdings_portfolio_tests import load_tests
from src.holdings_scenarios import _hold
from src.holdings_sessions import adjacent_session, close_time


@dataclass(frozen=True)
class Window:
    start: str
    through: str
    keys: tuple


def windows(active, now):
    """Keep maximal groups, so a later start must bring in at least one different holding."""
    today = events._market_day(now)
    by_day = defaultdict(list)
    unknown = []
    for key, record in active.items():
        day = _iso_date(record.report)
        if not today <= day < today + timedelta(days=30):
            continue
        close = first_event_close(day, record.session)
        if not close:
            unknown.append(key)
        elif close_time(close) > now:
            by_day[close].append(key)

    result = []
    days = sorted(by_day)
    for first in days:
        last = first
        for _ in range(4):
            last = adjacent_session(last, 1)
            if last is None:
                break
        if last is None:
            continue
        keys = tuple(key for day in days if first <= day <= last for key in by_day[day])
        if len(keys) >= 2 and (not result or not set(keys).issubset(result[-1].keys)):
            result.append(Window(str(first), str(last), keys))
    return result, unknown


def _coverage(entries, active, now):
    by_key = defaultdict(list)
    for row in entries:
        key = row.ticker, row.sec_cik
        if key in active and row.end == active[key].period and _utc_timestamp(row.saved_at) <= now:
            by_key[key].append(row)
    return by_key


def _conflict(rows):
    return len({r.start for r in rows}) > 1


def _gap(rows):
    if not rows or _conflict(rows):
        return "No usable lock"
    if not any(r.review_when for r in rows):
        return "No dollar rule"
    return "Rule saved"


def _figure(rows, income):
    if _conflict(rows):
        return "Check start dates"
    for row in rows:
        if (row.basis in forecasts._INCOME) == income:
            return (f"{forecasts._BASES[row.basis]} · {view.exact_usd(Decimal(row.usd))} · "
                    f"{forecasts._review_rule(row)}")
    return "No lock"


def _linked_rule(link, rows):
    if _conflict(rows):
        return "Check start dates"
    if link.test.startswith("Operating margin"):
        return "No direct dollar measure"
    for row in rows:
        if (row.basis in forecasts._INCOME) == link.test.startswith("Net income"):
            if row.start != link.start:
                return "Different start"
            if row.basis in forecasts._INCOME and row.basis != "NetIncomeLoss":
                return "Different income definition"
            return forecasts._review_rule(row)
    return "No matching lock"


def _shared(st, root, profile, window, active, locks, now, prefix):
    if not profile.confirmed:
        st.caption("Confirm positions to connect saved business tests.")
        return
    try:
        plans, _, _ = load_tests(root, profile, now)
    except (ValueError, OSError, RecursionError):
        st.caption("Saved portfolio tests unavailable. Check Business review.")
        return
    linked = {}
    for ref, plan in plans.items():
        links = tuple(link for link in plan.links
                      if link.identity in window.keys and link.end == active[link.identity].period)
        if len(links) >= 2:
            linked[ref] = links
    if not linked:
        st.caption("No shared test matches two or more scheduled holdings and period ends in this window.")
        return
    ref = st.selectbox("Shared question for these reports", list(reversed(linked)), key=prefix+"-shared",
                       format_func=lambda k: f"{plans[k].event} · {plans[k].saved_at[:10]}")
    plan = plans[ref]
    st.text(f"{plan.question}\n{len(linked[ref])} of {len(plan.links)} links in this window · "
            f"Review {plan.review_by} ET", width="stretch")
    fields = ("Holding", "Role", "Original test", "Period", "Rule for that measure")
    rows = [(link.ticker, link.role, link.test, f"{link.start} to {link.end}", _linked_rule(link, locks[link.identity]))
            for link in linked[ref]]
    st.html(view._wrap(view._table("Business tests across upcoming earnings", fields, rows)))
    st.caption("A dollar rule may miss a change in direction. Check the underlying test against direct filings.")
    st.button("Review this shared question", key=prefix+"-open-"+ref, on_click=st.session_state.update,
              args=({"hp-section": "Business review", "hp-portfolio-focus": (profile.revision, ref, None)},))


def render_clusters(st, root, profile, result, active, entries, now, groups, unknown):
    prefix = _scope("release-windows", profile.revision, tuple(active.values()), groups)
    if not st.checkbox("Check forecast gaps across five trading sessions", key=prefix):
        return
    st.caption("First closes for scheduled reports over the next 30 days. Each window counts each holding once. "
               "Overlapping windows are alternatives and cannot be added together.")
    if unknown:
        st.text("Timing unresolved · Outside the windows · " + ", ".join(key[0] for key in unknown))
    if entries is None:
        st.caption("Forecast coverage unavailable. Verify saved estimates in Financials.")
        return
    locks = _coverage(entries, active, now)
    values = {} if _hold(result) else stock_values(result["positions"])

    def weight(keys):
        return view.pct(stock_exposure(values, (k[0] for k in keys))[1], signed=False) if values else "—"

    rows, gaps = [], []
    for group in groups:
        missing = [k for k in group.keys if _gap(locks[k]) == "No usable lock"]
        no_rule = [k for k in group.keys if _gap(locks[k]) == "No dollar rule"]
        rows.append((group.start, group.through, ", ".join(k[0] for k in group.keys), weight(group.keys),
                     weight(missing), weight(no_rule)))
        gaps.append(sum(values[k[0]] for k in missing + no_rule) if values else 0)
    fields = ("First close", "Through", "Holdings", "Stock weight", "No usable lock", "Locked without any rule")
    st.html(view._wrap(view._table("Five-session earnings exposure", fields, rows)))
    st.caption("The two gaps are separate shares of all stocks. One locked figure with a dollar rule removes a "
               "holding from both gaps. Review both figures below. Conflicting start dates count as unusable.")
    selected = st.selectbox("Review a five-session window", [w.start for w in groups], key=prefix+"-window",
                            index=gaps.index(max(gaps)), help="Starts with the largest combined gap when priced.")
    window = next(w for w in groups if w.start == selected)
    rows = []
    for key in window.keys:
        event = active[key]
        close = first_event_close(_iso_date(event.report), event.session)
        locked = locks[key]
        rows.append((key[0], str(close), weight([key]), event.period, _figure(locked, False), _figure(locked, True),
                     "Closed to new locks" if event.period <= str(now.date()) else "Before quarter end"))
    fields = ("Holding", "First close", "Weight", "Period end", "Revenue", "Income", "Forecast timing · UTC")
    st.html(view._wrap(view._table("Forecasts for these releases", fields, rows)))
    for key in window.keys:
        event = active[key]
        if not locks[key] and event.period > str(now.date()):
            st.button(f"Prepare {key[0]} forecast ending {event.period}", key=prefix+"-draft-"+key[1],
                      on_click=st.session_state.update, args=({"hp-section": "Financials", "hp-expectations": True,
                                                              "hp-calendar-draft": (profile.revision, event)},))
    _shared(st, root, profile, window, active, locks, now, _scope(prefix, selected))
