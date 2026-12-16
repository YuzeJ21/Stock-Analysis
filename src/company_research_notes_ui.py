"""Saved user research notes and follow-ups independent of company model inputs."""

from __future__ import annotations

import csv
from datetime import UTC, datetime
from pathlib import Path

from src.catalyst_evidence_timeline import load_catalyst_events
from src.company_research_notes import (
    CompanyNotesScope,
    load_company_notes,
    notes_index,
    notes_paths,
    notes_query,
    legacy_note_tickers,
)
from src.research_outcome_review import load_outcomes
from src.research_record_authoring import AuthoringPaths
from src.research_record_authoring_ui import render_research_record_authoring
from src.research_thesis_journal import (
    THESIS_DISPOSITIONS, derive_journal_state, load_journal_entries, review_schedule,
)


_READ_ERRORS = (OSError, ValueError, UnicodeError, csv.Error)
_STORE_GAP = (
    "Saved company notes could not be verified. Retain the saved files and check the "
    "notes folder before adding another record."
)


def _legacy_records(paths, profile_key, ticker):
    if not isinstance(paths, AuthoringPaths):
        raise ValueError("Invalid legacy research paths")
    for value in paths.all():
        path = Path(value)
        if path.is_symlink() or (
            path.exists() and not path.is_file()
        ):
            raise ValueError("Legacy research file could not be verified")
    return tuple(
        tuple(row for row in loader(path) if row.profile_key == profile_key and row.ticker.upper() == ticker)
        for loader, path in (
            (load_journal_entries, paths.journal),
            (load_catalyst_events, paths.catalysts),
            (load_outcomes, paths.outcomes),
        )
    )


def _note_state(journal, profile_key, ticker):
    return derive_journal_state(
        journal, profile_key=profile_key, ticker=ticker,
        as_of=datetime.now(UTC).isoformat(),
    )


def _render_summary(st, state):
    if state.current_thesis is None:
        st.caption("No thesis saved for this company note scope.")
    else:
        st.markdown("**Latest thesis**")
        st.text(state.current_thesis.summary)
        review = state.latest_thesis_review
        if review and state.thesis_disposition:
            st.caption(f"Your assessment · {state.thesis_disposition} · {review.recorded_at}")
            st.text(review.summary)
        st.caption(f"{len(state.supporting_evidence)} supporting · {len(state.conflicting_evidence)} conflicting · "
                   f"{len(state.invalidation_conditions)} invalidation conditions · {state.thesis_revision_count} revisions")
        if state.review_prompt:
            st.caption(state.review_prompt)
        if state.confidence_history:
            st.caption(f"Last recorded confidence · {state.confidence_history[-1][1]:.0%}")
    st.caption("Review due: " + (state.review_due_date or "Not recorded"))


def _render_schedule(st, state):
    schedule = review_schedule(state)
    if schedule is None:
        st.caption("Review counts unavailable because schedule entries share a timestamp.")
    elif schedule.due or schedule.upcoming:
        progress = (f"{schedule.completed} of {schedule.due} due completed ({schedule.late} late) · "
                    f"{schedule.deferred} deferred · {schedule.open} open · {schedule.replaced} replaced without assessment"
                    if schedule.due else "No reviews due yet")
        st.caption(f"Scheduled thesis reviews · {progress} · {schedule.upcoming} upcoming")
        st.caption(
            "Only deadlines set before their due day and still scheduled that day count. "
            "The first assessment while due counts as completed for Supported or Challenged, "
            "or deferred for Requires review or Insufficient evidence. "
            "UTC dates use the journal timestamp, which is the preview time for confirmed app entries."
        )


