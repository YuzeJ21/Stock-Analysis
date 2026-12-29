"""Local Research portfolio view. No implicit provider calls or order actions."""
from datetime import date, datetime, timezone
from functools import partial
from html import escape
from pathlib import Path

from yaml import YAMLError

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.config import AppConfig
from src.holding_disclosures import load_disclosures
from src.holdings_analytics import analyze_holdings, historical_close_day, opening_return
from src.holdings_benchmarks import benchmark_review, render_benchmarks
from src.holdings_fundamentals import quarter_sources
from src.holdings_profile import load_position_profile, position_windows, positions_enabled
from src.holdings_profile_ui import render_positions_editor
from src.holdings_price_refresh import render_price_refresh
from src.monitor_brief import filing_baseline_time, holding_follow_ups, note_query
from src.observation_recency import CURRENT_MAX_AGE_DAYS
from src.online_filing_context import validated_filing_inventory
from src.online_research_context_store import MAX_SNAPSHOTS_PER_SCOPE, list_research_contexts
from src.personal_research_list import _workbench_query, latest_saved_filing_inventory


_SECTIONS = ("Overview", "Business review", "Performance", "Stress test", "Financials", "Valuation", "Thesis", "Setup")
_METHOD = ("USD stocks only. Historical changes assume the displayed quantities throughout each period. "
           "Cash, transactions, dividends, taxes, fees and FX are excluded. Monitor uses completed Yahoo "
           "closes with unverified adjustment basis. Benchmark histories can include externally imported closes.")


def _saved_research(warn, issuers, scope, *, history=None):
    """Only the latest save supplies figures. Earlier verified filings can still restrict them."""
    saved, inventories, unavailable = {}, {}, set()
    for issuer in issuers:
        key = issuer.ticker, issuer.sec_cik
        try:
            matches = list_research_contexts(ticker=issuer.ticker, sec_cik=issuer.sec_cik,
                                             limit=MAX_SNAPSHOTS_PER_SCOPE, **scope)
            if not matches:
                continue
            saved[key] = matches[0]
            if history is not None:
                history[key] = matches
            inventory = latest_saved_filing_inventory(matches, issuer)
            if inventory:
                inventories[key] = inventory
            elif any(item["context"].get("filing_inventory") is not None for item in matches):
                unavailable.add(key)
        except (OSError, TypeError, ValueError):
            warn(f"{issuer.ticker} · Could not verify the saved research. Other companies remain available.")
            unavailable.add(key)
    return saved, inventories, unavailable


def _inventories(state, issuers, saved_inventories):
    current = state.get("personal-sec-filings:local")
    wanted = {(issuer.ticker, issuer.sec_cik) for issuer in issuers}
    matches = {(row["ticker"], row["sec_cik"]): row["_filing_inventory"] for row in (current[1] if current else ())
               if row.get("status") == "checked" and row.get("_filing_inventory")
               and (row["ticker"], row["sec_cik"]) in wanted}
    for key, saved in saved_inventories.items():
        if saved and key in wanted:
            checked_at = _utc_timestamp(matches.get(key, {}).get("observed_at"))
            saved_at = _utc_timestamp(saved.get("observed_at"))
            if saved_at and (not checked_at or saved_at > checked_at):
                matches[key] = saved
    return matches


def _apply_prior_filing_checks(state, issuers, inventories, *, now):
    """Retain evidence of supersession through outages without advertising an old source as live."""
    stored = state.get("personal-sec-filings:local")
    if not stored:
        return inventories, set()
    wanted = {(i.ticker, i.sec_cik) for i in issuers}
    selected, prior = dict(inventories), set()
    for row in stored[1]:
        key = row["ticker"], row["sec_cik"]
        if key not in wanted or row.get("status") == "checked":
            continue
        stamp = row["_history"][-1].get("filing_success_at") if row.get("_history") else row.get("_restriction_at")
        if not stamp:
            continue
        inventory = validated_filing_inventory(row.get("_last_inventory"), ticker=key[0],
                                               expected_cik=key[1], as_of=now, allow_historical=True)
        if not inventory or inventory["observed_at"] != stamp:
            continue
        newer = _utc_timestamp(selected.get(key, {}).get("observed_at"))
        if newer and newer > _utc_timestamp(inventory["observed_at"]):
            continue
        selected[key] = inventory
        prior.add(key)
    return selected, prior


def _watchlist(st, rows, updates, checks, held, snapshots, inventories, versions, incomplete, scope, now):
    """Defer reading an unheld company's private research until the owner selects it."""
    from src.holdings_dashboard import _filing_status
    from src.holdings_watchlist_fit import WatchlistResearch, latest_statement

    held_statements = {}

    def load(issuer, evidence, follow, *, hypothesis=None):
        key = issuer.ticker, issuer.sec_cik
        check = checks.get(key, {})
        status = _filing_status(check, issuer, evidence, now, incomplete=key in incomplete, update=updates.get(key))
        if status != "Checked":
            return WatchlistResearch(None, "Refresh the filing check in Monitor.")
        if key in held:
            saved, packets, history = snapshots, inventories, versions
        else:
            history = {}
            saved, raw, unavailable = _saved_research(st.warning, (issuer,), scope, history=history)
            packets, prior = _apply_prior_filing_checks(
                st.session_state, (issuer,), _inventories(st.session_state, (issuer,), raw), now=now)
            if key in unavailable or key in prior:
                return WatchlistResearch(None, "Verify saved research and the latest filing check.")
        saves = tuple(history.get(key, ()))
        if key not in held_statements:
            statement, issue = latest_statement(issuer, saved.get(key), packets.get(key), check, status, now,
                                                history=saves)
            if key in held:
                held_statements[key] = statement, issue
        else:
            statement, issue = held_statements[key]
        comparison = link_test = None
        linked = key in held and hypothesis is not None
        if statement and statement[0].form == "10-Q" and (linked or (key not in held and follow.journal)):
            from src.holdings_post_earnings import _checked_inventory
            from src.holdings_thesis_filings import filed_test, linked_filed_test

            checked = _checked_inventory(issuer, packets.get(key), check, status, now)
            source = quarter_sources(saved, history).get(key)
            comparison = (linked_filed_test(issuer, hypothesis, source, checked, now) if linked
                          else filed_test(issuer, follow, source, checked, now))
            if comparison and comparison.sources[-1] != (statement[0].end, statement[0].source_url):
                comparison = None
            if linked:
                link_test, comparison = comparison, None
        return WatchlistResearch(statement, issue, saves, packets.get(key), comparison, link_test, status)

    return {(i.ticker, i.sec_cik): (i, follow, partial(load, i, evidence, follow))
            for i, evidence, follow in rows if i == evidence.issuer}


