"""Replay today's financing shock on the DCF retained before each stock return began."""
from dataclasses import dataclass
from datetime import timedelta
from math import fsum

from src import holdings_benchmarks, holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_adjusted_moves import adjusted_windows, describe_fit, points
from src.holdings_analytics import analyze_holdings
from src.holdings_business_history import _scope
from src.holdings_dcf_progress import verified_dcf
from src.holdings_dcf_rates import stress
from src.holdings_sessions import close_time


@dataclass(frozen=True)
class Reading:
    saved: str
    decline: float | None
    issue: str
    source: str = ""


def replay(key, saves, context, state, revision, starts, rise, cut):
    """Verify once per distinct pre-close save. Later evidence still counts for detecting conflicts."""
    stamps = [_utc_timestamp(s.get("saved_at")) for s in saves if s.get("context", {}).get("scenario")]
    if None in stamps:
        return [Reading("", None, "Check saved scenario dates.")]*len(starts)
    versions = {}
    rows = []
    for start in starts:
        stamp = max((t for t in stamps if t < start), default=None)
        if stamp is None:
            rows.append(Reading("", None, "No earlier saved scenario."))
            continue
        if stamp not in versions:
            case, issue = verified_dcf(key, saves, context, state, revision,
                                       saved_through=start-timedelta(microseconds=1))
            if not case or _utc_timestamp(case.saved) != stamp:
                item = Reading(stamp.isoformat(), None, issue or "Cannot match the last save to this 10-K.")
            else:
                try:
                    item = Reading(case.saved, stress(case, rise, cut).drop, "", case.filing["source_url"])
                except ValueError as exc:
                    item = Reading(case.saved, None, str(exc))
            versions[stamp] = item
        rows.append(versions[stamp])
    return rows


def _label(decline, threshold):
    return "Unmeasured" if decline is None else "Flagged" if decline >= threshold else "Below"


def _daily(window, results, readings, threshold):
    for i, basket in enumerate(window.basket):
        misses = {name for name, fit in window.stocks.items() if fit.moves[i].gap < 0}
        before = {k for k in misses if _label(readings[k][i].decline, threshold) == "Flagged"}
        now = {k for k in misses if k in results and results[k].drop >= threshold}
        unknown = {k for k in misses if readings[k][i].decline is None}
        def weight(names):
            return view.pct(100*fsum(window.weights[n][i] for n in names), signed=False)
        impact = fsum(window.weights[n][i]*window.stocks[n].moves[i].gap for n in before)
        yield (window.dates[64+i], len(misses), len(before), weight(before), points(impact),
               weight(unknown), weight(now), weight(misses-results.keys()), points(basket.gap))


def render(st, profile, root, context, history, results, basket, rise, cut, threshold, token):
    now, checks = context["now"], context["checks"]
    funds, sources = holdings_benchmarks.benchmark_review(profile_key="local", project_root=root, today=now.date())
    verified = analyze_holdings(profile.positions, checks, today=now.date(), benchmarks=funds,
                                positions_as_of=profile.as_of)
    if verified["positions"] != basket["positions"] or verified["as_of"] != basket["as_of"]:
        st.caption("The closing weights changed. Reopen the rate comparison.")
        return
    windows, issues = adjusted_windows(verified, checks, funds, now=now)
    for issue in issues:
        st.caption(issue)
    if not windows:
        return
    fund = st.selectbox("Fund for the dated DCF comparison", list(windows), key=token+"-replay-fund")
    if fund not in windows:
        return
    window = windows[fund]
    describe_fit(st, window, fund, profile.as_of)
    for source in sources:
        if source.startswith(fund):
            st.caption(source)
    starts = [close_time(_iso_date(day)) for day in window.dates[63:-1]]
    readings = {p.ticker: replay(p.identity, history.get(p.identity, ()), context, st.session_state, profile.revision,
                                 starts, rise, cut) for p in profile.positions}
    rows = list(_daily(window, results, readings, threshold))
    fields = ("Close", "Below fit", "Flagged then", "Then weight", "Then contribution", "Then unknown",
              "Latest weight", "Latest unknown", "Portfolio gap")
    st.html(view._wrap(view._table("Were the stocks below fit already sensitive to this shock?", fields, rows)))
    st.caption("Apply today's hypothetical rate test to the last DCF saved strictly before each prior close and "
               "to the latest verified DCF. Both must use the current original 10-K. Missing models are unmeasured. "
               "Weights count only stocks below fit, using all stocks at that prior close as the denominator. "
               "Then contribution is their flagged subset’s observed gap. This does not identify the cause.")
    if not any(r.decline is not None for items in readings.values() for r in items):
        st.caption("No eligible model predates these sessions. Today's sensitivity cannot be projected backward.")
    dates = sorted(range(21), key=lambda i: (window.basket[i].gap, i))
    day = st.selectbox("Inspect the models available before a session", [window.dates[64+i] for i in dates],
                       key=_scope(token, fund, window, readings, threshold))
    if not day:
        return
    i = window.dates[64:].index(day)
    rows = []
    for name, series in readings.items():
        r = series[i]
        old, new = r.decline, results[name].drop if name in results else None
        gap = window.stocks[name].moves[i].gap
        rows.append((name, points(gap), view.pct(window.weights[name][i]*100, signed=False), r.saved or "—",
                     view.pct(-old) if old is not None else "—", _label(old, threshold),
                     view.pct(-new) if new is not None else "—", _label(new, threshold)))
        if r.issue:
            st.caption(f"{name} · {r.issue}")
    st.caption(f"Cutoff · Before {starts[i].isoformat()} · Each EV change uses the same rate shifts.")
    fields = ("Holding", "Gap", "Prior weight", "Prior save UTC", "Earlier EV change", "Then",
              "Latest EV change", "Latest")
    st.html(view._wrap(view._table(f"Rate sensitivity before {day}", fields, rows)))
    with st.container(horizontal=True):
        for name, series in readings.items():
            if series[i].source:
                st.link_button(f"{name} · Earlier model 10-K", series[i].source, key=_scope(token, day, name))