def _available_citations(scope, journal):
    """Read the bounded receipt store once, even if many reviews reference it."""
    tokens = {row.source_ref.removeprefix("sec-pair:") for row in journal
              if row.entry_type == "review" and row.source_ref.startswith("sec-pair:")}
    if not scope or not tokens:
        return set()
    from src import sec_research_review_ui
    from src.sec_research_review import list_reviews
    from src.sec_review_disposition import resolve_pair

    try:
        packets = list_reviews(sec_research_review_ui.PROJECT_ROOT, scope.profile_key, scope.ticker)
    except (ValueError, OSError):
        return set()
    available = set()
    for token in tokens:
        before, _, after = token.partition(".")
        try:
            pair = resolve_pair(packets, before, after, ticker=scope.ticker)
        except ValueError:
            continue
        if pair[0]["sec_cik"] == scope.sec_cik:
            available.add(token)
    return available


def _render_history(st, journal, catalysts, outcomes, scope):
    citations = _available_citations(scope, journal)
    with st.expander("Note history", expanded=False):
        if not journal:
            st.caption("No thesis or evidence history saved.")
        for row in journal:
            category = row.entry_type.replace("_", " ").title()
            if row.entry_type == "review" and row.evidence_direction in THESIS_DISPOSITIONS:
                category += " · " + THESIS_DISPOSITIONS[row.evidence_direction]
            elif row.entry_type == "evidence":
                category += " · " + row.evidence_direction.title()
            st.caption(f"{category} · {row.recorded_at} · {row.entry_id}")
            if row.review_due_date:
                st.caption(f"Review scheduled for {row.review_due_date}")
            st.text(row.summary)
            if row.source_ref:
                if scope and row.entry_type == "review" and row.source_ref.startswith("sec-pair:"):
                    token = row.source_ref.removeprefix("sec-pair:")
                    st.text(row.source)
                    if token not in citations:
                        st.caption("The cited filing pair could not be verified in this profile.")
                    else:
                        query = dict(notes_query(scope), sec_pair=token)
                        st.button("Reopen cited filing pair", key="journal-citation:" + row.entry_id,
                                  on_click=st.query_params.from_dict, args=(query,))
                else:
                    st.text(f"Source: {row.source} · {row.source_ref}")
    with st.expander("Catalyst notes", expanded=False):
        if not catalysts:
            st.caption("No catalyst notes saved.")
        for row in catalysts:
            st.text(row.title)
            st.caption(f"{row.effective_at} · User-recorded evidence state: {row.evidence_state}")
            st.text(row.summary)
            st.text(f"Source: {row.source} · {row.source_ref}")
    with st.expander("Outcome notes", expanded=False):
        if not outcomes:
            st.caption("No outcome notes saved.")
        for row in outcomes:
            st.caption(f"{row.reviewed_at} · User-recorded outcome: {row.outcome_state}")
            st.text(row.summary)
            st.text(row.learning)
            st.text(f"Source: {row.source} · {row.source_ref}")


def render_company_notes(
    st, *, profile_key, ticker, scope=None, legacy_paths=None,
):
    """Read an exact saved note scope and retain explicit preview/confirm authoring."""

    symbol = str(ticker or "").strip().upper()
    if (
        (scope is None) == (legacy_paths is None)
        or scope is not None and (
            not isinstance(scope, CompanyNotesScope)
            or scope.profile_key != profile_key or scope.ticker != symbol
        )
    ):
        st.warning("The requested company note scope does not match this profile and ticker.")
        return
    try:
        if scope is not None:
            loaded = load_company_notes(scope)
            paths = notes_paths(scope)
            journal, catalysts, outcomes = loaded.journal, loaded.catalysts, loaded.outcomes
        else:
            paths = legacy_paths
            journal, catalysts, outcomes = _legacy_records(paths, profile_key, symbol)
        state = _note_state(journal, profile_key, symbol)
    except _READ_ERRORS:
        st.warning(_STORE_GAP)
        return

    st.markdown("### Your company notes")
    if scope is not None:
        st.caption(
            f"{symbol} · CIK {scope.sec_cik} · Profile: {profile_key}. "
            "This is a saved note identity, not proof of a current listing."
        )
    else:
        st.caption(f"{symbol} · Profile: {profile_key} · Existing saved research journal.")
    st.caption(
        "User-authored research records. Notes do not verify source evidence, "
        "change source permissions, or complete company model inputs."
    )
    _render_summary(st, state)
    if scope is not None:
        _render_schedule(st, state)
    _render_history(st, journal, catalysts, outcomes, scope)
    if scope is not None and loaded.record_count:
        from src.private_note_report import enabled, printable_notes
        if enabled(profile_key):
            with st.expander("Private research notebook", key=f"notebook:{profile_key}:{scope.sec_cik}:{symbol}",
                             on_change="rerun") as notebook:
                if notebook.open:
                    st.caption("Includes every saved journal entry, catalyst and outcome for this company. "
                               "Open the downloaded HTML in a browser to print it.")
                    st.download_button("Download private notes", data=printable_notes(loaded, profile=profile_key),
                                       file_name=f"{symbol}-research-notebook.html", mime="text/html",
                                       key=f"notes-export:{profile_key}:{scope.sec_cik}:{symbol}", on_click="ignore")
    render_research_record_authoring(
        st_api=st, profile_key=profile_key, ticker=symbol, paths=paths,
        **({"identity_scope": scope.sec_cik} if scope is not None else {}),
    )


