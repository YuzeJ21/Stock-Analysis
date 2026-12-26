"""Owner-confirmed learning from one linked estimate and its checked original 10-Q."""
from dataclasses import asdict
import fcntl
from hashlib import sha256

from src.company_research_notes import CompanyNotesScope, load_company_notes, notes_paths
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_expectations import MatchedEstimate, _direct_quarter, _read, _theses, _thesis_index
from src.holdings_fundamentals import _inventory
from src.holdings_profile import _profile, positions_enabled
from src.personal_refresh_store import monitor_cache_revision
from src.personal_research_list import _json, _list_directory, _read_list
from src.research_record_authoring import (
    AuthoringSaveResult, authoring_draft_digest, build_authoring_draft, confirm_authoring_preview,
    preview_authoring_record,
)
from src.research_record_authoring_ui import _render_preview
from src.research_thesis_journal import _parse_timestamp


_STATES = {"Supported": "supported", "Mixed": "mixed", "Not supported": "not_supported",
           "Inconclusive": "inconclusive"}


def lesson_reference(row):
    """Bind the owner's exact judgment and test, not just the result being assessed."""
    return sha256(_json(asdict(row))).hexdigest()


def _assessment_id(figure, anchor):
    identity = (figure.entry.identity_fields(), anchor["accession"], anchor["accepted_at"],
                str(figure.reported.normalize()))
    return "estimate-" + sha256(_json(identity)).hexdigest()


def _matches(row, figure, thesis, anchor, cutoff):
    entry = figure.entry
    return (row.outcome_id == _assessment_id(figure, anchor)
            and row.original_thesis_entry_id == thesis.entry_id and row.thesis_id == thesis.thesis_id
            and row.observation_start == entry.saved_at
            and row.observation_end == row.source_published_at == anchor["accepted_at"]
            and row.source == "SEC 10-Q"
            and row.source_ref == f"{anchor['source_url']} · {entry.basis} · {entry.end}"
            and _parse_timestamp("recorded_at", thesis.recorded_at) <= _utc_timestamp(entry.saved_at)
            and _parse_timestamp("reviewed_at", row.reviewed_at) <= cutoff)


def _same_estimate(row, entry):
    return (row.outcome_id.startswith("estimate-") and row.observation_start == entry.saved_at
            and row.source_ref.endswith(f" · {entry.basis} · {entry.end}"))


def _existing(outcomes, figure, thesis, anchor, now):
    """A correction changes the result ID, but cannot make an assessed estimate new again."""
    record_id = _assessment_id(figure, anchor)
    candidates = [r for r in outcomes if r.outcome_id == record_id or _same_estimate(r, figure.entry)]
    if not candidates:
        return None
    if len(candidates) != 1 or not _matches(candidates[0], figure, thesis, anchor, now):
        raise ValueError("Check the previously assessed result in Notes.")
    return candidates[0]


def assessment_state(figure, anchor, root, now, cache):
    """Classify only figures already matched to the currently checked original filing."""
    entry = figure.entry
    if not entry.thesis_ref:
        return "No thesis link"
    key = entry.ticker, entry.sec_cik
    if key not in cache:
        try:
            notes = load_company_notes(CompanyNotesScope("local", *key), project_root=root)
            cache[key] = _thesis_index(notes, key), notes.outcomes
        except (OSError, ValueError, RecursionError):
            cache[key] = {}, ()
    theses, outcomes = cache[key]
    thesis = theses.get(entry.thesis_ref)
    if not thesis or _parse_timestamp("recorded_at", thesis.recorded_at) > _utc_timestamp(entry.saved_at):
        return "Check Notes"
    try:
        return "Confirmed" if _existing(outcomes, figure, thesis, anchor, now) else "Open"
    except ValueError:
        return "Check Notes"


