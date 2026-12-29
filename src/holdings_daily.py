"""Assemble the daily agenda from the exact readings already shown in Portfolio review."""
from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_concentration import stock_exposure, stock_values
from src.holdings_estimate_exposure import filing_key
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


def _assumption_choice(st, assumptions):
    key = "hp-daily-assumptions"
    if len(assumptions) == 1 and key not in st.session_state:
        return assumptions[0]
    # Save times are unique in a verified history. A row number can move as leads clear.
    by_save = {item.saved_at: item for item in assumptions}
    previous = st.session_state.get(key)
    if previous is not None and previous not in by_save:
        st.session_state[key] = None
        st.caption("That assumption is no longer flagged. Choose another one to review.")

    def describe(stamp):
        item = by_save[stamp]
        when = _utc_timestamp(stamp).replace(tzinfo=None).isoformat(sep=" ")
        cues = [f"{ticker} {reason}" for reason, issuers in (
            ("missing match", item.missing), ("disclosure changed", item.changed),
            ("wording match", item.wording), ("KPI rule met", [hit.identity for hit in item.thresholds]),
            ("10-Q matches test direction", item.filings)
        ) for ticker, _ in issuers]
        return f"{', '.join(cues)} · {item.question} · {', '.join(item.names)} · Saved {when} UTC"

    stamp = st.selectbox("Assumptions to revisit", tuple(by_save), index=None, key=key,
                         format_func=describe, placeholder="Choose a saved assumption")
    return by_save.get(stamp)


def _shared_trigger(key, review, assumptions):
    # A shared rule can be positive or repeat the financial result. Only name peers for this exact filing.
    peers = dict.fromkeys(name for group in assumptions
                          if review and any(hit.identity == key and hit.accepted == review.accepted_at
                                            and hit.source == review.source_url for hit in group.thresholds)
                          for name in group.names if name != key[0])
    hint = "Shared assumption · Later filing met my KPI threshold"
    return hint + (f" · {review.end} link with " + ", ".join(peers) if peers else "")


def _quarter_priority(review, target, higher_growth_close=None):
    """Prioritize a research task once per kind of check, regardless of the number of figures or links."""
    triggers, misses, upside, declines = [], [], [], []
    for figure in review.figures if review else ():
        ranged = bool(figure.entry.low_usd)
        gap = figure.entry.range_distance(figure.reported) if ranged else figure.difference
        hit = figure.entry.test_result(figure.reported)
        if hit:
            label = f"{figure.label} {figure.entry.review_when.lower()} threshold"
            if ranged:
                position = "below" if gap < 0 else "above" if gap > 0 else "within"
                label += f" ({position} range)"
            triggers.append(label)
        if gap < 0:
            basis = "range" if ranged else "estimate"
            note = " · Review condition unmet" if ranged and hit is False else ""
            misses.append(f"{figure.label} {view.exact_usd(-gap)} below {basis}{note}")
        elif ranged and gap > 0 and hit is False:
            upside.append(f"{figure.label} above range · Review condition unmet")
    if target.revenue_declined:
        declines.append(f"Revenue {view.pct(target.revenue_yoy)} YoY")
    if target.margin_declined:
        declines.append(f"Operating margin {view.pct(target.margin_change, unit=' pp')} YoY")
    checks = bool(misses) + bool(declines) + bool(higher_growth_close) + target.operating_miss
    details = []
    if triggers:
        details.append("Locked review condition met · " + ", ".join(triggers))
    if checks > 1:
        details.append("Checks coincide")
    pending = any(state != "Confirmed" for _, state in target.assessments)
    if checks or triggers or pending:
        details.extend((f"Quarter ended {target.end}", *misses, *upside, *declines))
    if target.operating_miss:
        details.append("Missed my operating test · private reading")
        details.extend(f"{name} within my range" for name in target.inside_despite_miss)
    if higher_growth_close:
        details.append(f"Higher annual EPS growth required at both exit P/Es · {higher_growth_close} close")
    if details:
        for state, label in (("Open", "Assessment open"), ("Check test", "Check operating test"),
                             ("Check Notes", "Check Notes"), ("Confirmed", "Assessment confirmed")):
            names = [name for name, status in target.assessments if status == state]
            if names:
                details.append(label + " · " + ", ".join(names))
    return (bool(triggers), checks), details


