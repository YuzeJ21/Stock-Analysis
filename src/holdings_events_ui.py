"""Earnings-date exposure for the held issuers only. No market requests or reminders."""
from datetime import timedelta
from hashlib import sha256

from src import holdings_events as events, holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_concentration import stock_exposure, stock_values, stock_weights
from src.holdings_event_moves import first_event_close, render_event_moves
from src.holdings_expectations import render_event_estimates
from src.holdings_fundamentals import _inventory
from src.holdings_profile import positions_enabled
from src.holdings_scenarios import _hold, _scenario, _scenario_key, _summary as _scenario_summary
from src.holdings_sessions import close_time
from src.personal_research_list import _json
from src.verified_workbench_evidence import accession_counts


def _last_report(inventory):
    """An SEC report is past evidence only. Its filing date cannot establish a future release."""
    if not inventory:
        return "—", None
    reports = [r["anchor"] for r in inventory["review_triggers"]
               if r["trigger_type"] == "reported_earnings_filing" and r["anchor"]["form"] in ("8-K", "8-K/A")]
    if not reports:
        return "—", None
    latest = max(_utc_timestamp(r["accepted_at"]) for r in reports)
    selected = [r for r in reports if _utc_timestamp(r["accepted_at"]) == latest]
    if (len(selected) != 1 or accession_counts(inventory)[selected[0]["accession"]] != 1
            or any(g["form"] in ("8-K", "8-K/A") and _utc_timestamp(g["accepted_at"]) >= latest
                   for g in inventory.get("metadata_gaps", ()))):
        return "Check filings", None
    item = selected[0]
    return view._link(item["source_url"], f'{item["form"]} · {item["filed"]}'), item


def _window(entries, today, days):
    return tuple(key for key, entry in entries.items() if 0 <= (_iso_date(entry.report) - today).days < days)


def _exposure(result, entries, today, days):
    """A partial calendar never shrinks the denominator to the entered holdings."""
    window = _window(entries, today, days)
    relevant = [p for p in result["positions"] if (p["ticker"], p["sec_cik"]) in window]
    if _hold(result) or (not relevant and len(entries) < len(result["positions"])):
        return len(relevant), None, None
    amount, weight = stock_exposure(stock_values(result["positions"]), (p["ticker"] for p in relevant))
    return len(relevant), amount, weight


def _summary(result, active, today):
    cards = []
    for days in (7, 30):
        count, amount, weight = _exposure(result, active, today, days)
        context = f'{count} of {len(result["positions"])} stocks · {view.money(amount)}'
        if not count and amount is None:
            context = "No known releases in this window"
        through = today + timedelta(days=days - 1)
        cards.append(view._card(f"{days} days · through {through}", view.pct(weight, signed=False), context))
    return '<div class="hp-cards">' + "".join(cards) + "</div>"


def _calendar(result, dates, states, checked, reports, disclosed):
    weights = stock_weights(result) if not _hold(result) else {}
    rows = []
    for position in result["positions"]:
        key = position["ticker"], position["sec_cik"]
        event = dates.get(key)
        when = f"{event.report}<small>{event.session}</small>" if event else "—"
        source = view._link(event.source, event.announced) if event else "—"
        if key in disclosed:
            release = disclosed[key]
            evidence = view._link(release["history"][-1]["source"], f"Disclosure · {release['released']}")
            source += f"<small>{evidence}</small>"
        weight = view.pct(weights.get(key[0]), signed=False)
        period = event.period if event else "—"
        if states[key] in ("Period already filed", "Review amendment"):
            _, anchor = events._period_filing(event, checked[key])
            link = view._link(anchor["source_url"], f'{anchor["form"]} · {anchor["filed"]}')
            period += f"<small>{link}</small>"
        details = [view._e(key[0]), weight, when, states[key], period, source, reports[key][0]]
        cells = f'<th scope="row">{details[0]}</th>' + "".join(f"<td>{v}</td>" for v in details[1:])
        order = (states[key] not in ("Today", "Upcoming"), event.report if event else "9999-12-31", key)
        rows.append((order, f"<tr>{cells}</tr>"))
    headers = ("Holding", "Weight", "Release · ET", "Status", "Period end & filing", "Announcement", "Latest SEC results filing")
    return ('<div class="hp-scroll" role="region" aria-label="Earnings dates" tabindex="0"><table><thead><tr>'
            + "".join(f'<th scope="col">{h}</th>' for h in headers) + "</tr></thead><tbody>"
            + "".join(row for _, row in sorted(rows)) + "</tbody></table></div>")