def _previous_lesson(issuer, entries, snapshot, inventory, *, root, cutoff, start, basis, locked_at=None):
    """Determine what was known when estimating, but check filing integrity through today's cutoff."""
    key = issuer.ticker, issuer.sec_cik
    as_of = locked_at or cutoff
    if as_of > cutoff:
        return None
    before = as_of.date() < start
    candidates = [e for e in entries if (e.ticker, e.sec_cik) == key and e.thesis_ref and e.basis == basis
                  and _iso_date(e.end) < min(start, as_of.date())
                  and (_utc_timestamp(e.saved_at).date() < _iso_date(e.start)) == before]
    if not candidates or not snapshot or not inventory:
        return None
    notes = load_company_notes(CompanyNotesScope("local", *key), project_root=root)
    for entry in sorted(candidates, key=lambda e: e.end, reverse=True):
        rows = [r for r in notes.outcomes if _same_estimate(r, entry)
                and (not locked_at or _parse_timestamp("reviewed_at", r.reviewed_at) < locked_at)]
        if not rows:
            continue
        checked = _inventory(issuer, inventory, cutoff)
        anchor = original_period_filing(checked, entry.end) if checked else None
        thesis = _thesis_index(notes, key).get(entry.thesis_ref)
        if len(rows) != 1 or not anchor or not thesis:
            return None
        quarter, _ = _direct_quarter(issuer, snapshot, inventory, cutoff, entry.end)
        if not quarter or not quarter.matches(entry):
            return None
        figure = MatchedEstimate(entry, quarter.figures[basis])
        if _matches(rows[0], figure, thesis, anchor, as_of):
            return figure, rows[0], anchor["source_url"]
        return None
    return None


def render_previous_lesson(st, issuer, entries, snapshot, inventory, **draft):
    try:
        prior = _previous_lesson(issuer, entries, snapshot, inventory, **draft)
    except (OSError, ValueError, RecursionError):
        st.caption("Could not verify an earlier assessment. Check Notes before reusing a lesson.")
        return
    if not prior:
        return
    figure, row, url = prior
    entry = figure.entry
    timing = "Before" if _utc_timestamp(entry.saved_at).date() < _iso_date(entry.start) else "During"
    state = row.outcome_state.replace("_", " ").capitalize()
    st.markdown(f"**Last comparable lesson · {entry.ticker} · {figure.label}** · {timing} the quarter")
    lines = [f"Next test · {row.learning}"]
    if entry.reason:
        lines.append(f"Original assumption · {entry.reason}")
    lines.append(f"{state} · Reviewed {row.reviewed_at[:10]} · {row.summary}")
    lines.append(f"Reported minus estimated · USD {figure.difference:+,f}")
    if entry.low_usd:
        lines.append(f"{entry.range_label} · {entry.range_result(figure.reported)}")
    st.text("\n".join(lines), width="stretch")
    st.link_button(f"Original 10-Q · {entry.end}", url, key="hp-prior-" + row.outcome_id)
    return lesson_reference(row)


def _confirm(root, profile, cache, entry, thesis, preview, draft, paths):
    # The current render rechecks the 10-Q. Also guard against a concurrent sheet or Monitor change.
    with _list_directory(root) as directory:
        if directory is None or not positions_enabled("local"):
            raise ValueError("Local portfolio required")
        fcntl.flock(directory, fcntl.LOCK_SH)
        key = entry.ticker, entry.sec_cik
        current = _profile(directory, _read_list(directory, "local"))
        estimates, _ = _read(directory)
        if (current.unmatched or current.revision != profile.revision
                or key not in {p.identity for p in current.positions}
                or monitor_cache_revision(directory, "local") != cache or entry not in estimates
                or _theses(root, key).get(entry.thesis_ref) != thesis):
            raise ValueError("Estimate context changed")
        # The reviewed timestamp is part of the exact preview. A later lock must not inherit this unsaved lesson.
        previewed_at = _parse_timestamp("previewed_at", preview.previewed_at)
        if any((e.ticker, e.sec_cik) == key and _utc_timestamp(e.saved_at) > previewed_at for e in estimates):
            return AuthoringSaveResult(
                "preview_stale", "Another estimate for this holding was locked after preview. "
                "Preview again to record this lesson after that estimate.",
                preview.record_kind, "", preview.destination_label, write_performed=False,
            )
        return confirm_authoring_preview(preview, current_draft=draft, paths=paths, active_profile_key="local",
                                         active_ticker=entry.ticker, active_kind="outcome", confirm_reviewed=True)


