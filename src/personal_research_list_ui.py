"""Explicit local controls for a tracked-issuer list and saved filing inbox."""

from dataclasses import dataclass

from src.online_company_search import ONLINE_COMPANY_SESSION_KEY
from src.personal_filing_check import clear_latest_sec_filing_check, render_latest_sec_filing_check
from src.personal_research_list import (
    FilingUpdates, MAX_TRACKED_ISSUERS, TrackedIssuer, add_research_issuer, check_saved_filing_inbox, filing_review_item,
    load_filing_follow_ups, load_research_list, personal_research_list_enabled, remove_research_issuer,
    research_issuer_choices, saved_research_issuer, tracked_research_access,
)


_ORIGIN_LABEL = {
    "sec_directory": "SEC search result",
    "saved_research": "Verified saved research",
    "reviewed_identity": "Previously reviewed SEC identity",
}
_TRACKED_EVIDENCE_LABEL = {
    "snapshot": "Saved Workbench snapshot",
    "review": "Saved annual filing review",
    "review_held": "Saved annual filing review · Source use held",
    "notes": "Saved issuer notes",
    "search_match": "SEC directory matched this CIK in this session. No saved research found.",
    "search_mismatch": "The SEC search result for this ticker has a different CIK.",
    "search_ambiguous": "The SEC search results do not establish a single issuer for this ticker.",
    "search_needed": "No saved research found for this CIK in this profile.",
}
_INBOX_LABEL = {
    "exact_pair": "Exact filing pair available",
    "historical_pair": "Latest snapshot lacks verified filing metadata. An earlier pair is available for historical review.",
    "later_saved_filing": "Later filing in saved observations",
    "same_filing": "Same filing in the saved observations",
    "ordering_unverified": "Saved filing order could not be verified",
    "one_saved_filing": "One verified saved filing",
    "no_saved_filing": "No verified filing saved for this issuer",
    "unavailable": "Saved filing evidence could not be verified",
    "withheld": "Saved filing use is currently held",
}
_COMPARISON_LABEL = {
    "quarter_over_quarter": "Quarter-over-quarter figures",
    "same_quarter": "Figures reported for the same quarter",
    "same_period_annual": "Figures in the saved annual comparison",
}
_FIGURE_STATUS = {
    "agrees_at_baseline_precision": "Agrees at previous filing precision",
    "differs_at_baseline_precision": "Differs at previous filing precision",
    "changed": "Changed",
    "unchanged": "Unchanged",
    "increased": "Increased",
    "decreased": "Decreased",
}


def _name(issuer):
    name = f"{issuer.ticker} · {issuer.title}" if issuer.title != issuer.ticker else issuer.ticker
    return f"{name} · CIK {issuer.sec_cik}"


TRACKED_SEARCH_KEY = "tracked-company-search"


@dataclass(frozen=True)
class TrackedSearch:
    profile_key: str
    issuer: TrackedIssuer

    @property
    def identity(self):
        return self.issuer.ticker, self.issuer.sec_cik

    def current(self, profile_key, project_root):
        if profile_key != self.profile_key:
            return False
        try:
            return self.issuer in load_research_list(profile_key, project_root=project_root)
        except (OSError, ValueError):
            return False


def _start_filing_search(st, issuer, profile_key, project_root, open_discover=True):
    """Recheck membership on click. Only fill the form, never submit it."""
    search = TrackedSearch(profile_key, issuer)
    if not search.current(profile_key, project_root):
        st.warning("Your research list changed or could not be verified. Choose a tracked company again.")
        return
    st.session_state["online-company-query"] = issuer.ticker
    st.session_state[TRACKED_SEARCH_KEY] = search
    st.session_state.pop(ONLINE_COMPANY_SESSION_KEY, None)
    if open_discover:
        st.query_params.from_dict(dict(mode="research", page="discover"))


def _render_baseline_search(st, saved_rows, profile_key, project_root):
    pending = [row.issuer for row in saved_rows if row.status == "no_saved_filing"]
    if not pending:
        return
    with st.container(horizontal=True, vertical_alignment="bottom"):
        if len(pending) > 1:
            issuer = st.selectbox("Company without a saved filing", pending, format_func=_name,
                                  key="baseline-company:" + profile_key)
        else:
            issuer = pending[0]
        st.button(f"Find {issuer.ticker} in Discover", key="baseline-search:" + profile_key,
                  on_click=_start_filing_search, args=(st, issuer, profile_key, project_root))
    st.caption(f"Select Search company, confirm CIK {issuer.sec_cik}, then save a Workbench snapshot "
               "with the filing to compare future changes.")


