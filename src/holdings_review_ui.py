"""Local Research portfolio view. No implicit provider calls or order actions."""
from datetime import datetime, timezone
from html import escape
from pathlib import Path

from yaml import YAMLError

from src import holdings_review as view
from src.config import AppConfig
from src.holding_disclosures import load_disclosures
from src.holdings_analytics import analyze_holdings
from src.holdings_benchmarks import benchmark_review, render_benchmarks
from src.holdings_profile import load_position_profile, positions_enabled
from src.holdings_profile_ui import render_positions_editor
from src.monitor_brief import note_query
from src.online_research_context_store import list_research_contexts
from src.personal_research_list import _workbench_query


_SECTIONS = ("Overview", "Performance", "Stress test", "Financials", "Valuation", "Thesis", "Setup")
_METHOD = ("USD stocks only. Historical changes assume the displayed quantities throughout each period. "
           "Cash, transactions, dividends, taxes, fees and FX are excluded. Monitor uses completed Yahoo "
           "closes with unverified adjustment basis. Benchmark histories can include externally imported closes.")


def _snapshots(st, issuers, scope):
    saved = {}
    for issuer in issuers:
        try:
            matches = list_research_contexts(ticker=issuer.ticker, sec_cik=issuer.sec_cik, limit=1, **scope)
        except (OSError, TypeError, ValueError):
            st.warning(f"{issuer.ticker} · Could not verify the saved research. Other companies remain available.")
            continue
        if matches:
            saved[issuer.ticker, issuer.sec_cik] = matches[0]
    return saved


def _inventories(state, issuers, snapshots):
    current = state.get("personal-sec-filings:local")
    wanted = {(issuer.ticker, issuer.sec_cik) for issuer in issuers}
    matches = {(row["ticker"], row["sec_cik"]): row["_filing_inventory"] for row in (current[1] if current else ())
               if row.get("status") == "checked" and row.get("_filing_inventory")
               and (row["ticker"], row["sec_cik"]) in wanted}
    from src.company_sec_online_preview import _utc_timestamp
    for key, snapshot in snapshots.items():
        saved = snapshot["context"].get("filing_inventory")
        if saved and key in wanted:
            checked_at = _utc_timestamp(matches.get(key, {}).get("observed_at"))
            saved_at = _utc_timestamp(saved.get("observed_at"))
            if saved_at and (not checked_at or saved_at > checked_at):
                matches[key] = saved
    return matches


def _status(profile):
    label = "Confirmed positions" if profile.confirmed else "Estimates · unconfirmed positions"
    return f"{label} as of {profile.as_of} · {len(profile.positions)} holdings"


def printable_review(result, summaries, profile, *, provenance=()):
    """Self-contained price and disclosure report. Exclude note contents and draft scenarios."""
    parts = ['<!doctype html><html lang="en"><head><meta charset="utf-8">',
             '<meta name="viewport" content="width=device-width, initial-scale=1">',
             '<meta name="referrer" content="no-referrer">',
             '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">',
             '<title>Private portfolio review</title><style>body{font:15px/1.5 system-ui;color:#17342c;'
             'max-width:1050px;margin:2rem auto;padding:0 1rem}h2{break-after:avoid}</style></head><body>',
             '<h1>Private portfolio review</h1>', f'<p>{escape(_status(profile))}</p>',
             f'<p>{_METHOD}</p>', view.overview(result), view.performance(result)]
    for line in provenance:
        parts.append(f'<small>{escape(line)}</small><br>')
    for symbol in ("QQQ", "SPY"):
        parts += [f'<h2>21 sessions against {symbol}</h2>', view.attribution(result["horizons"]["21"], symbol)]
    parts += [f'<h2>Price shock · {view.pct(result["totals"]["shock_pct"])}</h2>', view.stress(result),
              view.disclosures(summaries), '<p>Research only. No trading instructions or forecast.</p></body></html>']
    return ''.join(parts).encode("utf-8")


def _thesis(st, issuers, rows, updates, summaries, snapshots, today):
    by_issuer = {(i.ticker, i.sec_cik): follow for i, _, follow in rows}
    st.markdown("#### Thesis reviews")
    st.caption("Research questions are prompts. Only entries you save in Research Notes count as your thesis or review.")
    for issuer in issuers:
        key = issuer.ticker, issuer.sec_cik
        follow = by_issuer[key]
        journal = follow.journal
        update = updates.get(key)
        with st.container(border=True):
            due = follow.journal_due
            timing = ("Review due" if due <= today.isoformat() else "Next review") + " · " + due if due else "Unscheduled"
            st.markdown(f"**{issuer.ticker}** · {timing}")
            if follow.note_status == "unavailable":
                st.warning("The saved journal could not be verified.")
            elif journal and journal.current_thesis:
                st.text(journal.current_thesis.summary, width="stretch")
                if journal.latest_thesis_review:
                    st.text(f"{journal.thesis_disposition} · {journal.latest_thesis_review.summary}", width="stretch")
                for label, entries in (("Supports", journal.supporting_evidence),
                                       ("Challenges", journal.conflicting_evidence),
                                       ("Revisit if", journal.invalidation_conditions)):
                    if entries:
                        st.text(f"{label} · {entries[-1].summary}", width="stretch")
            else:
                st.caption("No saved thesis.")
            if update and (update.periodic or update.current_reports):
                st.caption("A new filing is ready in the filing review queue.")
            if key in summaries:
                st.text("Review question · " + summaries[key]["question"], width="stretch")
            for question in follow.open_questions[:3]:
                st.text(f"Open filing question · {question.text}", width="stretch")
            with st.container(horizontal=True):
                st.button(f"Open {issuer.ticker} notes", key="hp-notes-" + issuer.sec_cik,
                          on_click=st.query_params.from_dict, args=(note_query(issuer),))
                if key in snapshots:
                    query = _workbench_query(issuer, snapshots[key], section="overview")
                    st.button(f"Reopen {issuer.ticker} evidence", key="hp-evidence-" + issuer.sec_cik,
                              on_click=st.query_params.from_dict, args=(query,))