def _status(profile):
    label = "Confirmed positions" if profile.confirmed else "Estimates · unconfirmed positions"
    return f"{label} as of {profile.as_of} · {len(profile.positions)} holdings"


def _split_notice(result):
    unknown = result.get("unknown_splits")
    if unknown:
        return (f"{', '.join(unknown)} · Older checks did not retain split dates. "
                "Verify shares and cost per share or refresh prices before relying on the estimates.")
    return ""


def _position_timing(profile, result, windows=None):
    if not result["as_of"]:
        return ""
    if profile.as_of and profile.as_of > result["as_of"]:
        return (f"Positions dated {profile.as_of} are newer than the {result['as_of']} closes. "
                "Values and returns apply the newer quantities to earlier prices. Refresh prices for a current comparison.")
    if windows is None:
        windows = position_windows(profile.history, result["horizons"])
    notes = []
    changed = [n for n, window in windows.items() if window["changes"]]
    missing = [n for n, window in windows.items() if not window["opening"]]
    for periods, label in ((changed, "Saved quantities changed within these windows"),
                           (missing, "No saved quantities at the start")):
        if periods:
            names = ", ".join(n + (" session" if n == "1" else " sessions") for n in periods)
            notes.append(f"{label} ({names}).")
    if notes:
        return " ".join(notes) + (" Returns and benchmark gaps assume the latest quantities throughout. "
                                  "Actual account returns require dated trades and cash flows.")
    return ""


def printable_review(result, summaries, profile, *, provenance=(), windows=None, warnings=()):
    """Self-contained price and disclosure report. Exclude note contents and draft scenarios."""
    from src.holdings_risk import printable_drawdown

    parts = ['<!doctype html><html lang="en"><head><meta charset="utf-8">',
             '<meta name="viewport" content="width=device-width, initial-scale=1">',
             '<meta name="referrer" content="no-referrer">',
             '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">',
             '<title>Private portfolio review</title><style>body{font:15px/1.5 system-ui;color:#17342c;'
             'max-width:1050px;margin:2rem auto;padding:0 1rem}h2{break-after:avoid}</style></head><body>',
             '<h1>Private portfolio review</h1>', f'<p>{escape(_status(profile))}</p>',
             f'<p>{_METHOD}</p>']
    if result.get("historical"):
        parts.append(f'<h2>Historical prices only · {escape(result["as_of"])}</h2>'
                     '<p>Expired closes. No current valuation or subsequent disclosures are included.</p>')
        summaries = {}
    elif warnings:
        parts.append('<h2>Verification issues</h2><ul>')
        parts.extend(f"<li>{escape(message)}</li>" for message in warnings)
        parts.append("</ul>")
    if note := _split_notice(result):
        parts.append(f'<p>{escape(note)}</p>')
    if windows is None:
        windows = position_windows(profile.history, result["horizons"])
    if note := _position_timing(profile, result, windows):
        parts.append(f'<p><strong>{escape(note)}</strong></p>')
    parts += [view.overview(result), view.performance(result, windows)]
    for line in provenance:
        parts.append(f'<small>{escape(line)}</small><br>')
    for symbol in ("QQQ", "SPY"):
        parts += [f'<h2>21 sessions against {symbol}</h2>', view.attribution(result["horizons"]["21"], symbol)]
    parts += [printable_drawdown(result, profile),
              f'<h2>Price shock · {view.pct(result["totals"]["shock_pct"])}</h2>', view.stress(result),
              view.disclosures(summaries), '<p>Research only. No trading instructions or forecast.</p></body></html>']
    return ''.join(parts).encode("utf-8")


def _show_filing_comparison(st, issuer, evidence, row, update, *, now):
    from src.holdings_sources import render_thesis_documents
    from src.personal_filing_check import filing_comparison_gaps

    if not row or row.get("status") != "checked" or issuer != evidence.issuer:
        return
    baseline = filing_baseline_time(issuer, evidence)
    if baseline is None or baseline > now:
        st.caption("No verified SEC baseline. Save a Workbench observation with filings to compare later checks.")
        return
    checked = _utc_timestamp(row.get("observed_at"))
    if not checked or checked > now:
        st.caption("The SEC check date could not be verified. Refresh in Monitor.")
        return
    if checked < baseline:
        st.caption(f"SEC check {checked:%Y-%m-%d %H:%M} UTC predates saved evidence "
                   f"from {baseline:%Y-%m-%d %H:%M} UTC. Refresh in Monitor before comparing.")
        return
    gaps = filing_comparison_gaps(row)
    if gaps:
        st.caption(f"Comparison incomplete · SEC checked {row['observed_at'][:10]}. "
                   "See Filing links and source details in Monitor.")
        for reason in gaps:
            st.caption(reason)
    if update and (update.periodic or update.current_reports):
        render_thesis_documents(st, issuer, evidence, row, now=now)


