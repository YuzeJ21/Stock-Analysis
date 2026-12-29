"""Separate overlapping business links, model sensitivity and observed shortfalls."""
from dataclasses import dataclass
from math import fsum

from src import holdings_benchmarks, holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_adjusted_moves import adjusted_windows, describe_fit, points
from src.holdings_analytics import analyze_holdings
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_values, stock_exposure
from src.holdings_drivers import reviewed_business_groups
from src.holdings_risk import assumption_groups
from src.holdings_scenarios import scenario_weight
from src.holdings_sessions import close_time


def categories(names, results, threshold):
    names = set(names)
    measured = names.intersection(results)
    flagged = {n for n in measured if results[n].drop >= threshold}
    return flagged, measured - flagged, names - measured


@dataclass(frozen=True)
class Shortfall:
    index: int
    day: str
    known: bool
    flagged: float
    other: float
    uncovered: float
    outside: float
    portfolio: float


def missed_days(window, groups, results, threshold):
    linked = {link.ticker for g in groups for link in g.links}
    sets = (*categories(linked, results, threshold), window.stocks.keys()-linked)
    saved = max(_utc_timestamp(g.saved_at) for g in groups)
    days = []
    for i, basket in enumerate(window.basket):
        if basket.gap >= 0:
            continue
        effects = [fsum(window.weights[n][i] * window.stocks[n].moves[i].gap for n in names) for names in sets]
        known = saved < close_time(_iso_date(window.dates[63+i]))
        days.append(Shortfall(i, window.dates[64+i], known, *effects, basket.gap))
    return sorted(days, key=lambda d: (d.flagged, d.day))


def _weights(st, keys, values, groups, results, decline):
    memberships = {}
    for index, group in enumerate(groups, 1):
        st.text(f"#{index} · {group.event} · Saved {group.saved_at}", width="stretch")
        for link in group.links:
            memberships.setdefault(link.identity, set()).add(index)
    rows = []
    def row(label, members):
        names = {key[0] for key in members}
        weights = [scenario_weight(stock_exposure(values, nameset)[1])
                   for nameset in (names, *categories(names, results, decline))]
        return label, *weights
    for label, members in assumption_groups(keys, memberships).items():
        rows.append(row(label, members))
    rows.append(row("Linked total", memberships))
    fields = ("Membership", "All stocks in row", "Flagged", "Below threshold", "Unmeasured")
    st.html(view._wrap(view._table("Business links and model exposure", fields, rows)))
    st.caption("Each stock appears in one membership row. Linked total counts the selected groups once, "
               "excluding unlinked stocks. Each percentage uses the full current stock portfolio. "
               "Missing or unsupported models remain unmeasured.")
    return memberships


def _sessions(st, window, groups, memberships, results, decline, values, token):
    days = missed_days(window, groups, results, decline)
    if not days:
        st.caption("No portfolio shortfalls in these 21 sessions.")
        return
    after = [d for d in days if d.known]
    st.caption(f"Of {len(days)} portfolio shortfalls, {len(after)} started after all selected links were saved. "
               f"On {sum(d.flagged < -1e-10 for d in after)} of those, today’s linked and flagged stocks "
               "contributed a negative gap in total. The rate assumption is retrospective. "
               "The prices cannot establish that financing conditions or the business events caused a move.")
    fields = ("Session", "Links known at start", "Linked flagged", "Linked below threshold", "Linked unmeasured",
              "Outside links", "Portfolio gap")
    rows = [(d.day, "Yes" if d.known else "No", *(points(v) for v in
             (d.flagged, d.other, d.uncovered, d.outside, d.portfolio))) for d in days]
    st.html(view._wrap(view._table("Portfolio shortfalls by exposure", fields, rows)))
    labels = {key[0]: " + ".join(f"#{i}" for i in sorted(ids)) for key, ids in memberships.items()}
    flagged, _, _ = categories(labels, results, decline)
    selected = st.selectbox("Trace the gap by exposure, largest flagged drag first",
                            [d.day for d in days], key=token+"-day")
    day = next((d for d in days if d.day == selected), None)
    if not day:
        return
    i = day.index
    rows, affected = [], set()
    for name, stock in window.stocks.items():
        m = stock.moves[i]
        weight = window.weights[name][i]
        if name in flagged and m.gap < 0:
            affected.add(name)
        scenario = results.get(name)
        status = ("Unmeasured" if not scenario else "Flagged" if scenario.drop >= decline else "Below threshold")
        rows.append((name, labels.get(name, "Outside"), status,
                     view.pct(-scenario.drop) if scenario else "—", view.pct(weight*100, signed=False),
                     view.pct(m.actual), view.pct(m.fitted), points(weight*m.gap)))
    fields = ("Holding", "Links", "Rate test", "Scenario EV change", "Prior weight", "Actual", "Fitted", "Contribution")
    st.html(view._wrap(view._table(f"Exposures on {day.day}", fields, rows)))
    weight = scenario_weight(stock_exposure(values, affected)[1])
    st.text(f"Linked, flagged and below fit on {day.day} · {', '.join(sorted(affected)) or 'None'} "
            f"· {weight} of today’s stocks.")
    st.caption("This last weight uses current closes. Dated contributions use prior closing weights and sum to the "
               "portfolio gap before rounding. A zero contribution from an unmeasured model group says nothing "
               "about the missing valuations.")


def render_overlap(st, root, profile, checks, now, summaries, results, decline, basket, token, *, equity=None):
    funds, sources = holdings_benchmarks.benchmark_review(profile_key="local", project_root=root, today=now.date())
    result = analyze_holdings(profile.positions, checks, today=now.date(), positions_as_of=profile.as_of,
                              benchmarks=funds)
    if result["positions"] != basket["positions"] or result["as_of"] != basket["as_of"]:
        st.caption("The closing weights changed. Reopen the rate comparison.")
        return
    windows, issues = adjusted_windows(result, checks, funds, now=now)
    keys = tuple(p.identity for p in profile.positions)
    values = stock_values(result["positions"])
    groups = reviewed_business_groups(
        st, root, profile, summaries, keys, now, prefix=token+"-links",
        inputs=(results, decline, values, result["as_of"], windows, equity),
        explanation="Compare current membership with the hypothetical EV declines above and, where available, "
                    "daily shortfalls against an earlier fund fit. Link membership alone cannot establish a loss.")
    if groups is None:
        return
    if not groups:
        st.caption("Select a business assumption with current disclosures. Review the links in Financials.")
        return
    memberships = _weights(st, keys, values, groups, results, decline)
    from src.holdings_dcf_demand import render as render_demand
    render_demand(st, groups, memberships, values, results, decline, token, equity=equity)
    if not categories((k[0] for k in memberships), results, decline)[0]:
        st.caption("No linked stock with a measured model reached the selected decline.")
        return
    for issue in issues:
        st.caption(issue)
    if not windows:
        return
    symbol = st.selectbox("Fund for this exposure review", list(windows), key=token+"-fund")
    if symbol not in windows:
        return
    window = windows[symbol]
    describe_fit(st, window, symbol, profile.as_of)
    for source in sources:
        if source.startswith(symbol):
            st.caption(source)
    _sessions(st, window, groups, memberships, results, decline, values, _scope(token, symbol, groups, window))