def _render_tracked_research(st, issuer, access, profile_key, project_root):
    with st.container(border=True):
        summary, actions = st.columns((3, 2), gap="small")
        with summary:
            st.text(_name(issuer), width="stretch")
            label = _TRACKED_EVIDENCE_LABEL[access.status]
            if access.status in {"search_needed", "search_match"} and access.unavailable_evidence:
                label = "No verified saved research is currently available for this CIK."
            if access.observed_at:
                label += f" · Observed {access.observed_at}"
            if access.period_end:
                label += f" · Filing period ended {access.period_end}"
            st.caption(label)
            if access.unavailable_evidence:
                st.caption(f"Could not verify {', '.join(access.unavailable_evidence)} in this profile.")
        with actions:
            if access.workbench_query is not None:
                label = "Open saved research" if access.status == "snapshot" else (
                    "Open saved issuer notes" if access.status == "notes" else "Open saved filing review")
                st.button(f"{label} for {issuer.ticker}", key="tracked-research-open:" + issuer.sec_cik,
                          on_click=st.query_params.from_dict, args=(access.workbench_query,))
            else:
                st.button(f"Fill SEC search for {issuer.ticker}", key="tracked-research-search:" + issuer.sec_cik,
                          on_click=_start_filing_search, args=(st, issuer, profile_key, project_root, False))


def render_track_company(st, profile_key, ticker, cik, *, project_root, saved_snapshot=None, in_monitor=False):
    """Use the displayed issuer and recheck its exact saved identity on an explicit click."""
    from src.online_company_search import online_company_candidate_for_route

    if not personal_research_list_enabled(profile_key) or (in_monitor and saved_snapshot is None):
        return
    if saved_snapshot is not None and (saved_snapshot["profile_key"], saved_snapshot["ticker"],
                                       saved_snapshot["sec_cik"]) != (profile_key, ticker, cik):
        return
    try:
        tracked = load_research_list(profile_key, project_root=project_root)
        matching = next((issuer for issuer in tracked if issuer.sec_cik == cik), None)
        if matching is not None:
            st.caption('Tracked in My research list.' if matching.ticker == ticker
                       else 'This issuer is tracked under a different ticker.')
            return
        if saved_snapshot is not None:
            qualified = saved_research_issuer(saved_snapshot) is not None
        else:
            candidate = online_company_candidate_for_route(ticker, st.session_state)
            qualified = candidate is not None and candidate['cik'] == cik
            if not qualified:
                choices, _ = research_issuer_choices(profile_key, st.session_state, project_root=project_root)
                qualified = any((issuer.ticker, issuer.sec_cik) == (ticker, cik) for issuer in choices)
    except (OSError, ValueError):
        st.warning('Your research list could not be checked.')
        return
    if not qualified:
        return
    full = len(tracked) >= MAX_TRACKED_ISSUERS
    key = f'company-track:{profile_key}:{ticker}:{cik}'
    if in_monitor:
        key = f"monitor-track:{profile_key}:{ticker}:{cik}:{saved_snapshot['snapshot_id']}"
    if st.button(f'Track {ticker}' if in_monitor else 'Track company', key=key, disabled=full,
                 help='Add this verified issuer to My research list and the Monitor filing inbox.'):
        try:
            snapshot_id = saved_snapshot['snapshot_id'] if saved_snapshot is not None else None
            add_research_issuer(profile_key, ticker, cik, st.session_state, project_root=project_root,
                                saved_snapshot_id=snapshot_id)
        except (OSError, ValueError):
            st.warning('The issuer could not be added. Check its identity and the list limit.')
        else:
            clear_latest_sec_filing_check(st.session_state, profile_key)
            st.rerun()
    if full:
        st.caption('My research list is full. Remove an issuer in Discover before adding another.')