def _thesis(st, issuers, rows, updates, summaries, snapshots, today, *, searches, comparisons, targets, focus):
    from src.holdings_explanation_search import render_thesis_search
    from src.holdings_intelligence import render_thesis_context
    from src.holdings_sources import render_thesis_questions
    from src.holdings_thesis_filings import render_filed_test

    by_issuer = {(i.ticker, i.sec_cik): (evidence, follow) for i, evidence, follow in rows}
    stored = st.session_state.get("personal-sec-filings:local")
    checked = {(r["ticker"], r["sec_cik"]): r for r in stored[1]} if stored else {}
    st.markdown("#### Thesis reviews")
    st.caption("Research questions are prompts. Only entries you save in Research Notes count as your thesis or review.")
    changed = None
    if focus:
        identity, receipt = focus
        if identity in targets and targets[identity] == receipt:
            if receipt.note:
                st.session_state[receipt.note] = True
            issuers = sorted(issuers, key=lambda i: (i.ticker, i.sec_cik) != identity)
        else:
            changed = identity
            st.warning("Thesis evidence changed. Reopen Daily research to check the latest sources.")
    for issuer in issuers:
        key = issuer.ticker, issuer.sec_cik
        evidence, follow = by_issuer[key]
        update = updates.get(key)
        with st.container(border=True):
            due = follow.journal_due
            timing = ("Review due" if due <= today.isoformat() else "Next review") + " · " + due if due else "Unscheduled"
            st.markdown(f"**{issuer.ticker}** · {timing}")
            now = datetime.now(timezone.utc)
            thesis = render_thesis_context(st, issuer, follow, now)
            if thesis and key != changed and key in comparisons:
                render_filed_test(st, issuer, comparisons[key])
            if thesis and key != changed and key in searches:
                render_thesis_search(st, issuer, searches[key], summaries[key], comparison=comparisons.get(key))
            _show_filing_comparison(st, issuer, evidence, checked.get(key), update, now=now)
            if key in summaries:
                st.text("Review question · " + summaries[key]["question"], width="stretch")
            render_thesis_questions(st, issuer, follow, today=today)
            with st.container(horizontal=True):
                st.button(f"Open {issuer.ticker} notes", key="hp-notes-" + issuer.sec_cik,
                          on_click=st.query_params.from_dict, args=(note_query(issuer),))
                if key in snapshots:
                    query = _workbench_query(issuer, snapshots[key], section="overview")
                    st.button(f"Reopen {issuer.ticker} evidence", key="hp-evidence-" + issuer.sec_cik,
                              on_click=st.query_params.from_dict, args=(query,))


def _follow_ups(st, result, rows, updates, checks, *, confirmed):
    summary = holding_follow_ups(result, rows, updates, checks, now=datetime.now(timezone.utc))
    if not summary or not summary["categories"]:
        return summary
    tickers, weight = summary["flagged"]
    gaps = len(summary["gaps"][0])
    label = f"Research follow-ups · {len(tickers)} of {summary['total']} holdings"
    if tickers and weight is not None:
        label += f" · {view.pct(weight, signed=False)} of stock value" + ("" if confirmed else " (estimate)")
    if gaps:
        label += f" · {gaps} with evidence gaps"
    with st.expander(label, key="hp-follow-ups"):
        st.html(view.follow_up_table(summary))
        st.caption("Follow-ups count each holding once across filing updates, thesis deadlines and open questions. "
                   "Evidence gaps are counted separately. Categories can overlap.")
        if "Filings since baseline" in summary["categories"] or "Filing comparison incomplete" in summary["categories"]:
            st.caption("Filing changes compare the last successful SEC check with your saved baseline. "
                       "See Latest filings and prices for dates, documents and gaps.")
        if weight is None:
            st.caption("Weights require verified closes on the same date for every holding, "
                       "a position date by that close and verified split checks.")
        else:
            st.caption(f"Stock weights use {result['as_of']} closes. Cash is excluded.")
        if "Check predates saved evidence" in summary["categories"]:
            st.caption("Refresh in Monitor to compare against the more recent Workbench observation.")
        if "SEC check needed" in summary["categories"]:
            st.caption("A filing check is missing, incomplete or over 24 hours old. "
                       "Use Latest filings and prices to check again.")
        with st.container(horizontal=True):
            st.button("Review held theses", key="hp-go-thesis", on_click=st.session_state.__setitem__,
                      args=("hp-section", "Thesis"))
            st.button("Inspect financial evidence", key="hp-go-financials", on_click=st.session_state.__setitem__,
                      args=("hp-section", "Financials"))
    return summary


def _performance(st, result, checks, benchmarks, windows):
    st.html(view.performance(result, windows))
    with st.container(horizontal=True):
        period = st.radio("Attribution window", ("1", "5", "21"), index=2, horizontal=True,
                          format_func=lambda v: v + (" session" if v == "1" else " sessions"), key="hp-window")
        fund = st.radio("Compare with", ("QQQ", "SPY"), horizontal=True, key="hp-fund")
    if changes := windows.get(period, {}).get("changes"):
        st.markdown("**Saved share changes in this window**")
        st.dataframe([{"Effective date": day, "Company": ticker, "CIK": cik, "Change": kind}
                      for day, (ticker, cik), kind in changes], hide_index=True, width="stretch")
        st.caption("These edits can include corrections. See Setup → Position history for the price and share effects.")
    st.html(view.attribution(result["horizons"][period], fund))
    from src.holdings_chart import render_price_path
    render_price_path(st, result, checks, benchmarks, window=period)


