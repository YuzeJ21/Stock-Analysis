"""Compare unheld alternatives on the same dates defined solely by the existing portfolio."""
from collections.abc import Mapping
from statistics import mean

from src import holdings_review as view
from src.holdings_adjusted_moves import adjusted_windows, describe_fit, fit_stock, points, portfolio_detail, weighted_move
from src.holdings_analytics import analyze_holdings, checked_session_prices
from src.holdings_benchmarks import benchmark_review
from src.holdings_business_history import _scope
from src.holdings_scenarios import _hold
from src.holdings_sessions import matches_dates


def compare_candidates(window, companies, checks, now):
    fits, issues = {}, []
    for company in companies:
        key = company.ticker, company.sec_cik
        status = checks.get(key)
        as_of = status.get("close_date") if isinstance(status, Mapping) else None
        prices, reason = checked_session_prices(company, status, as_of, now)
        if reason or as_of != window.dates[-1] or not matches_dates(prices, window.dates):
            issue = reason or f"Need 85 matching post-split closes ending {window.dates[-1]}."
            issues.append(f"{company.ticker} · {issue}")
            continue
        fit = fit_stock(prices.iloc[-85:], window.fund)
        if fit is None:
            issues.append(f"{company.ticker} · The fit produced an invalid daily return.")
        else:
            fits[company.ticker] = fit
    return fits, issues


def _instead(window, candidate, held, i):
    """One day only, with the same starting dollars for the two companies."""
    return weighted_move(window.stocks | {held: candidate}, window.weights, i)


def substitution(window, candidate, held, i):
    result = _instead(window, candidate, held, i)
    return result.actual, result.gap


def _candidate_row(name, fit, days):
    below = [i for i in days if fit.moves[i].gap < 0]
    other = [m.gap for i, m in enumerate(fit.moves) if i not in days]
    return (name, f"{len(below)} of {len(days)}",
            f"{sum(fit.moves[i].actual < 0 for i in days)} of {len(days)}",
            points(mean(fit.moves[i].gap for i in days)), points(mean(other)) if other else "—",
            points(min(fit.moves[i].gap for i in days)))


def _transitions(basket, moves):
    """Separate changes in fit from changes in the sign of the actual return."""
    pairs = tuple(zip(basket, moves, strict=True))
    resolved = tuple(i for i, (a, b) in enumerate(pairs) if a.gap < 0 <= b.gap)
    persistent = tuple(i for i, (a, b) in enumerate(pairs) if a.gap < 0 and b.gap < 0)
    new = tuple(i for i, (a, b) in enumerate(pairs) if b.gap < 0 <= a.gap)
    clear = tuple(i for i, (a, b) in enumerate(pairs) if a.gap >= 0 and b.gap >= 0)
    losses = tuple(i for i, (a, b) in enumerate(pairs) if b.actual < 0 <= a.actual)
    return resolved, persistent, new, clear, losses


def _tradeoffs(st, window, held, fits, alternatives, token):
    rows, events = [], {}
    for name, moves in alternatives.items():
        groups = _transitions(window.basket, moves)
        _, _, new, _, losses = groups
        rows.append((name, *(len(g) for g in groups), points(min((moves[i].gap for i in new), default=None))))
        for i in sorted(set(new) | set(losses)):
            cause = "New shortfall and loss" if i in new and i in losses else (
                "New shortfall" if i in new else "New loss")
            label = f"{name} · {window.dates[64+i]} · {cause}"
            events[label] = (i not in new, moves[i].gap if i in new else moves[i].actual, name, i)
    cols = ("Candidate", "Resolved", "Still below fit", "New shortfalls", "Neither below fit",
            "New loss days", "Worst new gap")
    st.html(view._wrap(view._table(f"All 21 days in place of {held}", cols, rows)))
    st.caption("The four shortfall counts cover all 21 sessions. A new shortfall means the original portfolio "
               "met or beat its fit and the alternative fell short. New loss days count a switch from a flat "
               "or positive portfolio return to a decline, whether or not it fell short of its fit.")
    if not events:
        return
    ordered = sorted(events, key=events.get)
    label = st.selectbox("Inspect new shortfalls and losses, largest new shortfall first", ordered,
                         key=_scope(token, held, ordered))
    if label not in events:
        return
    _, _, name, i = events[label]
    weight = view.pct(window.weights[held][i] * 100, signed=False)
    cases = ((held, window.stocks[held].moves[i]), (name, fits[name].moves[i]),
             ("Original portfolio", window.basket[i]), (f"Portfolio with {name}", alternatives[name][i]))
    rows = [(company, view.pct(m.actual), view.pct(m.fitted), points(m.gap)) for company, m in cases]
    st.caption(f"{window.dates[63+i]} close · {held} supplied {weight} of stock value for this comparison.")
    st.html(view._wrap(view._table(f"Alternative on {window.dates[64+i]}", ("Case", "Actual", "Fitted", "Gap"), rows)))


