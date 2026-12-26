"""Assemble the daily agenda from the exact readings already shown in Portfolio review."""
from src import holdings_review as view
from src.holdings_concentration import stock_exposure, stock_values
from src.holdings_events import _market_day
from src.holdings_events_ui import _window
from src.holdings_scenarios import _hold
from src.verified_workbench_evidence import _private_evidence_available


def _filing_gaps(positions, coverage, values, confirmed):
    missing = [key for key in positions if coverage[key] != "Checked"]
    if not missing:
        return ""
    heading = f"SEC gaps · {len(missing)} of {len(positions)}"
    if values:
        _, weight = stock_exposure(values, (key[0] for key in missing))
        heading += f" · {view.pct(weight, signed=False)} by value" + ("" if confirmed else " (estimate)")
    groups = {}
    for key in missing:
        groups.setdefault(coverage[key], []).append(key[0])
    details = "   |   ".join(f"{label} · {', '.join(names)}" for label, names in groups.items())
    return f"<div><strong>{view._e(heading)}</strong><small>{view._e(details)}</small></div>"


def _open_detail(state, panel):
    if panel == "review-inbox":
        state.pop("hp-inbox-issuer", None)
        state.pop("hp-inbox-state", None)
    state["hp-" + panel] = True


def render_daily(st, result, *, alerts, calendar, reports, followups, coverage, inbox, confirmed, now, result_targets,
                 assumptions=(), thesis_targets=None):
    if result["historical"] or result.get("history_unverified") or not _private_evidence_available():
        return
    positions = {(r["ticker"], r["sec_cik"]): r for r in result["positions"]}
    reasons = {key: [] for key in positions}
    thesis_targets = {k: token for k, token in (thesis_targets or {}).items() if k in reasons}
    for key in thesis_targets:
        reasons[key].append("Later note matches my thesis test")
    risk, gaps, links = [], [], {}
    today = calendar[0] if calendar else _market_day(now)
    if calendar is None:
        gaps.append("Earnings calendar unavailable")
    else:
        _, states, active = calendar
        for key in _window(active, today, 7):
            event = active[key]
            day = "today" if states[key] == "Today" else event.report
            reasons[key].append(f"Earnings {day} · {event.session}")
        for key, state in states.items():
            if state in ("Check filings", "Check filing versions", "Review amendment",
                         "Review saved release", "Check release date"):
                reasons[key].append(state)
            elif state == "Later period on file":
                reasons[key].append("Check earnings period · Later period on file")
            elif state == "Past date":
                reasons[key].append("Check past earnings date")
        if any(reasons.values()):
            links["events"] = "Check earnings"
        if not active and all(state == "No date entered" for state in states.values()):
            gaps.append("No entered earnings dates")
        elif len(active) < len(states):
            gaps.append(f"Upcoming dates on file for {len(active)} of {len(states)} holdings")

    if assumptions is None:
        gaps.append("Shared assumption history unavailable")
    elif assumptions:
        for key in {key for target in assumptions for key in target.missing}:
            if key in reasons:
                reasons[key].append("Shared assumption · Missing disclosure match")
        for key in {key for target in assumptions for key in target.changed}:
            if key in reasons:
                reasons[key].append("Shared assumption · Disclosure text or status changed")
        for key in {key for target in assumptions for key in target.wording}:
            if key in reasons:
                reasons[key].append("Shared assumption · Later note matches test wording")

    if alerts is None:
        gaps.append("Alert settings unavailable")
    else:
        missing = []
        for alert in alerts:
            if alert.triggered is None:
                missing.append(alert.label)
            elif alert.triggered:
                if alert.issuer is None:
                    risk.append(alert.detail)
                elif alert.issuer in reasons:
                    reasons[alert.issuer].append(alert.detail)
        if missing:
            gaps.append("Unavailable · " + ", ".join(missing))
        if any(a.triggered is not False for a in alerts):
            links["alerts"] = "Inspect alerts"

    for issuer, item, reading in reports or ():
        key = issuer.ticker, issuer.sec_cik
        if key not in reasons:
            continue
        reasons[key].extend(item.reasons)
        if key in result_targets and item.estimates and any(
                f.entry.test_result(f.reported) for f in item.estimates.figures):
            reasons[key].append("Locked review condition met")
        if reading and reading[0] is None:
            gaps.append(f"{issuer.ticker} KPI unavailable")
        if item.estimates and item.estimates.gap:
            gaps.append(f"{issuer.ticker} estimate check incomplete")
        if item.reasons or (reading and reading[0] is None) or (item.estimates and item.estimates.gap):
            links["intelligence"] = "Inspect research"

    if followups:
        categories = followups["categories"]
        for label in ("Filings since baseline", "Thesis review due", "Open filing questions"):
            if label in categories:
                for key, items in reasons.items():
                    if key[0] in categories[label][0]:
                        items.append("Review due" if label == "Thesis review due" else label)
        for label in ("Missing filing baseline", "Incomplete private records"):
            if label in categories:
                gaps.append(label + " · " + ", ".join(categories[label][0]))
    deferred = []
    if inbox is None:
        gaps.append("Review inbox unavailable")
    elif inbox:
        links["review-inbox"] = "Open review inbox"
        for key, items in reasons.items():
            if pending := inbox.get(key):
                if pending.filings:
                    items.append(f"{pending.filings} open filing" + ("s" if pending.filings > 1 else ""))
                if pending.edits:
                    items.append(f"{pending.edits} position edit" + ("s" if pending.edits > 1 else ""))
                if pending.deferred:
                    deferred.append(f"{key[0]} ({pending.deferred})")
    missing_prices = [p["ticker"] for p in positions.values() if p["reason"]]
    if missing_prices:
        gaps.append("Price checks · " + ", ".join(missing_prices))
    elif _hold(result):
        gaps.append("Check price dates, shares and splits before comparing weights")
    if result["as_of"] and result["horizons"]["1"]["reason"]:
        gaps.append("Last session unavailable · Need two consecutive US trading closes per stock")

    flagged = [key for key, items in reasons.items() if items]
    values = stock_values(result["positions"]) if not _hold(result) else {}
    heading = f"{len(flagged)} of {len(positions)} holdings to review"
    if flagged and values:
        _, weight = stock_exposure(values, (key[0] for key in flagged))
        heading += f" · {view.pct(weight, signed=False)} of stock value" + ("" if confirmed else " (estimate)")
    lines = [f'<section aria-label="Daily research"><h4>Daily research · {today} ET</h4>',
             f'<small>{view._e(heading)} · Earnings over the next 7 days include today.</small>']
    if risk:
        lines.append('<div class="hp-notice"><strong>Portfolio risk</strong> · '
                     + "<br>".join(view._e(detail) for detail in risk) + "</div>")
    for key in flagged:
        detail = " · ".join(dict.fromkeys(reasons[key]))
        lines.append(f'<div><strong>{view._e(key[0])}</strong> · {view._e(detail)}</div>')
    if deferred:
        lines.append("<small>Deferred · " + view._e(", ".join(deferred)) + "</small>")
    lines.append(_filing_gaps(positions, coverage, values, confirmed))
    if gaps:
        lines.append("<small>" + view._e("   |   ".join(gaps)) + "</small>")
    lines.append("</section>")
    st.html(view._wrap("".join(lines)))
    if assumptions:
        index = 0
        if len(assumptions) > 1:
            def describe(n):
                item = assumptions[n]
                return f"#{n + 1} · {item.question} · {', '.join(item.names)} · Saved {item.saved_at[:10]}"

            index = st.selectbox("Assumptions to revisit", range(len(assumptions)), format_func=describe,
                                 key="hp-daily-assumptions")
        selected = assumptions[index]
        st.button(f"Review shared assumption · {', '.join(selected.names)}", key="hp-daily-hypothesis",
                  on_click=st.session_state.update, args=({"hp-section": "Financials", "hp-hypothesis-focus": selected},))
    if links or result_targets or thesis_targets:
        with st.container(horizontal=True):
            for key, receipt in thesis_targets.items():
                st.button(f"Check {key[0]} thesis test", key="hp-daily-thesis-" + key[1],
                          on_click=st.session_state.update,
                          args=({"hp-section": "Thesis", "hp-thesis-focus": (key, receipt)},))
            for key, target in result_targets.items():
                st.button(f"Review {key[0]} results · {target[0]}", key="hp-daily-results-" + key[1],
                          help="Open the filed quarter with your original estimates and reasoning.",
                          on_click=st.session_state.__setitem__, args=("hp-result-focus", (key, target)))
            for panel, name in links.items():
                st.button(name, key="hp-daily-" + panel, on_click=_open_detail, args=(st.session_state, panel))