def render_personal_research_list(st, profile_key, *, project_root):
    if not personal_research_list_enabled(profile_key):
        return
    with st.expander("My research list", key="personal-research-list", on_change="rerun") as panel:
        if not panel.open:
            return
        st.caption("Open saved company research or check tracked filings in Monitor. Track up to ten issuers.")
        try:
            tracked = load_research_list(profile_key, project_root=project_root)
        except (OSError, ValueError):
            st.warning("Your research list could not be read.")
            return

        from src.personal_setup import render_personal_setup
        render_personal_setup(st, profile_key, project_root=project_root, tracked=tracked)
        if tracked:
            has_search_handoff = False
            for issuer in tracked:
                access = tracked_research_access(profile_key, issuer, st.session_state, project_root=project_root)
                has_search_handoff |= access.workbench_query is None
                _render_tracked_research(st, issuer, access, profile_key, project_root)
            if has_search_handoff:
                st.caption("After filling the search, select Search company above and confirm the result matches the tracked CIK.")
        else:
            st.caption("Your research list is empty.")
            st.caption("Search by company or ticker above, confirm the SEC identity and select Track company. "
                       "Save your first Workbench observation to compare the next filing in Monitor.")

        if len(tracked) < MAX_TRACKED_ISSUERS:
            try:
                choices, scopes_held = research_issuer_choices(profile_key, st.session_state, project_root=project_root)
            except (OSError, ValueError):
                st.warning("Companies available to add could not be verified.")
            else:
                if scopes_held:
                    st.caption("Some saved issuer scopes could not be listed. Search SEC for another company.")
                tracked_ciks = {issuer.sec_cik for issuer in tracked}
                available = [issuer for issuer in choices if issuer.sec_cik not in tracked_ciks]
                if available:
                    choice = st.selectbox("Company to add", available, index=None,
                        format_func=lambda issuer: f"{_name(issuer)} · {_ORIGIN_LABEL[issuer.origin]}",
                        key="add-research-issuer:" + profile_key)
                    if st.button("Add to my research list", disabled=choice is None,
                                 key="personal-research-list-add:" + profile_key) and choice is not None:
                        try:
                            add_research_issuer(profile_key, choice.ticker, choice.sec_cik, st.session_state,
                                                project_root=project_root)
                        except (OSError, ValueError):
                            st.warning("The issuer could not be added. Check its identity and the list limit.")
                        else:
                            clear_latest_sec_filing_check(st.session_state, profile_key)
                            st.rerun()
                else:
                    st.caption("Search SEC or save a company observation to verify another issuer.")
        if tracked:
            choice = st.selectbox("Company to remove", tracked, index=None, format_func=_name,
                                  key="remove-research-issuer:" + profile_key)
            if st.button("Remove from my research list", disabled=choice is None,
                         key="personal-research-list-remove:" + profile_key) and choice is not None:
                try:
                    remove_research_issuer(profile_key, choice.sec_cik, project_root=project_root)
                except (OSError, ValueError):
                    st.warning("The issuer could not be removed. Reload the list and try again.")
                else:
                    clear_latest_sec_filing_check(st.session_state, profile_key)
                    st.rerun()
        st.button("Open Monitor", key="personal-research-list-monitor:" + profile_key,
                  on_click=st.query_params.from_dict, args=(dict(mode="research", page="monitor"),))


def _render_source(st, label, evidence):
    if evidence.period_start and evidence.period_end:
        period = f" · {evidence.period_start} through {evidence.period_end}"
    else:
        period = f" · Period ended {evidence.period_end}" if evidence.period_end else ""
    st.caption(f"{label} · {evidence.form}{period} · Filed {evidence.filed} · {evidence.accession}")
    st.caption(f"Source observed {evidence.observed_at}")
    if evidence.filing_url:
        st.caption(f"[SEC Companyfacts source]({evidence.source_url})")
    st.link_button(f"Open {label.lower()} SEC filing", evidence.filing_url or evidence.source_url)


def _render_comparison(st, comparison):
    from src.sec_research_review_ui import LABELS, REASONS

    st.markdown(f"**{_COMPARISON_LABEL[comparison.basis]}**")
    st.table([{
        "Reported figure": LABELS[figure.field],
        "Previous": figure.previous or "—",
        "Current": figure.current or "—",
        "Comparison": (f"Held · {REASONS.get(figure.reason, figure.reason)}" if figure.reason
                       else _FIGURE_STATUS[figure.status]),
    } for figure in comparison.figures], hide_index=True)


def _question_source_caption(question):
    return " → ".join(f"{source.form} filed {source.filed} for period ended {source.period_end}"
                      for source in (question.prior, question.current))