def _analysis(st, profile, checks, scope, today, section, *, history_unverified=False, limits=None, risk_focus=None):
    prior = historical_close_day(profile.positions, checks, today=today, positions_as_of=profile.as_of)
    historical = False
    if prior and profile.as_of and profile.as_of <= prior.isoformat():
        historical = st.checkbox(f"Review expired closes from {prior} as history",
                                 key=f"hp-historical:{prior}:{profile.revision}")
        if historical:
            st.warning(f"Historical prices only · {prior}. These closes have expired. "
                       "Results use the displayed position sheet and exclude subsequent company disclosures.")
    shock = -20
    risk_links = {}
    if section == "Stress test":
        if risk_focus:
            actual = st.container()
        shock = st.slider("Hypothetical price change (%)", -100, 100, -20, 5, key="hp-shock")
    path = Path(scope["project_root"]) / "config.yaml"
    try:
        config = AppConfig.load(path) if path.is_file() else AppConfig({})
        benchmarks, sources = benchmark_review(**scope, today=today, replay_end=prior if historical else None)
        result = analyze_holdings(profile.positions, checks, today=today, benchmarks=benchmarks,
                                  shock_pct=shock, config=config, historical=historical, positions_as_of=profile.as_of)
    except (OSError, YAMLError, AttributeError, TypeError, ValueError):
        st.warning("Check the position identities, concentration settings and dates before comparing prices.")
        return None
    if history_unverified:
        result["history_unverified"] = True
    if section != "Stress test" or not result["as_of"]:
        if note := _split_notice(result):
            st.caption(note)
    for row in result["positions"]:
        if row["reason"] and "split" in row["reason"] and section != "Overview":
            st.warning(f"{row['ticker']} · {row['reason']}")
    if not historical and result["as_of"]:
        age = (today - date.fromisoformat(result["as_of"])).days
        if age >= CURRENT_MAX_AGE_DAYS - 1:
            warning = (f"Closes dated {result['as_of']} are {age} calendar days old. "
                       f"Portfolio totals expire after {CURRENT_MAX_AGE_DAYS} days. Refresh prices in Overview.")
            st.warning(warning)
            sources = (warning, *sources)
    windows = position_windows(profile.history, result["horizons"])
    if section != "Stress test" and any(w["changes"] and w["opening"] for w in windows.values()):
        for period, window in windows.items():
            if window["opening"]:
                window["comparison"] = opening_return(window["opening"], result, period, checks, today=today)
    if note := _position_timing(profile, result, windows):
        st.warning(note)
    if section == "Stress test":
        from src.holdings_risk import render_holdings_risk, scenario_baskets
        from src.holdings_scenarios import render_portfolio_scenarios
        if risk_focus:
            from src.holdings_alerts import render_risk_focus
            with actual:
                focus = render_risk_focus(st, risk_focus, profile, result, limits, checks, benchmarks,
                                          datetime.now(timezone.utc))
                if focus:
                    risk_links["limits"] = focus
        adjusted = render_holdings_risk(st, result, confirmed=profile.confirmed, sources=sources,
                                        opening_window=windows.get("21"), checks=checks, today=today,
                                        benchmarks=benchmarks, now=datetime.now(timezone.utc),
                                        drawdown_limit=(limits or {}).get("drawdown"))
        if adjusted and profile.confirmed and not profile.unmatched and not historical and not history_unverified:
            from src.holdings_gap_trends import render as render_trends
            fund, fits = adjusted
            render_trends(st, profile, result, checks, benchmarks, fund, fits[fund], datetime.now(timezone.utc))
            if st.checkbox("Which recurring shortfalls lack a shared business test?", key="hp-gap-discover"):
                risk_links["discover"] = st.container(), adjusted
            if st.checkbox("Did my shared business concerns show up in these shortfalls?", key="hp-gap-links"):
                risk_links["gaps"] = st.container(), adjusted
        if not history_unverified and (result["unknown_splits"] or result["horizons"]["21"]["reason"]):
            st.button("Open price refresh in Overview", key="hp-risk-refresh-options",
                      help="Review the available checks. Opening Overview makes no requests.",
                      on_click=st.session_state.__setitem__, args=("hp-section", "Overview"))
        selected = ()
        if result["totals"]["value"] and len(result["positions"]) > 2:
            selected = st.multiselect("Test a group together", [r["ticker"] for r in result["positions"]],
                                      placeholder="Choose two or more holdings", key="hp-group")
        st.html(view.stress(result, selected))
        baskets = None
        if profile.confirmed and not historical and not history_unverified:
            baskets, _ = scenario_baskets(profile.history, checks, today, result)
        render_portfolio_scenarios(st, result, confirmed=profile.confirmed, revision=profile.revision,
                                   limits=limits, baskets=baskets)
    elif section == "Performance":
        _performance(st, result, checks, benchmarks, windows)
    else:
        st.html(view.overview(result))
        st.html(view.performance(result, windows))
    st.caption(_METHOD)
    if section != "Stress test":
        for line in sources:
            if line.startswith(("QQQ", "SPY")):
                st.caption(line)
    if section == "Performance" and not historical and not history_unverified:
        from src.holdings_cash_flows import render_cash_flows
        render_cash_flows(st, profile, checks, today=today)
    return result, sources, windows, benchmarks, risk_links or None