def render_daily(st, result, *, alerts, calendar, reports, followups, coverage, inbox, confirmed, now, result_targets,
                 assumptions=(), thesis_targets=None, rising=None, can_compare=False, profile=None, project_root=None,
                 follow_up_forecast=None, portfolio_context=None, agenda_dates=None, searches=None, comparisons=None,
                 locks=None, shared=(), model_history=None, gap_inputs=None, note_inputs=None, priority_inputs=None):
    if result["historical"] or result.get("history_unverified") or not _private_evidence_available():
        return
    positions = {(r["ticker"], r["sec_cik"]): r for r in result["positions"]}
    reasons = {key: [] for key in positions}
    thesis_targets = {k: token for k, token in (thesis_targets or {}).items() if k in reasons}
    risk, gaps, links = [], [], {}
    today = calendar[0] if calendar else _market_day(now)
    tasks = ()
    portfolio_due = []
    splits = []
    portfolio_details = {}
    upcoming = {}
    ranges, guidance_changes = {}, []
    conflicts = ()
    partial = []
    signals = []
    priorities_due = []
    priority_reports = ()
    followed = ()
    overlaps = []
    pair_gaps = ()
    pair_followups = []
    note_cues = ()
    capital_updates = ()
    quiet_results = ()
    reporting_windows = ()
    revision_checks = ()
    sales_conflicts = ()
    if confirmed and profile and not profile.unmatched and project_root and portfolio_context:
        from src.holdings_portfolio_tests import due_tests
        from src.holdings_question_monitor import daily_changes
        from src.holdings_research_priority import due_priorities
        if note_inputs:
            from src.holdings_daily_notes import discover as dated_notes
            try:
                note_cues = dated_notes(profile, project_root, *note_inputs, now)
            except (OSError, ValueError, RecursionError):
                gaps.append("Earlier pair interpretations unavailable")
            for cue in note_cues:
                for key in cue.keys:
                    if key in reasons:
                        reasons[key].append("New filing evidence for a saved pair interpretation")
        if gap_inputs and not _hold(result):
            from src.holdings_daily_gaps import discover
            pair_gaps = discover(profile, project_root, result, portfolio_context["checks"], *gap_inputs, now,
                                 followups=pair_followups)
            for item in pair_followups:
                for key in item.keys:
                    if key in reasons:
                        reasons[key].append("Five-session follow-up ready")
            for pair in pair_gaps:
                for key in pair.keys:
                    if key in reasons:
                        peer = next(k[0] for k in pair.keys if k != key)
                        reasons[key].append(f"New joint shortfalls with {peer} vs SPY and QQQ")
        if model_history:
            from src.holdings_capital_review import discover as revised_models
            try:
                capital_updates = revised_models(profile, project_root, model_history, portfolio_context,
                                                 st.session_state)
            except (OSError, ValueError, RecursionError):
                gaps.append("Capital history unavailable")
            for cue in capital_updates:
                if cue.key in reasons:
                    reasons[cue.key].append("Recheck capital assumptions on the updated DCF")
        if model_history and locks:
            from src.holdings_daily_repeat import discover as unflagged
            from src.holdings_daily_window import discover as staggered
            from src.holdings_daily_revisions import discover as challenged
            from src.holdings_sales_conflicts import daily_conflicts
            reporting_windows = staggered(profile, locks, model_history, portfolio_context, st.session_state)
            revision_checks = challenged(profile, locks, model_history, portfolio_context, st.session_state)
            for cue in revision_checks:
                for key in reasons:
                    if key[0] in cue.names:
                        reasons[key].append("Later sales challenge a DCF revision")
            for cue in reporting_windows:
                for key in reasons:
                    if key[0] in cue.pending:
                        reasons[key].append("Other sales results available · Check pending 10-Q")
            try:
                quiet_results = unflagged(profile, project_root, model_history, portfolio_context, st.session_state, locks)
            except (OSError, ValueError, RecursionError):
                gaps.append("Forecast rule history unavailable")
            for cue in quiet_results:
                if cue.key in reasons:
                    reasons[cue.key].append("Nearer a repeat sales shortfall inside both ranges · Rule unmet")
            sales_conflicts = tuple(daily_conflicts(profile, portfolio_context, model_history, st.session_state, locks))
            for cue in sales_conflicts:
                if cue.key in reasons:
                    reasons[cue.key].append("Annual DCF exceeds my remaining sales ranges")
        try:
            followed = daily_changes(project_root, profile, portfolio_context, overlaps=overlaps)
        except (OSError, ValueError, RecursionError):
            gaps.append("Followed questions unavailable")
        for cue in followed:
            for identity, _, _, _ in cue.rows:
                if identity in reasons:
                    reasons[identity].append("Followed business question changed")
        try:
            upcoming_reviews = []
            priorities_due = due_priorities(project_root, profile, portfolio_context["issuers"], now,
                                            upcoming=upcoming_reviews)
            if upcoming_reviews and priority_inputs:
                from src.holdings_priority_filings import discover as early_reports
                stored = st.session_state.get("personal-sec-filings:local")
                priority_reports = early_reports(upcoming_reviews, portfolio_context, stored[1] if stored else (),
                                                 *priority_inputs)
                for cue in priority_reports:
                    if cue.pair[1] in reasons:
                        reasons[cue.pair[1]].append(cue.title)
        except (OSError, ValueError, RecursionError):
            gaps.append("Research priority history unavailable")
        try:
            portfolio_due = due_tests(project_root, profile, portfolio_context, details=portfolio_details, splits=splits,
                                      upcoming=upcoming, ranges=ranges, partial=partial, locks=locks, signals=signals)
        except (OSError, ValueError, RecursionError):
            upcoming.clear()
            ranges.clear()
            partial.clear()
            signals.clear()
            gaps.append("Portfolio tests unavailable")
        for key in {k for cue in signals for k in cue.members}:
            if key in reasons:
                reasons[key].append("Linked forecast results need review")
        for cue in partial:
            for key in reasons:
                if key[0] == cue.filed:
                    reasons[key].append(cue.prompt)
        if ranges and locks is not None:
            from src.holdings_open_contradictions import conflicts as forecast_conflicts
            conflicts = tuple(forecast_conflicts(ranges, locks, now))
            for key in {k for cue in conflicts for k in cue.identities}:
                if key in reasons:
                    reasons[key].append("Conflicting assumptions before quarter end")
        if any(link.test.startswith("Revenue ") for plan in ranges.values() for link in plan.links):
            from src.holdings_guidance import saved_guidance
            from src.holdings_prediction_guidance import changes
            try:
                guidance_changes = changes(ranges, saved_guidance(project_root)[0], now)
            except (OSError, ValueError, RecursionError):
                gaps.append("Guidance comparison unavailable")
            for key in {c.identity for c in guidance_changes}:
                if key in reasons:
                    reasons[key].append("Guidance overlap changed before quarter end")
        for day, _, key in portfolio_due:
            if key in reasons and (cue := f"Portfolio test due · {day} ET") not in reasons[key]:
                reasons[key].append(cue)
    if confirmed and profile and project_root:
        from src.holdings_filing_followups import filing_tasks, render_filing_tasks
        try:
            tasks = filing_tasks(project_root, profile, now)
        except (OSError, ValueError, RecursionError):
            gaps.append("Filing follow-ups unavailable")
        for task in tasks:
            if task.ready(today) and task.review.identity in reasons:
                reasons[task.review.identity].append(f"Filing follow-up due · {task.due}")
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

    for key, target in thesis_targets.items():
        reasons[key].append(target.label)
    for cue in shared:
        for identity in cue.identities:
            reasons[identity].append("Shared thesis condition needs review")
    forecasts = {}
    for issuer, item, _ in reports or ():
        key = issuer.ticker, issuer.sec_cik
        if item.estimates and key in result_targets and item.estimates.end == result_targets[key].end:
            forecasts[key] = item.estimates
    linked_triggers = set()
    if assumptions is None:
        gaps.append("Shared assumption history unavailable")
    elif assumptions:
        for key in {k for target in assumptions for k in target.filings}:
            if key in reasons:
                reasons[key].append("Shared assumption · 10-Q moved in the direction of my test")
        linked_triggers = {hit.identity for target in assumptions for hit in target.thresholds}
        for key in linked_triggers:
            if key in reasons:
                reasons[key].append(_shared_trigger(key, forecasts.get(key), assumptions))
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

    priorities = {}
    # Reuse only visible, filtered comparisons from this rerun. Never read private plans from the agenda.
    compare = can_compare and confirmed and bool(result_targets) and not st.session_state.get("hp-post-business-first")
    rising = rising if compare and rising else {}
    growth_used = False
    for issuer, item, reading in reports or ():
        key = issuer.ticker, issuer.sec_cik
        if key not in reasons:
            continue
        for reason in item.reasons:
            if key in linked_triggers and reason == "KPI threshold met":
                continue
            if reason == "Results vs my estimates" and item.estimates and key not in forecasts:
                reason += f" · {item.estimates.end}"
            reasons[key].append(reason)
        if key in result_targets:
            review = forecasts.get(key)
            close = rising.get(filing_key(key, review or result_targets[key]))
            growth_used |= close is not None
            priorities[key], details = _quarter_priority(review, result_targets[key], close)
            reasons[key][:0] = details
        if reading and reading[0] is None:
            gaps.append(f"{issuer.ticker} KPI unavailable")
        if item.estimates and item.estimates.gap:
            gaps.append(f"{issuer.ticker} estimate check incomplete · {item.estimates.end}")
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
    flagged.sort(key=lambda key: priorities.get(key, (False, 0)), reverse=True)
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
    if any(locked or checks for locked, checks in priorities.values()):
        lines.append("<small>Quarterly review order · Locked conditions first, then overlapping checks. "
                     "Shortfalls use your range when saved, otherwise your estimate. Revenue and operating margin "
                     "declines count together as one year-over-year check. Missing comparisons stay unranked.</small>")
    if growth_used:
        lines.append("<small>Growth requirements compare the saved plan before SEC acceptance with a later close. "
                     "Only visible Post-earnings comparisons count. The quarter may not explain the change.</small>")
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
    if confirmed and profile and not profile.unmatched and project_root and portfolio_context:
        from src.holdings_daily_session import questions_for, render_session
        stored = st.session_state.get("personal-sec-filings:local")
        questions = questions_for(
            profile, today, flagged, result_targets, forecasts, rising, reports, inbox, calendar, agenda_dates or {},
            thesis_targets, searches or {}, comparisons or {}, assumptions, alerts, tasks, portfolio_due,
            portfolio_details, priorities_due, portfolio_context, coverage, stored[1] if stored else (), splits=splits,
            guidance_changes=guidance_changes, partial=partial, conflicts=conflicts, shared=shared, followed=followed,
            signals=signals, sales_conflicts=sales_conflicts)
        questions.extend(item.reading(profile.revision) for item in overlaps)
        questions.extend(item.reading() for item in pair_gaps)
        questions.extend(item.reading() for item in pair_followups)
        questions.extend(item.reading() for item in note_cues)
        questions.extend(item.reading() for item in capital_updates)
        questions.extend(item.reading() for item in quiet_results)
        questions.extend(item.reading() for item in reporting_windows)
        questions.extend(item.reading() for item in revision_checks)
        questions.extend(item.reading(profile.revision) for item in priority_reports)
        if render_session(st, project_root, profile, questions, values=values, as_of=result["as_of"],
                          reports=reports, comparisons=comparisons, context=portfolio_context):
            return
        if signals:
            from src.holdings_filed_warnings import render as render_signals
            render_signals(st, profile, signals, values, result["as_of"])
        if locks:
            from src.holdings_shared_wording import render as inspect_forecasts
            inspect_forecasts(st, project_root, profile, locks, now, values)
        if upcoming:
            from src.holdings_open_forecasts import render_shared_forecasts
            render_shared_forecasts(st, project_root, profile, upcoming, portfolio_context, values)
    if confirmed and profile and not profile.unmatched:
        st.button("Compare portfolio businesses", key="hp-daily-business",
                  on_click=st.session_state.__setitem__, args=("hp-section", "Business review"))
    for cue in sales_conflicts:
        st.button(cue.label, key=cue.evidence+"-open", on_click=st.session_state.update,
                  args=(cue.route(profile.revision),))
    for cue in (*pair_gaps, *pair_followups, *note_cues, *capital_updates, *quiet_results, *reporting_windows,
                *revision_checks):
        st.button(cue.title, key=cue.receipt+"-open", on_click=st.session_state.update, args=(cue.route,))
    for item in overlaps:
        st.button(item.title, key=item.receipt+"-open", on_click=st.session_state.update,
                  args=(item.route(profile.revision),))
    for cue in followed:
        st.text(cue.reason, width="stretch")
        st.button(f"Review changes · {cue.original.question}", key=cue.ticket(profile.revision)+"-review",
                  on_click=st.session_state.update, args=(cue.route(profile.revision),))
    for cue in shared:
        st.text(cue.reason, width="stretch")
        st.button(f"Compare shared thesis evidence · {cue.names}", key=cue.focus+"-visit",
                  on_click=st.session_state.update, args=(cue.route(),))
    for cue in partial:
        st.button(cue.button, key="hp-partial-"+cue.ref,
                  on_click=st.session_state.update, args=(cue.route(profile.revision),))
    for cue in conflicts:
        st.button(f"Inspect forecast conflict · {cue.names} · {cue.end}", key="hp-conflict-"+cue.ref,
                  on_click=st.session_state.update, args=(cue.route(profile.revision),))
    for cue in guidance_changes:
        st.button(f"Inspect guidance change · {cue.identity[0]} · {cue.end} · Test saved {cue.saved_at[:19]} UTC",
                  key=f"hp-guide-change-{cue.ref}-{cue.identity[1]}",
                  on_click=st.session_state.update, args=(cue.route(profile.revision),))
    for group in splits:
        st.button(f"Compare mixed results · {group.names} · {group.due} ET", key="hp-mixed-"+group.ref,
                  on_click=st.session_state.update, args=(group.route(profile.revision),))
    for day, ref, identity in portfolio_due:
        st.button(f"Review {identity[0]} portfolio test · {day} ET", key=f"hp-portfolio-due-{ref}-{identity[1]}",
                  on_click=st.session_state.update, args=({"hp-section": "Business review",
                      "hp-portfolio-focus": (profile.revision, ref, identity)},))
    for cue in priority_reports:
        st.button(cue.title, key="hp-priority-reports-"+cue.saved, on_click=st.session_state.update,
                  args=(cue.route(profile.revision),))
    for day, pair, stamp in priorities_due:
        st.button(f"Revisit {pair[0][0]} vs {pair[1][0]} research priority · {day} ET",
                  key=f"hp-priority-due-{stamp}", on_click=st.session_state.update,
                  args=({"hp-section": "Financials", "hp-drivers": True, "hp-driver-question": "All operating notes",
                         "hp-priority-focus": (profile.revision, pair, stamp)},))
    if tasks:
        render_filing_tasks(st, tasks, profile, project_root, today, follow_up_forecast)
    if assumptions and (selected := _assumption_choice(st, assumptions)):
        st.button(f"Review shared assumption · {', '.join(selected.names)}", key="hp-daily-hypothesis",
                  on_click=st.session_state.update, args=({"hp-section": "Financials", "hp-hypothesis-focus": selected},))
    if links or result_targets or thesis_targets:
        with st.container(horizontal=True):
            if risk and confirmed:
                targets = tuple(a.risk_target for a in alerts if a.triggered and a.risk_target)
                if targets:
                    st.button("Review triggered portfolio risks", key="hp-daily-risk",
                              help="Recheck these limits in Stress test using the current position sheet and closes.",
                              on_click=st.session_state.update,
                              args=({"hp-section": "Stress test", "hp-risk-focus": (targets, True)},))
            if compare and not st.session_state.get("hp-forecast-growth"):
                st.button("Compare saved valuations", key="hp-daily-growth", on_click=st.session_state.update,
                          help="Open Post-earnings and include verified increases in required growth in this queue.",
                          args=({"hp-post-earnings": True, "hp-post-period": "Direct quarters",
                                 "hp-forecast-exposure": True, "hp-forecast-growth": True},))
            for key, receipt in thesis_targets.items():
                st.button(f"Check {key[0]} thesis test", key="hp-daily-thesis-" + key[1],
                          on_click=st.session_state.update,
                          args=({"hp-section": "Thesis", "hp-thesis-focus": (key, receipt)},))
            for key in flagged:
                if key not in result_targets:
                    continue
                target = result_targets[key]
                st.button(f"Review {key[0]} results · {target.end}", key="hp-daily-results-" + key[1],
                          help=("Open the filed quarter with your original estimates and reasoning." if key in forecasts
                                else "Review the year-over-year change in the filed quarter."),
                          on_click=st.session_state.__setitem__, args=("hp-result-focus", (key, target)))
            for panel, name in links.items():
                st.button(name, key="hp-daily-" + panel, on_click=_open_detail, args=(st.session_state, panel))