def _render_follow_ups(st, issuer, follow_ups):
    questions = follow_ups.open_questions
    if questions:
        st.markdown(f"**{len(questions)} open filing question{'s' if len(questions) != 1 else ''}**")
        if len(questions) > 3:
            selected = st.selectbox("Open filing question", range(len(questions)),
                format_func=lambda index: f"{questions[index].recorded_at[:10]} · {questions[index].text[:90]}",
                key="filing-inbox-question-picker:" + issuer.sec_cik)
            questions = (questions[selected],)
        for question in questions:
            st.text(question.text, width="stretch")
            st.caption(f"{_question_source_caption(question)} · Status saved {question.recorded_at}")
            st.button("Open the question’s filing pair", key="filing-inbox-question:" + question.workbench_query["sec_pair"],
                      on_click=st.query_params.from_dict, args=(question.workbench_query,))
    elif follow_ups.question_scope_status == "available":
        st.caption("No saved filing questions are marked open for this issuer.")
    if follow_ups.question_scope_status in {"unavailable", "incomplete"}:
        st.caption("Some filing question statuses could not be verified.")
    if follow_ups.note_status == "available":
        if follow_ups.journal_due:
            status = "Journal review overdue" if follow_ups.journal_overdue else "Journal review due"
            st.caption(f"{status} · {follow_ups.journal_due}")
        notes = dict(mode="research", page="company-workbench", ticker=issuer.ticker,
                     section="notes", notes_cik=issuer.sec_cik)
        st.button("Open saved issuer notes and follow-ups", key="filing-inbox-notes:" + issuer.sec_cik,
                  on_click=st.query_params.from_dict, args=(notes,))
    elif follow_ups.note_status == "unavailable":
        st.caption("Notes for this issuer could not be verified.")


def _render_inbox_row(st, issuer, row, follow_ups):
    with st.container(border=True):
        st.text(_name(issuer))
        _render_follow_ups(st, issuer, follow_ups)
        if row is None:
            return
        st.write(_INBOX_LABEL[row.status])
        if row.comparison is not None:
            _render_comparison(st, row.comparison)
        if row.baseline is not None and (row.comparison or row.current.accession != row.baseline.accession):
            _render_source(st, "Previous", row.baseline)
        if row.current is not None:
            _render_source(st, "Current" if row.comparison else "Selected", row.current)
        if row.workbench_query:
            if row.status == "historical_pair":
                label = "Reopen historical filing pair"
            elif row.status == "exact_pair" or "sec_pair" in row.workbench_query:
                label = "Reopen exact filing pair"
            else:
                label = "Open saved company evidence"
            st.button(label, key="filing-inbox-workbench:" + issuer.sec_cik,
                      on_click=st.query_params.from_dict, args=(row.workbench_query,))