def render_company_notes_monitor(st, *, profile_key, monitor_origin=None,legacy_paths=None):
    """Show user-authored follow-ups separately from saved SEC evidence counts."""

    st.markdown("### User-authored follow-ups")
    st.caption(
        "Saved company notes in this profile. These are user records, "
        "separate from saved SEC evidence and its company counts."
    )
    try:
        index = notes_index(profile_key)
    except _READ_ERRORS:
        st.warning(_STORE_GAP)
        return
    if index.errors:
        st.warning(
            "Some saved company notes could not be verified and are excluded from "
            "this list. Other saved notes remain available."
        )
    scopes = {
        f"{scope.ticker} · CIK {scope.sec_cik}": scope
        for scope in index.scopes if scope.profile_key == profile_key
    }
    legacy_symbols={}
    if legacy_paths is not None:
        try:
            legacy_symbols={f'{ticker} · saved workspace':ticker for ticker in legacy_note_tickers(legacy_paths,profile_key)}
        except _READ_ERRORS:
            st.warning('Existing saved-workspace notes could not be verified. Online issuer notes remain separate.')
    options=tuple(scopes)+tuple(legacy_symbols)
    if not options:
        st.caption("No saved company notes in this profile.")
        return
    from src.private_note_report import enabled, search_notes
    matches = {}
    if scopes and enabled(profile_key):
        term = st.text_input("Search saved issuer notes", max_chars=120,
                             placeholder="Company, thesis, event, outcome or source",
                             key="monitor-note-search:" + profile_key).strip()
        if term:
            matches, gaps = search_notes(profile_key, scopes.values(), term)
            if gaps:
                st.warning("Some issuer notes could not be searched.")
            options = tuple(key for key, item in scopes.items() if item in matches)
            if not options:
                st.caption("No matching issuer notes. Clear the search to see all saved records.")
                return
    label = st.selectbox(
        "Saved company notes", options, key="company-notes-monitor:" + profile_key,
    )
    scope = scopes.get(label)
    if scope in matches:
        result = matches[scope]
        st.text(f"{result.kind} · {result.at[:10]} · {result.detail}", width="stretch")
    ticker=scope.ticker if scope else legacy_symbols[label]
    try:
        journal=(load_company_notes(scope).journal if scope else _legacy_records(legacy_paths,profile_key,ticker)[0])
        state = _note_state(journal, profile_key, ticker)
    except _READ_ERRORS:
        st.warning(_STORE_GAP)
        return
    _render_summary(st, state)
    st.caption((f"CIK {scope.sec_cik} identifies these saved notes. " if scope else
        'These are ticker-scoped saved-workspace records, without a verified current issuer association. ')+
        'Opening them does not refresh listing information or load a company model.')
    query=notes_query(scope) if scope else dict(mode='research',page='company-workbench',ticker=ticker,section='notes')
    st.button(
        f"Open {ticker} notes", key="company-notes-monitor-open:" + profile_key,
        on_click=st.query_params.from_dict, args=(query,),
    )