def _shared_closes(active, now):
    """Group only active, timed releases in the next 30 days with a common uncompleted close."""
    groups = {}
    for key in _window(active, events._market_day(now), 30):
        event = active[key]
        day = first_event_close(_iso_date(event.report), event.session)
        if day and close_time(day) > now:
            groups.setdefault(day, []).append(key)
    return {str(day): tuple(keys) for day, keys in sorted(groups.items()) if len(keys) > 1}


def _shared_table(result, groups):
    values = stock_values(result["positions"]) if not _hold(result) else {}
    rows = []
    for day, keys in groups.items():
        amount, weight = stock_exposure(values, (k[0] for k in keys)) if values else (None, None)
        rows.append((day, ", ".join(k[0] for k in keys), view.money(amount), view.pct(weight, signed=False)))
    return view._table("Shared first close", ("First close · ET", "Holdings", "Stock value", "Weight"), rows)


def _test_move(st, result, profile, active, revision, today, shared, limits, clusters=()):
    month = _window(active, today, 30)
    if not month or _hold(result):
        return
    windows = {"Next 7 days": _window(active, today, 7), "Next 30 days": month}
    days = sorted({active[key].report for key in month})
    if len(days) > 1:
        for day in days:
            windows[day] = tuple(key for key in month if active[key].report == day)
    windows.update({f"Shared close {day}": group for day, group in shared.items()})
    for group in clusters:
        if not any(set(keys) == set(group.keys) for keys in shared.values()):
            windows[f"Five sessions from {group.start}"] = group.keys
    options = ["Off", *(name for name, keys in windows.items() if keys)]
    selected = st.selectbox("Test a price move around earnings", options, key="hp-event-window")
    if selected not in windows or not windows[selected]:
        return
    group = windows[selected]
    names = ", ".join(key[0] for key in group)
    st.caption(f"Apply the same hypothetical move to {names}. All other stocks stay flat, including those "
               "with no known date. This assumption stays in this session only.")
    scope = profile.revision, revision, today, selected, group
    move = st.text_input("Move for each reporting stock (%)",
                         key="hp-event-move-" + _scenario_key(result, profile.confirmed, scope),
                         help="Enter a signed percentage without the percent sign. Clear the field to reset.")
    if not move.strip():
        return
    try:
        scenario = _scenario(result, {p.identity: move if p.identity in group else "0" for p in profile.positions})
    except ValueError as exc:
        st.warning(str(exc))
        return
    st.html(_scenario_summary(scenario, result["as_of"], profile.confirmed, limits))


