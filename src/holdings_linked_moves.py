"""Compare linked stocks around each checked 10-Q, grouping filings with the same first close."""
from collections import defaultdict
from math import fsum

from src import holdings_event_moves as moves, holdings_review as view
from src.company_sec_online_preview import _iso_date
from src.holding_disclosures import original_period_filing
from src.holdings_benchmarks import benchmark_review
from src.holdings_business_history import _scope


def _groups(plan, readings, context):
    groups = defaultdict(dict)
    for link in plan.links:
        observation = readings[link.ticker][0]
        if not observation:
            continue
        anchor = original_period_filing(context["inventories"][link.identity], link.end)
        if not anchor or anchor["form"] != "10-Q":
            continue
        day, timing, _ = moves.filing_window(anchor)
        first = moves.first_event_close(_iso_date(day), timing)
        if first:
            groups[first.isoformat()][link.identity] = anchor
    return groups


def _remaining(first, fifth):
    if first.reason or fifth.reason or first.start != fifth.start or first.dates != fifth.dates[:2]:
        return
    return moves.EventMove(start=first.end, end=fifth.end, opening=first.closing, closing=fifth.closing,
                           change=(fifth.closing / first.closing - 1)*100, dates=fifth.dates[1:])


def _parts(history, move, reporters, linked, checks, now):
    anchor = next(iter(reporters))
    split, issue = moves.contribution_parts(history, anchor, move, checks, now=now)
    if issue:
        return None, issue
    sheet, total, gains = split
    if not set(reporters) <= gains.keys():
        return None, "Not every reporting company was in the opening sheet."
    others = set(linked) - set(reporters)
    groups = (set(reporters), others & gains.keys(), gains.keys() - set(linked))
    contributions = [fsum(gains[key] for key in group) / total * 100 if group else None for group in groups]
    return (sheet, *contributions, fsum(gains.values()) / total * 100, others-gains.keys()), ""


def _path_rows(st, profile, reporters, links, checks, funds, now):
    anchor = next(iter(reporters.values()))
    day, timing, _ = moves.filing_window(anchor)
    rows, windows = [], {}
    for link in links:
        name = link.ticker
        path = moves.event_moves(link, day, timing, checks.get(link.identity), funds,
                                 positions_as_of=profile.as_of, now=now)
        windows[link.identity] = path
        role = "Filed" if link.identity in reporters else "Other linked"
        for label, move in zip(("First close", "Fifth close"), path, strict=True):
            if move.reason:
                st.caption(f"{name} · {label} · {move.reason}")
            else:
                rows.append((name, role, label, *moves._move_cells(move)))
    if rows:
        fields = ("Company", "Role", "Window", "From · USD", "To · USD", "Move", "vs SPY", "vs QQQ")
        st.html(view._wrap(view._table("Linked stock moves around the same filing", fields, rows)))
        st.caption("Fund columns show the stock return less the fund return in percentage points on identical "
                   "dates. A dash means matching fund prices are unavailable. These stock moves do not assume ownership.")
    return windows


def _portfolio(st, profile, windows, reporters, checks, now):
    first, fifth = windows[next(iter(reporters))]
    intervals = (("First session", first), ("Following four", _remaining(first, fifth)), ("All five", fifth))
    rows = []
    for label, move in intervals:
        if not move or move.reason:
            continue
        parts, reason = _parts(profile.history, move, reporters, windows, checks, now)
        if reason:
            st.caption(f"{label} · Portfolio attribution unavailable. {reason}")
            continue
        sheet, filed, linked, rest, total, absent = parts
        if absent:
            names = ", ".join(sorted(k[0] for k in absent))
            st.caption(f"{label} · Absent from the opening position sheet · {names}.")
        rows.append((label, f"{move.start} → {move.end}", sheet,
                     *(view.pct(v, unit=" pp") for v in (filed, linked, rest)), view.pct(total)))
    if rows:
        fields = ("Window", "Closes", "Opening sheet", "Filed", "Other linked", "Remaining stocks", "All stocks")
        st.html(view._wrap(view._table("Filing window contributions", fields, rows)))
        st.caption("Each group’s dollar change is divided by all stocks’ opening value for that row. "
                   "Shares must stay fixed for its full interval. A dash means no positions in that group. "
                   "The following four sessions have a different starting value. Do not add the rows.")


def render_moves(st, root, profile, plan, readings, context, prefix):
    groups = _groups(plan, readings, context)
    token = _scope(prefix, tuple(result.evidence if result else None for result, _ in readings.values()))
    if not groups or not st.checkbox("How did linked holdings move around each 10-Q?", key=token+"-moves"):
        return
    for day, companies in sorted(groups.items()):
        for key, anchor in companies.items():
            filed, timing, label = moves.filing_window(anchor)
            st.text(f"{key[0]} · {filed} · {label} ET · {timing} · First close {day}")
            st.link_button(f"{key[0]} · Inspect 10-Q for {anchor['period_end']}", anchor["source_url"],
                           key=_scope(token, key, "filing"))
    missing = set(plan.identities) - set().union(*groups.values())
    if missing:
        st.caption("No checked 10-Q comparison for " + ", ".join(sorted(k[0] for k in missing)) +
                   ". These companies can still have independent stock prices.")
    choice = st.selectbox("First close after filing", sorted(groups),
                          format_func=lambda k: k+" · "+", ".join(key[0] for key in groups[k]), key=token+"-first")
    reporters = groups[choice]
    now, checks = context["now"], context["checks"]
    funds, sources = benchmark_review(profile_key="local", project_root=root, today=now.date())
    windows = _path_rows(st, profile, reporters, plan.links, checks, funds, now)
    if sources:
        with st.expander("Fund sources for the filing comparison"):
            for source in sources:
                st.text(source, width="stretch")
    if len(reporters) > 1:
        st.caption("Multiple filings share the first close. Their contributions are grouped together.")
    other = []
    for day, group in groups.items():
        if day == choice:
            continue
        start, end = sorted((_iso_date(day), _iso_date(choice)))
        for _ in range(4):
            start = moves.adjacent_session(start, 1)
            if start is None:
                break
            if start == end:
                other.extend(key[0] for key in group)
                break
    if other:
        st.caption(f"Overlapping five-session windows · {', '.join(other)}. Some of the same returns appear in both.")
    _portfolio(st, profile, windows, reporters, checks, now)
    st.caption("The clock starts at SEC acceptance. An earnings release may have come earlier. Other news and "
               "shared market moves can affect these prices. Price changes cannot establish causation or settle "
               "the business test. Cash, trades and dividends are excluded. Price adjustment history is unverified.")