def _render_review_queue(st, rows, *, newer_filings):
    from src.monitor_brief import check_predates_baseline
    from src.sec_research_review_ui import LABELS

    items = [(item, evidence) for issuer, evidence, follow_ups in rows
             if (item := filing_review_item(issuer, evidence, follow_ups,
                 updates=newer_filings.get((issuer.ticker, issuer.sec_cik), FilingUpdates()))) is not None]
    if not items:
        if len(rows) == 1 and rows[0][1].status == "one_saved_filing":
            st.caption(f"{rows[0][0].ticker} · One verified saved filing. Save a comparable filing to see changes.")
        else:
            st.caption("No filing reviews to act on in your saved evidence.")
        return

    for item, evidence in items:
        with st.container(border=True):
            summary, actions = st.columns((3, 2), gap="small")
            with summary:
                st.text(_name(item.issuer), width="stretch")
                if item.journal_reason:
                    st.caption(item.journal_reason)
                if item.journal_due:
                    status = "Journal review overdue" if item.journal_overdue else "Journal review due today"
                    st.caption(f"{status} · {item.journal_due}")
                earlier_check = False
                for filing in item.updates.periodic:
                    earlier = check_predates_baseline(item.issuer, evidence, filing.observed_at)
                    earlier_check |= earlier
                    label = "Earlier SEC check" if earlier else "Newer SEC filing"
                    st.caption(f"{label} · {filing.form} filed {filing.filed} · Observed {filing.observed_at}")
                if earlier_check:
                    st.caption("The earlier check found a later filing than the saved observation. "
                               "Refresh in Latest filings and prices to verify the difference.")
                for report in item.updates.current_reports:
                    label = " · Results of operations (Item 2.02)" if report.results_item else ""
                    st.caption(f"New current report · [{report.form} filed {report.filed}]({report.source_url})"
                               f"{label} · Observed {report.observed_at}")
                if item.new_filing:
                    st.caption(f"New filing in saved evidence · {item.new_filing.form} filed {item.new_filing.filed}")
                if item.changed_fields:
                    st.caption("Comparable figures changed · " + ", ".join(LABELS[field] for field in item.changed_fields))
                if item.held_status:
                    st.caption("Evidence held · " + _INBOX_LABEL[item.held_status])
                if item.held_fields:
                    st.caption("Figures held · " + ", ".join(LABELS[field] for field in item.held_fields))
                if item.latest_question:
                    label = "open filing question" if item.open_question_count == 1 else "open filing questions"
                    st.caption(f"{item.open_question_count} {label}")
            with actions:
                if item.journal_query:
                    st.button(f"Review {item.issuer.ticker} journal", key="filing-review-journal:" + item.issuer.sec_cik,
                              on_click=st.query_params.from_dict, args=(item.journal_query,))
                for filing in item.updates.periodic:
                    suffix = f" · {filing.form}" if len(item.updates.periodic) > 1 else ""
                    st.link_button(f"Open {item.issuer.ticker} SEC filing{suffix}", filing.source_url)
                question_query = item.latest_question.workbench_query if item.latest_question else None
                if question_query:
                    st.button(f"Open {item.issuer.ticker} filing question", key="filing-review-question:" + item.issuer.sec_cik,
                              on_click=st.query_params.from_dict, args=(question_query,))
                if item.workbench_query and item.workbench_query != question_query:
                    label = (f"Open {item.issuer.ticker} historical filing pair" if item.held_status == "historical_pair"
                             else f"Open {item.issuer.ticker} saved evidence")
                    st.button(label, key="filing-review-evidence:" + item.issuer.sec_cik,
                              on_click=st.query_params.from_dict, args=(item.workbench_query,))


def render_filing_inbox(st, profile_key, *, project_root):
    """Show current local review work and keep provider requests behind an explicit action."""
    if not personal_research_list_enabled(profile_key):
        return
    with st.container(key="personal-filing-inbox"):
        brief = st.container()
        st.markdown("## Filing review queue")
        try:
            saved_rows = check_saved_filing_inbox(profile_key, project_root=project_root)
        except (OSError, ValueError):
            clear_latest_sec_filing_check(st.session_state, profile_key)
            st.warning("Your research list could not be read.")
            return
        if not saved_rows:
            clear_latest_sec_filing_check(st.session_state, profile_key)
            st.caption("Track a company under Saved research below, or find one in Discover.")
            st.caption("Save your first company observation in Workbench. Return here to check filings, "
                       "compare changes and review your notes.")
            st.button("Open Discover", key="personal-filing-inbox-discover:" + profile_key,
                      on_click=st.query_params.from_dict, args=(dict(mode="research", page="discover"),))
            return

        queue = st.container()
        tracked = tuple(row.issuer for row in saved_rows)
        saved_inventories = {(row.issuer.ticker, row.issuer.sec_cik): row.saved_inventory for row in saved_rows}
        newer_filings = render_latest_sec_filing_check(st, tracked, profile_key=profile_key,
                                                       project_root=project_root, saved_inventories=saved_inventories)
        rows = [(row.issuer, row, load_filing_follow_ups(profile_key, row.issuer, project_root=project_root))
                for row in saved_rows]
        from src.monitor_brief_ui import render_brief
        from src.personal_filing_check import latest_refresh_status
        with brief:
            render_brief(st, rows, newer_filings, latest_refresh_status(st.session_state, profile_key),
                         profile_key=profile_key, project_root=project_root)
        with queue:
            _render_baseline_search(st, saved_rows, profile_key, project_root)
            _render_review_queue(st, rows, newer_filings=newer_filings)
        with st.expander("Saved filing figures, sources, and questions", key="filing-inbox-evidence-details",
                         on_change="rerun") as details:
            if details.open:
                for issuer, evidence, follow_ups in rows:
                    _render_inbox_row(st, issuer, evidence, follow_ups)