def _editor(st, root, sheet, dates, revision, checked, today):
    ids = [p.identity for p in sheet.positions]
    version = sha256(_json([sheet.revision, revision])).hexdigest()[:20]
    key = st.selectbox("Company announcement", ids, format_func=lambda k: k[0],
                       key="hp-event-company-" + sheet.revision)
    previous = dates.get(key)
    if previous:
        st.caption(f"Saved {previous.recorded[:10]} UTC for {previous.report}. Replacing it changes only this date entry.")
    with st.form(f"hp-event-{version}-{key[1]}"):
        left, right = st.columns(2)
        report = left.date_input("Earnings release date (ET)", value=None, min_value=today)
        session = right.selectbox("Release timing (ET)", events.SESSIONS)
        period = left.date_input("Reported period ends", value=None)
        announced = right.date_input("Announcement published", value=None, max_value=today)
        url = st.text_input("Public issuer announcement URL", max_chars=600,
                            help="Use an HTTPS link without a query string or fragment. It will not be fetched.").strip()
        st.caption("Use the date the company announced for results. Leave estimates and call-only dates out.")
        save = st.form_submit_button("Replace earnings date" if previous else "Save earnings date")
        remove = previous and st.form_submit_button("Remove earnings date")
        if not save and not remove:
            return
        entry = None
        if save:
            if not report or not announced or not period or period >= report or announced > today or report < today:
                st.warning("Check the publication date, period end and upcoming release date.")
                return
            try:
                entry = events.Announcement(*key, str(period), str(report), session, str(announced), url,
                                            events._now().isoformat())
            except (ValueError, TypeError, OverflowError):
                st.warning("Use the public HTTPS announcement link for this issuer and check the dates.")
                return
            if events._period_filing(entry, checked[key])[0]:
                st.warning("Check the period end. The saved filing history already reaches this period or a later one.")
                return
        try:
            events._save(root, sheet.revision, revision, key, entry)
        except (OSError, ValueError, RecursionError):
            st.warning("Reopen Overview to verify the positions and announcement before saving.")
            return
        st.session_state["hp-event-saved"] = (key, "saved" if save else "removed")
        st.rerun()