def _alternatives(st, window, fits, days, token):
    held = st.selectbox("Compare at this holding’s prior weight", list(window.stocks), index=None,
                        key=token+"-reference")
    if held not in window.stocks:
        return
    alternatives = {name: tuple(_instead(window, fit, held, i) for i in range(len(window.basket)))
                    for name, fit in fits.items()}
    st.caption(f"Replace only {held} at each prior close’s weight for one day. Each candidate uses its own fit. "
               "The original holdings reset every day. A narrower gap can coincide with a lower return.")
    if days:
        rows = []
        for name, moves in alternatives.items():
            rows.append((name, sum(moves[i].gap < 0 for i in days), sum(moves[i].actual < 0 for i in days),
                         points(mean(moves[i].gap - window.basket[i].gap for i in days)),
                         points(mean(moves[i].actual - window.basket[i].actual for i in days))))
        cols = ("In place of " + held, "Still below fit", "Portfolio fell", "Mean gap change", "Mean return change")
        st.caption(f"Only the {len(days)} original shortfall days enter these means.")
        st.html(view._wrap(view._table(f"One-day alternatives to {held}", cols, rows)))
    _tradeoffs(st, window, held, fits, alternatives, token)
    return held


def render(st, root, profile, companies, checks, now, scope):
    benchmarks, sources = benchmark_review(profile_key="local", project_root=root, today=now.date())
    result = analyze_holdings(profile.positions, checks, today=now.date(), benchmarks=benchmarks,
                              positions_as_of=profile.as_of)
    if reason := _hold(result):
        st.caption(reason)
        return
    windows, issues = adjusted_windows(result, checks, benchmarks, now=now)
    for issue in issues:
        st.caption(issue)
    if not windows:
        return
    fund = st.selectbox("Fund for the watchlist comparison", list(windows), key=scope+"-fund")
    if fund not in windows:
        return
    window = windows[fund]
    describe_fit(st, window, fund, profile.as_of)
    for source in sources:
        if source.startswith(fund):
            st.caption(source)
    days = sorted((i for i, m in enumerate(window.basket) if m.gap < 0), key=lambda i: window.basket[i].gap)
    if not days:
        st.caption(f"No portfolio shortfall vs {fund} in these 21 sessions. Check whether an alternative "
                   "would have introduced one.")
    fits, issues = compare_candidates(window, companies, checks, now)
    for issue in issues:
        st.caption(issue)
    if not fits:
        return
    if days:
        st.caption(f"Holdings alone determine the {len(days)} shortfall days. The portfolio declined on "
                   f"{sum(window.basket[i].actual < 0 for i in days)} of them. Each mean weights days equally. "
                   "A dash means there are no other days.")
        cols = ("Candidate", "Below fit", "Fell", "Mean gap on shortfalls", "Mean gap on other days", "Lowest gap on shortfalls")
        rows = [_candidate_row(name, fit, days) for name, fit in fits.items()]
        st.html(view._wrap(view._table(f"Candidates on portfolio shortfall days vs {fund}", cols, rows)))
    token = _scope(scope, fund, window.dates, tuple(fits))
    held = _alternatives(st, window, fits, days, token)
    if held:
        from src.holdings_candidate_pairs import render as render_pairs
        render_pairs(st, windows, fund, held, fits, companies, checks, now, sources, token)
    with st.expander("Price sources for this comparison"):
        for company in (*profile.positions, *companies):
            if company.ticker in window.stocks or company.ticker in fits:
                key = company.ticker, company.sec_cik
                st.link_button(f"{key[0]} · Price source", checks[key]["price_url"], key=_scope(token, key))
    if not days:
        return
    dates = {window.dates[64+i]: i for i in days}
    day = st.selectbox("Inspect a portfolio shortfall, largest gap first", list(dates), key=token+"-day")
    if day not in dates:
        return
    i = dates[day]
    st.caption(f"{day} · {fund} {view.pct(window.fund[63+i])} · Portfolio {view.pct(window.basket[i].actual)} "
               f"· Portfolio gap {points(window.basket[i].gap)}")
    cols = ("Candidate", "Actual", "Fitted", "Gap")
    if held:
        cols += ("Portfolio return instead", "Portfolio gap instead")
    rows = []
    for name, fit in fits.items():
        m = fit.moves[i]
        row = (name, view.pct(m.actual), view.pct(m.fitted), points(m.gap))
        if held:
            actual, gap = substitution(window, fit, held, i)
            row += (view.pct(actual), points(gap))
        rows.append(row)
    st.html(view._wrap(view._table(f"Watchlist on {day}", cols, rows)))
    portfolio_detail(st, window, i)