def _performance(st, result, checks, benchmarks):
    st.html(view.performance(result))
    with st.container(horizontal=True):
        period = st.radio("Attribution window", ("1", "5", "21"), index=2, horizontal=True,
                          format_func=lambda v: v + (" session" if v == "1" else " sessions"), key="hp-window")
        fund = st.radio("Compare with", ("QQQ", "SPY"), horizontal=True, key="hp-fund")
    st.html(view.attribution(result["horizons"][period], fund))
    from src.holdings_chart import render_price_path
    render_price_path(st, result, checks, benchmarks, window=period)


def _analysis(st, profile, checks, scope, today, section):
    shock = -20
    if section == "Stress test":
        shock = st.slider("Hypothetical price change (%)", -100, 100, -20, 5, key="hp-shock")
    path = Path(scope["project_root"]) / "config.yaml"
    try:
        config = AppConfig.load(path) if path.is_file() else AppConfig({})
        benchmarks, sources = benchmark_review(**scope, today=today)
        result = analyze_holdings(profile.positions, checks, today=today, benchmarks=benchmarks,
                                  shock_pct=shock, config=config)
    except (OSError, YAMLError, AttributeError, TypeError, ValueError):
        st.warning("Check the position identities, concentration settings and dates before comparing prices.")
        return None
    if section == "Stress test":
        selected = ()
        if result["totals"]["value"] and len(result["positions"]) > 2:
            selected = st.multiselect("Test a group together", [r["ticker"] for r in result["positions"]],
                                      placeholder="Choose two or more holdings", key="hp-group")
        st.html(view.stress(result, selected))
    elif section == "Performance":
        _performance(st, result, checks, benchmarks)
    else:
        st.html(view.overview(result))
        st.html(view.performance(result))
    st.caption(_METHOD)
    if section != "Stress test":
        for line in sources:
            st.caption(line)
    return result, sources


def render_holdings(st, rows, updates, checks, *, profile_key, project_root):
    if not rows or not positions_enabled(profile_key):
        return
    with st.expander("Portfolio review", key="holdings-review", on_change="rerun") as panel:
        if not panel.open:
            return
        today = datetime.now(timezone.utc).date()
        scope = dict(profile_key=profile_key, project_root=project_root)
        tracked = tuple(issuer for issuer, _, _ in rows)
        try:
            profile = load_position_profile(profile_key, tracked, project_root=project_root)
        except (ValueError, OSError):
            st.warning("The private position sheet could not be verified. Check the tracked list and reopen Monitor.")
            return
        if profile.unmatched or not profile.positions:
            render_positions_editor(st, tracked, **scope)
            return
        index = {(issuer.ticker, issuer.sec_cik): issuer for issuer in tracked}
        issuers = tuple(index[row.identity] for row in profile.positions)
        section = st.radio("Portfolio view", _SECTIONS, horizontal=True, key="hp-section", label_visibility="collapsed")
        st.caption(_status(profile) + (" · Edit in Setup." if not profile.confirmed else ""))
        if section == "Setup":
            render_positions_editor(st, tracked, **scope)
            render_benchmarks(st, today=today, **scope)
            st.caption("Update company closes in Monitor → Latest filings and prices. "
                       "Update Workbench statements and peers in Financials.")
            return
        if section in ("Overview", "Performance", "Stress test"):
            analysis = _analysis(st, profile, checks, scope, today, section)
            if not analysis or section != "Overview":
                return
            result, sources = analysis
        if section == "Financials":
            from src.holdings_refresh import render_holdings_refresh
            render_holdings_refresh(st, issuers, **scope)
        snapshots = _snapshots(st, issuers, scope)
        inventories = _inventories(st.session_state, issuers, snapshots)
        summaries, warnings = load_disclosures(issuers, **scope, today=today, inventories=inventories)
        for message in warnings:
            st.warning(message)
        if section == "Overview":
            st.caption("The private download includes positions, benchmark attribution, a −20% stress test and "
                       "available transcribed disclosures. Journal entries and unsaved scenarios stay out.")
            report = printable_review(result, summaries, profile, provenance=sources)
            st.download_button("Download private review", data=report,
                               file_name="portfolio-review.html", mime="text/html", key="hp-export", on_click="ignore")
            return
        if section == "Financials":
            from src.holdings_fundamentals import render_holdings_fundamentals
            render_holdings_fundamentals(st, issuers, snapshots, today=today, inventories=inventories, **scope)
            if summaries:
                st.html(view.disclosures(summaries))
        elif section == "Valuation":
            from src.holdings_valuation import render_holdings_valuation
            render_holdings_valuation(st, issuers, snapshots, today=today, profile_key=profile_key, inventories=inventories)
            if summaries:
                st.html(view.disclosures(summaries, details=False))
        else:
            _thesis(st, issuers, rows, updates, summaries, snapshots, today)