def render_earnings_exposure(st, issuers, result, profile, inventories, *, incomplete, entries, snapshots,
                             checks, benchmarks, summaries, profile_key, project_root, limits=None, release_focus=None,
                             agenda_dates=None):
    if (not issuers or not positions_enabled(profile_key) or result["historical"]
            or result.get("history_unverified") or profile.unmatched):
        return
    ids = [(i.ticker, i.sec_cik) for i in issuers]
    if ids != [p.identity for p in profile.positions] or ids != [(p["ticker"], p["sec_cik"]) for p in result["positions"]]:
        return
    try:
        dates, revision = events.announcements(project_root)
    except (OSError, ValueError, RecursionError):
        st.warning("Earnings dates could not be verified. No dates were changed.")
        return
    now = events._now()
    today = events._market_day(now)
    if release_focus is not None:
        sheet, identity, period, released = release_focus
        item = summaries.get(identity)
        if (sheet == profile.revision and identity in ids and item
                and (item["end"], item["released"]) == (period, released)):
            st.session_state.update({"hp-events": True, "hp-release-review": True,
                                     "hp-filing-moves": False, "hp-release-company": identity})
        else:
            st.warning("Positions or saved results changed. Select the release again.")
    checked = {k: _inventory(i, inventories.get(k), now) for i, k in zip(issuers, ids, strict=True)}
    states = {k: events._status(dates.get(k), today, checked[k]) for k in ids}
    disclosed = {}
    for key in ids:
        if states[key] not in ("Upcoming", "Today"):
            continue
        # A failed check must not reinstate a period previously excluded by a filing.
        if key in incomplete or (key in inventories and not checked[key]):
            states[key] = "Check filings"
            continue
        # A private transcription can hold a scheduled date for review. It cannot
        # establish filing coverage, a release time or a replacement calendar entry.
        release = summaries.get(key)
        if release and str(release["end"]) == dates[key].period and release["released"] <= today:
            disclosed[key] = release
            states[key] = ("Review saved release" if str(release["released"]) == dates[key].report
                           else "Check release date")
    active = {k: dates[k] for k in ids if states[k] in ("Upcoming", "Today")}
    if agenda_dates is not None:
        agenda_dates.update({k: dates[k] for k in ids if k in dates})
    shared = _shared_closes(active, now)
    title = f"Earnings exposure · {len(active)} of {len(ids)} holdings with upcoming dates"
    past = sum(states[k] in ("Past date", "Later period on file") and dates[k].report < str(today) for k in ids)
    if past:
        title += f" · {past} past date{'s' if past > 1 else ''} without a matching filing"
    if active:
        nearest = min(e.report for e in active.values())
        title += f" · Next {nearest}"
        count, _, weight = _exposure(result, active, today, 7)
        if count and weight is not None:
            title += f" · {view.pct(weight, signed=False)} in 7 days" + ("" if profile.confirmed else " (estimate)")
    if shared:
        title += f" · Shared close {next(iter(shared))}"
    with st.expander(title, key="hp-events", on_change="rerun") as panel:
        if not panel.open:
            return today, states, active
        saved = st.session_state.pop("hp-event-saved", None)
        if saved and saved[0] in ids:
            st.success(f"{saved[0][0]} earnings date {saved[1]} locally.")
        st.caption(f"From {today} Eastern time, including today. Reports today may already be out. "
                   "Only dates you entered are counted. Missing dates leave exposure unknown.")
        if "Check filings" in states.values():
            st.caption("Dates marked “Check filings” are excluded until the saved filing check can be verified.")
        if disclosed:
            st.caption("Your saved disclosures list results for the same period. These stocks are excluded from "
                       "upcoming exposure and scenarios. Check the linked release dates and timing. "
                       "Your scheduled dates are unchanged.")
        if past:
            st.caption("Check Monitor for a periodic filing with the same period end. A past date alone "
                       "does not confirm that the company published results.")
        if active:
            st.html(view._wrap(_summary(result, active, today)))
        if shared:
            st.markdown("**Earnings with the same first trading close**")
            st.html(view._wrap(_shared_table(result, shared)))
            st.caption("Among upcoming dates in the next 30 days, after-close releases use the next session. "
                       "Before-open and intraday releases use that day. Unknown times and non-trading dates "
                       "stay outside these groups.")
        if _hold(result):
            st.caption("Exposure values need all stock closes on one current date and verified split history.")
        else:
            qualifier = "" if profile.confirmed else "Provisional estimates · "
            st.caption(f'{qualifier}Weights use all stocks at {result["as_of"]} USD closes. Cash is excluded. '
                       "Amounts show the value of stocks reporting in each window.")
        reports = {key: _last_report(checked[key]) for key in ids}
        st.html(view._wrap(_calendar(result, dates, states, checked, reports, disclosed)))
        st.caption("Period links match your entered period end. The latest SEC results filing is separate "
                   "and may cover another period. Dates are private entries. No reminder or external alert is created.")
        from src.holdings_earnings_clusters import render_clusters, windows
        clusters, unknown = windows(active, now)
        if clusters:
            render_clusters(st, project_root, profile, result, active, entries, now, clusters, unknown)
        _test_move(st, result, profile, active, revision, today, shared, limits, clusters)
        filings = {key: anchor for key, (_, anchor) in reports.items() if anchor and key not in incomplete
                   and checks.get(key, {}).get("filing_status") == "checked"
                   and not checks[key].get("filing_comparison_incomplete")}
        render_event_moves(st, profile, dates, checks, benchmarks, summaries, now, filings=filings)
        if entries and dates:
            held = dict(zip(ids, issuers, strict=True))
            guidance = ()
            if active:
                from src.holdings_guidance import saved_guidance
                try:
                    guidance, _ = saved_guidance(project_root)
                except (OSError, ValueError, RecursionError):
                    st.caption("Guidance at estimate lock unavailable. Check the private history in Financials.")
            recorded = (k for k in ids if k in dates)
            for key in sorted(recorded, key=lambda k: (k not in active, dates[k].report)):
                render_event_estimates(st, held[key], dates[key].period, entries, snapshots.get(key), checked[key],
                                       now, upcoming=key in active, guidance=guidance)
        _editor(st, project_root, profile, dates, revision, checked, today)
    return today, states, active