def render_holdings(st, rows, updates, checks, *, profile_key, project_root):
    if not rows or not positions_enabled(profile_key):
        return
    estimate_focus = st.session_state.pop("hp-expectation-focus", None)
    valuation_focus = st.session_state.pop("hp-valuation-focus", None)
    research_focus = st.session_state.pop("hp-research-focus", None)
    business_focus = st.session_state.pop("hp-business-focus", None)
    release_focus = st.session_state.pop("hp-release-focus", None)
    result_focus = st.session_state.pop("hp-result-focus", None)
    thesis_focus = st.session_state.pop("hp-thesis-focus", None)
    shared_focus = st.session_state.pop("hp-shared-focus", None)
    hypothesis_focus = st.session_state.pop("hp-hypothesis-focus", None)
    risk_focus = st.session_state.pop("hp-risk-focus", None)
    gap_question = st.session_state.pop("hp-gap-question", None)
    gap_focus = st.session_state.pop("hp-gap-focus", None)
    with st.expander("Portfolio review", key="holdings-review", on_change="rerun") as panel:
        if not panel.open:
            return
        now = datetime.now(timezone.utc)
        today = now.date()
        scope = dict(profile_key=profile_key, project_root=project_root)
        tracked = tuple(issuer for issuer, _, _ in rows)
        identities = tuple((i.ticker, i.sec_cik) for i in tracked)
        stored = st.session_state.get("personal-sec-filings:local")
        unverified = st.session_state.get("personal-sec-filings:local:unverified") == identities
        # Keep the same safe messages in the report. Never export raw exceptions or session state.
        report_warnings = []

        def warn(message):
            st.warning(message)
            report_warnings.append(message)

        if unverified:
            # A transient check cannot establish whether a previous split or amendment was omitted.
            checks = {}
            warn("Portfolio prices, financial comparisons and filing-based valuations are withheld until "
                 "Monitor history can be verified. Check your private backup for filing and split history. "
                 "You can still open saved evidence in Thesis.")
        elif stored and stored[0] == identities:
            # A membership change clears all price checks. Only the earlier
            # split restriction can reach Setup until the next explicit check.
            limits = {(row["ticker"], row["sec_cik"]): {"split_review_date": row["_pending_split"]}
                      for row in stored[1] if not row.get("_history") and row.get("_pending_split")}
            checks = {**checks, **limits}
        try:
            profile = load_position_profile(profile_key, tracked, project_root=project_root)
        except (ValueError, OSError):
            st.warning("The private position sheet could not be verified. Check the tracked list and reopen Monitor.")
            return
        if profile.unmatched or not profile.positions:
            render_positions_editor(st, tracked, checks=checks, today=today, **scope)
            return
        index = {(issuer.ticker, issuer.sec_cik): issuer for issuer in tracked}
        issuers = tuple(index[row.identity] for row in profile.positions)
        selected_issuer = None
        if business_focus is not None:
            revision, identity = business_focus
            if not unverified and profile.confirmed and revision == profile.revision and index.get(identity) in issuers:
                from src.holdings_business_history import _scope
                st.session_state.update({"hp-section": "Financials", "hp-drivers": True,
                                         "hp-business-measures": True, _scope(profile.revision, "company"): identity})
            else:
                st.session_state["hp-section"] = "Business review"
                st.warning("The position sheet or Monitor history changed. Reopen the business before editing.")
        if research_focus is not None:
            revision, identity = research_focus
            if not unverified and revision == profile.revision and index.get(identity) in issuers:
                selected_issuer = index[identity]
                st.session_state["hp-section"] = "Financials"
            else:
                st.warning("Recheck the position sheet and Monitor history before opening this company.")
        if valuation_focus is not None:
            if not unverified and valuation_focus in tuple(p.identity for p in profile.positions):
                st.session_state["hp-section"] = "Valuation"
                st.session_state[f"holdings-valuation:{profile_key}:company"] = valuation_focus[0]
            else:
                st.warning("Recheck the holding and Monitor history before opening this valuation.")
        section = st.radio("Portfolio view", _SECTIONS, horizontal=True, key="hp-section", label_visibility="collapsed")
        if section != "Stress test":
            st.session_state.pop("hp-paired-check", None)
        if section != "Financials" or unverified:
            st.session_state.pop("hp-pair-evidence", None)
        if section != "Valuation" or unverified:
            st.session_state.pop("hp-repeat-review", None)
            st.session_state.pop("hp-reporting-review", None)
            st.session_state.pop("hp-capital-review", None)
            st.session_state.pop("hp-capital-saved", None)
        if section != "Business review":
            st.session_state.pop("hp-next-business", None)
            st.session_state.pop("hp-sales-conflict", None)
        if "hp-reading-return" in st.session_state:
            from src.holdings_daily_session import return_to_session
            return_to_session(st, profile, not unverified)
        st.caption(_status(profile) + (" · Edit in Setup." if not profile.confirmed else ""))
        if section == "Setup":
            from src.holdings_challenge_trial import render_trial
            render_positions_editor(st, tracked, checks=checks, today=today, **scope)
            render_benchmarks(st, today=today, **scope)
            st.caption("Update company closes in Monitor → Latest filings and prices. "
                       "Update Workbench statements and peers in Financials.")
            render_trial(st)
            return
        settings = None
        if not unverified and (section in ("Overview", "Valuation")
                               or (profile.confirmed and section in ("Stress test", "Financials"))):
            from src.holdings_alerts import alert_settings
            settings = alert_settings(st, **scope)
        limits = settings[0] if profile.confirmed and settings else None
        if section == "Overview" and not unverified:
            from src.holdings_alerts import render_alerts
            coverage_panel = st.container()
            render_price_refresh(st, tracked, **scope, today=today, now=now, issuers=issuers,
                                 position_revision=profile.revision, alert_settings=settings)
            inbox_panel = st.container()
        risk_links = None
        if section in ("Overview", "Performance", "Stress test"):
            analysis = _analysis(st, profile, checks, scope, today, section, history_unverified=unverified,
                                 limits=limits, risk_focus=risk_focus)
            if not analysis:
                return
            result, sources, windows, benchmarks, risk_links = analysis
            if "hp-paired-check" in st.session_state and "gaps" not in (risk_links or {}):
                st.session_state.pop("hp-paired-check")
                st.caption("The fixed comparison is closed. Reopen it from Daily research when prices are available.")
            if gap_focus and "discover" not in (risk_links or {}):
                st.warning("The joint price comparison is unavailable. Reopen Daily research.")
            if section == "Overview":
                followups = _follow_ups(st, result, rows, updates, checks, confirmed=profile.confirmed)
            elif risk_links is None:
                return
        if section == "Financials":
            from src.holdings_refresh import render_holdings_refresh
            render_holdings_refresh(st, issuers, focus=selected_issuer, **scope)
        if section == "Overview" and result["historical"]:
            st.download_button("Download historical price review",
                               data=printable_review(result, {}, profile, provenance=sources, windows=windows),
                               file_name=f"portfolio-history-{result['as_of']}.html", mime="text/html",
                               key="hp-history-export", on_click="ignore")
            return
        versions = {}
        snapshots, saved_inventories, unavailable = _saved_research(warn, issuers, scope, history=versions)
        history = None
        if section in ("Valuation", "Overview") and not unverified:
            # Price comparisons have their own ten-save window. EPS checks need every retained statement.
            history = versions
        if unverified:
            unavailable.update(identities)
            if section in ("Financials", "Valuation"):
                snapshots = {}
        inventories, prior = _apply_prior_filing_checks(
            st.session_state, issuers, _inventories(st.session_state, issuers, saved_inventories),
            now=datetime.now(timezone.utc))
        # A failed check can lack a retained inventory. It still cannot verify a current comparison.
        incomplete = prior | unavailable | {
            key for key, check in checks.items()
            if check.get("filing_status") not in (None, "checked") or check.get("filing_comparison_incomplete")
        }
        if prior:
            dates = ", ".join(f"{key[0]} ({inventories[key]['observed_at'][:10]})" for key in sorted(prior))
            notice = (f"Latest Monitor filing check incomplete for {dates}. The listed dates are the last verified "
                      "checks. Previously superseded figures remain withheld.")
            warn(notice)
        if section == "Business review":
            from src.holdings_business_review import render_business_review
            from src.holdings_dashboard import filing_coverage

            if unverified or not profile.confirmed:
                st.info("Confirm holdings in Setup and verify Monitor history to compare businesses.")
                return
            coverage = filing_coverage(profile.positions, rows, checks, updates=updates, incomplete=incomplete, now=now)

            def review_sources(*, disclosures=True):
                # Reading a judgment alone should not load disclosures or an unheld company's history.
                summaries = {}
                if disclosures:
                    summaries, warnings = load_disclosures(issuers, **scope, today=today, inventories=inventories,
                                                           unavailable=unavailable, versions=versions)
                    for warning in warnings:
                        warn(warning)
                verified = {k: v for k, v in snapshots.items() if k not in unavailable}
                eligible = {k: v for k, v in inventories.items() if k not in prior and k not in unavailable}
                research = _watchlist(st, rows, updates, checks, {p.identity for p in profile.positions},
                                      verified, eligible, versions, incomplete, scope, now)
                return {k: v for k, v in summaries.items() if k not in incomplete}, research

            render_business_review(st, issuers, profile, project_root, now, checks=checks, inventories=inventories,
                                   snapshots=quarter_sources(snapshots, versions), coverage=coverage, history=versions,
                                   incomplete=incomplete, review_sources=review_sources, journal_rows=rows)
            return
        summaries, warnings = load_disclosures(issuers, **scope, today=today, inventories=inventories,
                                              unavailable=unavailable, versions=versions)
        for message in warnings:
            warn(message)
        if risk_links is not None:
            eligible = {k: v for k, v in summaries.items() if k not in incomplete}
            if "limits" in risk_links:
                from src.holdings_alerts import render_limit_links
                panel, baskets = risk_links["limits"]
                with panel:
                    render_limit_links(st, profile, project_root, eligible, now, result, baskets)
            if "discover" in risk_links:
                from src.holdings_dashboard import filing_coverage
                from src.holdings_gap_questions import render as render_questions
                panel, (fund, fits) = risk_links["discover"]
                status = filing_coverage(profile.positions, rows, checks, updates=updates, incomplete=incomplete, now=now)
                held = {p.identity for p in profile.positions}
                research = _watchlist(st, rows, updates, checks, held, snapshots, inventories, versions, incomplete,
                                      scope, now)
                with panel:
                    render_questions(st, profile, project_root, eligible, checks, benchmarks, now, fund, fits,
                                     inventories, status, research, focus=gap_focus)
            if "gaps" in risk_links:
                from src.holdings_linked_shortfalls import render
                panel, (fund, fits) = risk_links["gaps"]
                with panel:
                    render(st, profile, project_root, eligible, now, fund, fits[fund],
                           price_inputs=(result, checks, benchmarks))
            return
        if history is not None or section in ("Thesis", "Financials"):
            from src.holdings_dashboard import filing_coverage
            coverage = filing_coverage(profile.positions, rows, checks, updates=updates, incomplete=incomplete, now=now)
        searches, comparisons, thesis_targets = {}, {}, {}
        if not unverified and section in ("Overview", "Thesis"):
            from src.holdings_explanation_search import thesis_search
            from src.holdings_post_earnings import _checked_inventory
            from src.holdings_thesis_filings import ThesisTarget, filed_test
            verified = {k: v for k, v in snapshots.items() if k not in unavailable}
            quarter_inputs = quarter_sources(verified, versions)
            for issuer, evidence, follow in rows:
                key = issuer.ticker, issuer.sec_cik
                if issuer != evidence.issuer or key not in coverage or not follow.journal:
                    continue
                if key not in incomplete and key in quarter_inputs and follow.journal.invalidation_conditions:
                    checked = _checked_inventory(issuer, inventories.get(key), checks.get(key, {}), coverage[key], now)
                    if comparison := filed_test(issuer, follow, quarter_inputs[key], checked, now):
                        comparisons[key] = comparison
                filing = comparisons[key].receipt if key in comparisons else ""
                if key in summaries:
                    searches[key] = thesis_search(issuer, follow, summaries[key], inventories.get(key),
                                                  checks.get(key, {}), coverage[key], now, profile.revision, filing=filing)
                if key in incomplete:
                    continue
                note = searches[key].key if key in searches and searches[key].ranked else ""
                if note or filing:
                    thesis_targets[key] = ThesisTarget(profile.revision, note, filing)
        shared = {}
        if (not unverified and profile.confirmed and not profile.unmatched and not thesis_focus
                and section in ("Overview", "Thesis")):
            from src.holdings_shared_theses import shared_conditions
            shared = shared_conditions(profile, rows, comparisons, inventories, now)
        if section == "Overview":
            if not unverified:
                from src.holdings_daily import render_daily
                from src.holdings_dashboard import render_dashboard
                from src.holdings_drivers import hypothesis_targets
                from src.holdings_events_ui import render_earnings_exposure
                from src.holdings_filing_feedback import render_first_forecast
                from src.holdings_filing_links import render_filing_links
                from src.holdings_filing_valuation import render_filing_valuation
                from src.holdings_intelligence import overview_expectations, render_intelligence
                from src.holdings_post_earnings import checked_figure_tests, prepare_daily_results, render_post_earnings
                from src.holdings_review_inbox import render_review_inbox
                from src.holdings_shared_theses import findings
                if followups:
                    incomplete.update(followups["incomplete_checks"])
                with inbox_panel:
                    alerts = render_alerts(st, result, profile, issuers, checks, benchmarks, history, inventories,
                                           settings=settings, coverage=coverage, now=now, **scope)
                    estimates = overview_expectations(st, project_root)
                    agenda_dates = {}
                    calendar = render_earnings_exposure(
                        st, issuers, result, profile, inventories, checks=checks, benchmarks=benchmarks,
                        summaries=summaries, incomplete=incomplete, entries=estimates, snapshots=quarter_inputs,
                        limits=limits, release_focus=release_focus, agenda_dates=agenda_dates, **scope)
                    reports = render_intelligence(
                        st, issuers, rows, inventories, result, now=now, confirmed=profile.confirmed,
                        checks=checks, benchmarks=benchmarks,
                        project_root=project_root, prior_checks=incomplete, entries=estimates, snapshots=quarter_inputs,
                        coverage=coverage)
                    resolve_targets, daily_tests, declines = prepare_daily_results(
                        reports if estimates is not None else (), profile, quarter_inputs, inventories, checks,
                        coverage, incomplete, now, project_root, estimates or ())
                    assessment_cache = {}
                    targets = None
                    if result_focus is not None:
                        identity, target = result_focus
                        targets = resolve_targets(assessment_cache)
                        if targets.get(identity) == target:
                            st.session_state.update({"hp-post-earnings": True, "hp-post-period": "Direct quarters",
                                                     "hp-post-issuer": identity, "hp-post-business-first": True})
                        else:
                            st.session_state["hp-post-earnings"] = False
                            st.warning("Results changed or could not be verified. Review the latest Daily research.")
                    rising = render_post_earnings(
                        st, issuers, profile, verified, inventories, checks, benchmarks,
                        coverage=coverage, incomplete=incomplete, entries=estimates, reports=reports,
                        result=result, now=now, project_root=project_root, summaries=summaries,
                        timing_available=calendar is not None, versions=versions, sources=quarter_inputs,
                        daily_tests=daily_tests, assessment_cache=assessment_cache, declines=declines)
                    if targets is None:
                        targets = resolve_targets(assessment_cache)
                    inbox = render_review_inbox(st, issuers, rows, updates, checks, profile=profile,
                                                today=today, inventories=inventories, **scope)
                with coverage_panel:
                    valuation = partial(render_filing_valuation, st, profile=profile, result=result, history=versions,
                                        project_root=project_root)
                    evidence = dict(issuers=index, snapshots=quarter_inputs, inventories=inventories,
                                    checks=checks, coverage=coverage, incomplete=incomplete, now=now)
                    linked = partial(render_filing_links, st, profile=profile, result=result, root=project_root,
                                     summaries=summaries, **evidence)
                    tests_for = partial(checked_figure_tests, profile=profile, root=project_root, now=now,
                                        prior=daily_tests)
                    forecast = partial(render_first_forecast, st, entries=estimates, valuation=valuation, tests_for=tests_for,
                                       linked_review=linked, **evidence)
                    research = _watchlist(st, rows, updates, checks, {p.identity for p in profile.positions},
                                          verified, inventories, versions, incomplete, scope, now)
                    current_notes = {k: v for k, v in summaries.items() if k not in incomplete}
                    render_daily(st, result, alerts=alerts, calendar=calendar, reports=reports,
                                 followups=followups, coverage=coverage, inbox=inbox,
                                 profile=profile, project_root=project_root, follow_up_forecast=forecast,
                                 portfolio_context=evidence, agenda_dates=agenda_dates, searches=searches, locks=estimates,
                                 comparisons=comparisons, shared=tuple(findings(shared, profile.revision)),
                                 model_history=versions, gap_inputs=(benchmarks, current_notes),
                                 note_inputs=(current_notes, research), priority_inputs=(rows, updates),
                                 confirmed=profile.confirmed, now=now, result_targets=targets,
                                 rising=rising, can_compare=bool(versions) and not profile.unmatched,
                                 thesis_targets={k: t for k, t in thesis_targets.items() if k not in incomplete},
                                 assumptions=hypothesis_targets(
                                     project_root, profile, summaries, now,
                                     watchlist=research,
                                     thresholds={item.threshold.identity: item.threshold
                                                 for _, item, _ in reports or () if item.threshold}))
                    render_dashboard(st, result, rows, checks, snapshots, inventories, unavailable,
                                     coverage=coverage, profile=profile, window=windows.get("1"), now=now,
                                     history=history)
                    if not result["historical"] and not result.get("history_unverified"):
                        from src.holdings_reporting_board import render as reporting_board
                        reporting_board(st, profile, estimates, versions, evidence)
            st.caption("The private download includes positions, benchmark attribution, verified drawdown and recovery "
                       "when available, a −20% stress test and "
                       "available transcribed disclosures. Journal entries and unsaved scenarios stay out.")
            report = printable_review(result, summaries, profile, provenance=sources, windows=windows,
                                      warnings=report_warnings)
            st.download_button("Download private review", data=report,
                               file_name="portfolio-review.html", mime="text/html", key="hp-export", on_click="ignore")
            return
        if section == "Financials":
            from src.holdings_drivers import render_operating_metrics
            from src.holdings_earnings_review import render_earnings_review
            from src.holdings_expectations import render_expectations
            from src.holdings_fundamentals import render_holdings_fundamentals
            from src.holdings_guidance import render_guidance
            from src.holdings_kpi_review import render_kpi_review
            from src.holdings_sources import render_source_search
            all_quarters = quarter_sources(snapshots, versions)
            if not unverified:
                eligible = {k: v for k, v in inventories.items() if k not in prior and k not in unavailable}
                verified = {k: v for k, v in snapshots.items() if k not in unavailable}
                quarter_inputs = {k: v for k, v in all_quarters.items() if k in verified}
                if gap_question:
                    from src.holdings_gap_questions import reopen
                    funds, _ = benchmark_review(**scope, today=today)
                    reopen(st, gap_question, profile, project_root,
                           {k: v for k, v in summaries.items() if k not in incomplete}, checks, funds, now)
                target = st.session_state.get("hp-pair-evidence")
                if not (estimate_focus or hypothesis_focus or selected_issuer or gap_question or target):
                    from src.holdings_forecast_rehearsal import render as rehearse
                    if rehearse(st, project_root, issuers, quarter_inputs, inventories, checks, coverage,
                                incomplete, now, profile):
                        return
                research = _watchlist(st, rows, updates, checks, {p.identity for p in profile.positions},
                                      verified, eligible, versions, incomplete, scope, now)
                if target is not None:
                    from src.holdings_daily_notes import render_focus
                    render_focus(st, target, profile, project_root,
                                 {k: v for k, v in summaries.items() if k not in incomplete}, research, now)
                    return
                render_operating_metrics(st, issuers, summaries, eligible, **scope,
                                         profile=profile, checks=checks, focus=hypothesis_focus, limits=limits,
                                         coverage=coverage, watchlist=research,
                                         snapshots={k: v for k, v in quarter_inputs.items() if k not in incomplete},
                                         revision=profile.revision, now=datetime.now(timezone.utc))
                render_earnings_review(st, issuers, quarter_inputs, today=today, inventories=inventories,
                                       profile_key=profile_key)
                render_expectations(st, issuers, quarter_inputs, today=today, inventories=inventories,
                                    focus=estimate_focus, incomplete=incomplete, checks=checks,
                                    confirmed=profile.confirmed and not profile.unmatched, profile=profile,
                                    coverage=coverage, summaries=summaries, watchlist=research, **scope)
                render_guidance(st, issuers, profile, quarter_inputs, eligible, checks, project_root=project_root,
                                now=now, coverage=coverage, incomplete=incomplete)
                render_kpi_review(st, issuers, all_quarters, today=today, inventories=inventories, **scope)
            render_source_search(st, issuers, rows, summaries, inventories, today=today,
                                 profile_key=profile_key, prior_checks=prior)
            render_holdings_fundamentals(st, issuers, all_quarters, today=today, inventories=inventories,
                                         prior_checks=prior, **scope)
            if summaries:
                st.html(view.disclosures(summaries))
        elif section == "Valuation":
            from src.holdings_alerts import valuation_alert
            from src.holdings_earnings_hurdle import render_hurdle
            from src.holdings_growth_review import render_growth_review
            from src.holdings_portfolio_valuation import render_portfolio_valuation
            from src.holdings_valuation import render_holdings_valuation
            from src.holdings_valuation_monitor import render_valuation_monitor
            alert_for = None
            hurdle_for = None
            if history is not None:
                history = {k: v for k, v in history.items() if k not in unavailable}
                if "hp-reporting-review" in st.session_state:
                    from src.holdings_daily_window import render as review_window
                    context = dict(issuers=index, checks=checks, inventories=inventories, coverage=coverage,
                                   incomplete=incomplete, now=now)
                    review_window(st, st.session_state["hp-reporting-review"], profile, project_root, history, context,
                                  {key: row for key, row in summaries.items() if key not in incomplete})
                    return
                if "hp-repeat-review" in st.session_state:
                    from src.holdings_daily_repeat import render as review_rule
                    context = dict(issuers=index, checks=checks, inventories=inventories, coverage=coverage,
                                   incomplete=incomplete, now=now)
                    review_rule(st, st.session_state["hp-repeat-review"], profile, project_root, history, context)
                    return
                if "hp-capital-review" in st.session_state:
                    from src.holdings_capital_review import render as review_capital
                    context = dict(issuers=index, checks=checks, inventories=inventories, coverage=coverage,
                                   incomplete=incomplete, now=now)
                    review_capital(st, st.session_state["hp-capital-review"], profile, project_root, history, context)
                    return
                if saved := st.session_state.pop("hp-capital-saved", None):
                    st.success(f"{saved[0]} · Capital basis saved privately on this model.")
                if settings and settings[1]:
                    alert_for = partial(valuation_alert, bands=settings[1], profile=profile, checks=checks,
                                        history=history, inventories=inventories, coverage=coverage, now=now)
                render_valuation_monitor(st, issuers, history, inventories=inventories,
                                         today=today, profile_key=profile_key, coverage=coverage,
                                         bands=settings[1] if settings else None, checks=checks)
                if profile.confirmed and not profile.unmatched and history and st.checkbox(
                        "Compare open and reported quarterly estimates with my DCF", key="hp-sales-benchmark"):
                    from src.holdings_estimate_benchmark import render as compare_locks
                    context = dict(issuers=index, checks=checks, inventories=inventories, coverage=coverage,
                                   incomplete=incomplete, now=now)
                    compare_locks(st, profile, project_root, history, context,
                                  summaries={key: row for key, row in summaries.items() if key not in incomplete})
                from src.holdings_dcf_outcomes import render as render_dcf_outcomes
                render_dcf_outcomes(st, issuers, history, inventories, checks, coverage, now, profile.revision,
                                    project_root=project_root, profile=profile, incomplete=incomplete,
                                    summaries={key: row for key, row in summaries.items() if key not in incomplete})
                if profile.confirmed and not profile.unmatched and history and st.checkbox(
                        "Stress discount rates across saved DCF models", key="hp-dcf-rates"):
                    from src.holdings_dcf_rates import render_rates
                    eligible = {k: v for k, v in summaries.items() if k not in incomplete}
                    render_rates(st, issuers, profile, history, checks, inventories, coverage, incomplete, now,
                                 root=project_root, summaries=eligible)
                selection = render_growth_review(st, issuers, profile, checks, history, inventories=inventories,
                                                 coverage=coverage, now=now, summaries=summaries, **scope)
                hurdle_for = partial(render_hurdle, st, history=history, inventories=inventories,
                                     checks=checks, coverage=coverage, now=now, profile=profile,
                                     project_root=project_root, selection=selection)
                render_portfolio_valuation(st, issuers, profile, checks, history, inventories=inventories,
                                           coverage=coverage, today=today, profile_key=profile_key, limits=limits)
            render_holdings_valuation(st, issuers, snapshots, today=today, profile_key=profile_key,
                                      inventories=inventories, history=history, alert_for=alert_for,
                                      hurdle_for=hurdle_for, checks=checks)
            if summaries:
                st.html(view.disclosures(summaries, details=False))
        else:
            if shared or shared_focus is not None:
                from src.holdings_shared_theses import render_shared
                render_shared(st, profile, shared, checks, now, shared_focus)
            _thesis(st, issuers, rows, updates, summaries, snapshots, today, searches=searches,
                    comparisons=comparisons, targets=thesis_targets, focus=thesis_focus)