def render_estimate_outcome(st, figure, thesis, anchor, *, profile, evidence, project_root, now):
    """Only called for figures in the checked comparison table with a resolved original revision."""
    entry = figure.entry
    scope = CompanyNotesScope("local", entry.ticker, entry.sec_cik)
    if not positions_enabled("local") or not entry.thesis_ref:
        return
    # The result identity survives a fresh check. A preview is specific to the evidence actually displayed.
    record_id = _assessment_id(figure, anchor)
    try:
        paths = notes_paths(scope, project_root=project_root)
        outcomes = load_company_notes(scope, project_root=project_root).outcomes
        existing = _existing(outcomes, figure, thesis, anchor, now)
    except (OSError, ValueError, RecursionError):
        st.caption("Check the original thesis and outcomes in Notes before assessing this estimate.")
        return
    if existing:
        state = existing.outcome_state.replace("_", " ").capitalize()
        st.text(f"My assessment · {state} · {existing.reviewed_at[:10]}\n{existing.summary}\n"
                f"Next test · {existing.learning}", width="stretch")
        return

    stored = st.session_state.get("personal-sec-filings:local")
    cache = stored[2][1] if stored and len(stored) == 3 and stored[2] else None
    context = str(project_root), record_id, profile.revision, cache, evidence
    key = "hp-assess-" + sha256(_json(context)).hexdigest()[:24]
    pending = key + "-pending"
    if not st.checkbox(f"Assess my {figure.label} assumption", key=key):
        st.session_state.pop(pending, None)
        return
    st.caption("This records a learning outcome in Notes for the linked thesis revision. "
               "Your estimate, thesis disposition and review date stay unchanged.")
    state = st.radio("How did the evidence affect this assumption?", list(_STATES), index=None,
                     horizontal=True, key=key + "-state")
    finding = st.text_area("What did you learn from this result?", max_chars=480, key=key + "-finding").strip()
    lesson = st.text_area("What will you test next time?", max_chars=320, key=key + "-lesson").strip()
    reviewer = st.text_input("Reviewer", max_chars=80, key=key + "-reviewer").strip()
    validate = st.button("Preview assessment", key=key + "-preview")
    if not all((state, finding, lesson, reviewer)):
        st.session_state.pop(pending, None)
        if validate:
            st.warning("Choose an assessment and complete the finding, next test and reviewer.")
        return

    preview = st.session_state.get(pending)
    if not validate and not preview:
        return
    stamp = now.isoformat() if validate else preview.previewed_at
    draft = build_authoring_draft("outcome", profile_key="local", ticker=entry.ticker, fields=dict(
        thesis_id=thesis.thesis_id, original_thesis_entry_id=thesis.entry_id, reviewer=reviewer,
        observation_start=entry.saved_at, observation_end=anchor["accepted_at"], reviewed_at=stamp,
        source="SEC 10-Q", source_ref=f"{anchor['source_url']} · {entry.basis} · {entry.end}",
        source_published_at=anchor["accepted_at"], outcome_state=_STATES[state],
        summary=f"{figure.label} · {entry.start} to {entry.end} · Estimated USD {figure.target:,f} · "
                f"Reported USD {figure.reported:,f}. {finding}", learning=lesson))
    if validate:
        preview = preview_authoring_record(draft, paths=paths, previewed_at=stamp, generated_id=record_id)
        if preview.state != "reviewable":
            st.session_state.pop(pending, None)
            st.warning("Could not preview this assessment. Check the original thesis and existing outcomes in Notes.")
            return
        st.session_state[pending] = preview
    if preview.draft_digest != authoring_draft_digest(draft):
        st.session_state.pop(pending, None)
        st.caption("The assessment changed. Preview the edited version before saving.")
        return
    _render_preview(st, preview)
    confirmed = st.checkbox("I reviewed this assessment and its filing", key=key + "-confirm-" + preview.receipt)
    if st.button("Save assessment in Notes", key=key + "-save-" + preview.receipt, disabled=not confirmed) and confirmed:
        st.session_state.pop(pending, None)
        try:
            result = _confirm(project_root, profile, cache, entry, thesis, preview, draft, paths)
            if result.state == "preview_stale":
                st.warning(result.reason)
                return
            if result.state in {"saved", "save_pending_reload"}:
                if preview.record in load_company_notes(scope, project_root=project_root).outcomes:
                    st.success("Assessment saved in Notes.")
                    return
        except (OSError, ValueError, RecursionError):
            pass
        st.warning("Save could not be verified. Check Notes and reopen the current estimate before retrying.")
