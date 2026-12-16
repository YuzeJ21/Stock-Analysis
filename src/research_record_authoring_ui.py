"""Streamlit composer for append-only reviewed research records."""

from __future__ import annotations

import csv
import re
from dataclasses import replace
from datetime import UTC, datetime
from functools import partial
from typing import Any, Callable
from uuid import uuid4

from src.accessibility_bridge import (
    authoring_field_error,
    render_authoring_error_binding,
)
from src.research_record_authoring import (
    AuthoringPaths,
    JOURNAL_KINDS,
    THESIS_FOLLOW_UPS,
    AuthoringPreview,
    authoring_draft_digest,
    build_authoring_draft,
    confirm_authoring_preview,
    preview_authoring_record,
)
from src.catalyst_evidence_timeline import load_catalyst_events
from src.research_outcome_review import load_outcomes
from src.research_state_accessibility import (
    ResearchStateMessage,
    research_state_message,
    research_state_message_html,
    research_state_transition_key,
)
from src.research_thesis_journal import JournalEntry, THESIS_DISPOSITIONS, load_journal_entries


FIELD_CONTRACTS = {
    "thesis": (
        "thesis_id",
        "summary",
        "effective_at",
        "reviewer",
        "confidence",
        "review_due_date",
        "supersedes_entry_id",
    ),
    "evidence": (
        "thesis_id",
        "summary",
        "effective_at",
        "reviewer",
        "evidence_direction",
        "source",
        "source_ref",
        "source_published_at",
    ),
    "catalyst": (
        "event_type",
        "title",
        "summary",
        "effective_at",
        "published_at",
        "retrieved_at",
        "source",
        "source_ref",
        "evidence_state",
        "reviewer",
    ),
    "outcome": (
        "thesis_id",
        "original_thesis_entry_id",
        "reviewed_at",
        "observation_start",
        "observation_end",
        "reviewer",
        "outcome_state",
        "summary",
        "source",
        "source_ref",
        "source_published_at",
        "learning",
    ),
    "review": ("thesis_id", "review_disposition", "summary", "reviewer", "confidence",
               "review_due_date", "source", "source_ref"),
    "counter_thesis": ("thesis_id", "summary", "reviewer"),
    "assumption": ("thesis_id", "summary", "reviewer", "annual_metric",
                   "annual_period_end", "annual_test", "annual_usd"),
    "risk": ("thesis_id", "summary", "reviewer", "source", "source_ref", "source_published_at"),
    "invalidation": ("thesis_id", "summary", "reviewer", "source", "source_ref", "source_published_at"),
}

SELECT_OPTIONS = {
    "evidence_direction": ("supporting", "conflicting", "context"),
    "event_type": (
        "earnings",
        "product",
        "regulatory",
        "customer",
        "industry",
        "capital_allocation",
        "management",
        "macro",
    ),
    "evidence_state": (
        "candidate_context_only",
        "supported",
        "still_blocked",
        "skipped",
        "excluded",
    ),
    "outcome_state": ("supported", "mixed", "not_supported", "inconclusive"),
}


def authoring_field_contract(record_kind: str) -> tuple[str, ...]:
    """Return the immutable input fields for one persisted record kind."""

    try:
        return FIELD_CONTRACTS[record_kind]
    except KeyError as exc:
        raise ValueError(f"Unsupported record kind: {record_kind!r}") from exc


def _authoring_scope(
    profile_key: str, ticker: str, *, identity_scope: str | None = None
) -> str:
    scope = f"{profile_key}:{ticker.upper()}"
    if identity_scope is None:
        return scope
    if (
        not isinstance(identity_scope, str)
        or re.fullmatch(r"[0-9]{10}", identity_scope) is None
        or identity_scope == "0000000000"
    ):
        raise ValueError("identity_scope must be a nonzero 10-digit CIK")
    return f"{scope}:cik:{identity_scope}"


def authoring_session_key(
    profile_key: str,
    ticker: str,
    suffix: str,
    *,
    identity_scope: str | None = None,
) -> str:
    """Namespace transient widgets by their locked Company Workbench scope."""

    scope = _authoring_scope(profile_key, ticker, identity_scope=identity_scope)
    return f"research-authoring:{scope}:{suffix}"


def _generated_id(kind: str) -> str:
    return f"{kind}-{uuid4().hex}"


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _scoped_theses(
    paths: AuthoringPaths, profile_key: str, ticker: str
) -> tuple[JournalEntry, ...]:
    return tuple(
        row
        for row in load_journal_entries(paths.journal)
        if row.entry_type == "thesis"
        and row.profile_key == profile_key
        and row.ticker.upper() == ticker.upper()
    )


def _active_thesis(theses: tuple[JournalEntry, ...]) -> JournalEntry | None:
    superseded_ids = {row.supersedes_entry_id for row in theses if row.supersedes_entry_id}
    active = tuple(row for row in theses if row.entry_id not in superseded_ids)
    if len(active) > 1:
        raise ValueError("Journal contains more than one active thesis for this locked scope.")
    return active[0] if active else None


def _field_label(name: str) -> str:
    return name.replace("_", " ").title()


def _sync_locked_thesis_lineage(
    st_api: Any,
    *,
    active_thesis: JournalEntry | None,
    session_key: Callable[[str], str],
) -> None:
    """Refresh immutable ledger identities without replacing editable draft fields."""

    lineage = (
        (active_thesis.thesis_id, active_thesis.entry_id)
        if active_thesis is not None else None
    )
    lineage_key = session_key("locked-thesis-lineage")
    if lineage_key in st_api.session_state and st_api.session_state[lineage_key] != lineage:
        st_api.session_state.pop(session_key("preview"), None)
        st_api.session_state.pop(session_key("confirmed"), None)
    st_api.session_state[lineage_key] = lineage
    locked_fields = {
        "supersedes_entry_id": active_thesis.entry_id if active_thesis is not None else "",
    }
    if active_thesis is not None:
        locked_fields["thesis_id"] = active_thesis.thesis_id
    for name, value in locked_fields.items():
        key = session_key(f"field:thesis:{name}")
        if st_api.session_state.get(key) != value:
            st_api.session_state[key] = value


def _render_field(
    st_api: Any,
    *,
    name: str,
    kind: str,
    profile_key: str,
    ticker: str,
    thesis_options: tuple[tuple[str, str], ...],
    active_thesis: JournalEntry | None,
    current_fields: dict[str, str],
    identity_scope: str | None = None,
) -> str:
    key = authoring_session_key(
        profile_key, ticker, f"field:{kind}:{name}", identity_scope=identity_scope
    )
    label = _field_label(name)
    if name == "annual_metric":
        from src.sec_research_review import FIELDS
        from src.sec_research_review_ui import LABELS
        return st_api.selectbox("Optional SEC annual check", ("", *FIELDS), key=key,
                                format_func=lambda field: LABELS[field] if field else "Note only")
    if name == "annual_test":
        from src.thesis_annual_assumptions import DIRECTIONS
        return st_api.selectbox("Comparison", tuple(DIRECTIONS), key=key, format_func=DIRECTIONS.get)
    if name == "annual_period_end":
        return st_api.text_input("Fiscal year end (YYYY-MM-DD)", key=key)
    if name == "annual_usd":
        return st_api.text_input("Threshold in USD (full dollars)", key=key)
    if name == "review_disposition":
        return st_api.selectbox("Thesis disposition", tuple(THESIS_DISPOSITIONS), index=None,
                                format_func=THESIS_DISPOSITIONS.get, key=key)
    if name == "thesis_id" and kind in THESIS_FOLLOW_UPS:
        return active_thesis.thesis_id
    if name == "thesis_id" and kind == "thesis" and active_thesis is not None:
        return st_api.text_input(
            label,
            disabled=True,
            key=key,
        )
    if name == "thesis_id" and kind in {"evidence", "outcome"}:
        return st_api.selectbox(
            label,
            tuple(dict.fromkeys(thesis_id for thesis_id, _ in thesis_options)),
            key=key,
        )
    if name == "original_thesis_entry_id":
        selected_thesis_id = current_fields.get("thesis_id", "")
        return st_api.selectbox(
            label,
            tuple(entry_id for thesis_id, entry_id in thesis_options if thesis_id == selected_thesis_id),
            key=key,
        )
    if name == "supersedes_entry_id":
        return st_api.selectbox(
            label,
            (active_thesis.entry_id,) if active_thesis is not None else ("",),
            key=key,
        )
    if name in SELECT_OPTIONS:
        return st_api.selectbox(label, SELECT_OPTIONS[name], key=key)
    if name in {"summary", "learning"}:
        return st_api.text_area(label, key=key)
    return st_api.text_input(label, key=key)


def _render_preview(st_api: Any, preview: AuthoringPreview) -> None:
    st_api.markdown("#### Exact append-only preview")
    st_api.caption(
        f"Destination: {preview.destination_label} | Previewed at: {preview.previewed_at}"
    )
    st_api.dataframe(
        [{"Field": name, "Value": value} for name, value in preview.persisted_fields],
        width="stretch",
        hide_index=True,
    )
    st_api.caption(
        "Research-only record. Corrections require a new append-only record; history is never edited or deleted."
    )


def _render_authoring_state_message(
    st_api: Any,
    message: ResearchStateMessage,
    *,
    session_key: str,
) -> None:
    """Render one live transition, then retain it as ordinary visible content."""

    transition_key = research_state_transition_key(message)
    announce = st_api.session_state.get(session_key) != transition_key
    st_api.html(research_state_message_html(message, announce=announce))
    st_api.session_state[session_key] = transition_key


def _show_reloaded_save_receipt(
    st_api: Any,
    *,
    profile_key: str,
    ticker: str,
    paths: AuthoringPaths,
    identity_scope: str | None = None,
) -> None:
    """Show one save receipt only after its persisted record is read back."""

    symbol = ticker.upper()
    scope = _authoring_scope(profile_key, symbol, identity_scope=identity_scope)
    session_key = partial(
        authoring_session_key, profile_key, symbol, identity_scope=identity_scope
    )
    receipt_key = session_key("pending-reload-receipt")
    receipt = st_api.session_state.get(receipt_key)
    if receipt is None:
        return
    del st_api.session_state[receipt_key]
    if not isinstance(receipt, dict):
        message = research_state_message(
            "save_reload_unverified",
            scope=f"{scope}:save",
            title="Save verification incomplete",
            detail=(
                "Saved record could not be reloaded; review the ledger. "
                "Do not save another record until the ledger is inspected."
            ),
            identity="invalid-pending-reload-receipt",
        )
        _render_authoring_state_message(
            st_api,
            message,
            session_key=session_key("state:save"),
        )
        return
    record_kind = str(receipt.get("record_kind") or "").strip().lower()
    record_id = str(receipt.get("record_id") or "").strip()
    try:
        if record_kind in JOURNAL_KINDS:
            record_reloaded = any(
                entry.entry_id == record_id
                and entry.profile_key == profile_key
                and entry.ticker.upper() == symbol
                for entry in load_journal_entries(paths.journal)
            )
        elif record_kind == "catalyst":
            record_reloaded = any(
                event.event_id == record_id
                and event.profile_key == profile_key
                and event.ticker.upper() == symbol
                for event in load_catalyst_events(paths.catalysts)
            )
        elif record_kind == "outcome":
            record_reloaded = any(
                outcome.outcome_id == record_id
                and outcome.profile_key == profile_key
                and outcome.ticker.upper() == symbol
                for outcome in load_outcomes(paths.outcomes)
            )
        else:
            record_reloaded = False
    except (OSError, UnicodeError, csv.Error, ValueError):
        record_reloaded = False
    if record_reloaded:
        message = research_state_message(
            "save_reloaded",
            scope=f"{scope}:{record_kind}",
            title="Record saved",
            detail=(
                f"Saved {record_id}. Corrections require a new append-only record; "
                "history is never edited or deleted."
            ),
            identity=f"{record_kind}:{record_id}",
        )
    else:
        message = research_state_message(
            "save_reload_unverified",
            scope=f"{scope}:{record_kind or 'save'}",
            title="Save verification incomplete",
            detail=(
                "Saved record could not be reloaded; review the ledger. "
                "Do not save another record until the ledger is inspected."
            ),
            identity=f"{record_kind}:{record_id or 'unknown'}",
        )
    _render_authoring_state_message(
        st_api,
        message,
        session_key=session_key("state:save"),
    )


def _selected_pair_source(st_api, profile_key, ticker, identity_scope, session_key):
    """Offer only the exact annual pair displayed for this saved issuer on this rerun."""
    token = st_api.query_params.get("sec_pair")
    if not token or not identity_scope or st_api.query_params.get("online") == "1":
        return {}
    from src.sec_research_review_ui import _pinned_pair
    from src.sec_research_review import compare_reviews
    try:
        before, after = _pinned_pair(profile_key, ticker, token, expected_cik=identity_scope)
        if any(g["reason"] == "rights_policy_changed" for g in compare_reviews(before, after)["gaps"]):
            return {}
    except (OSError, ValueError):
        return {}
    if not st_api.checkbox("Cite the two selected SEC observations", key=session_key("cite:" + token)):
        return {}
    source = f"SEC Companyfacts · {before['accession']} → {after['accession']}"
    st_api.text(source)
    st_api.caption("This preserves the exact evidence IDs. Any reporting gaps still apply.")
    return {"source": source, "source_ref": "sec-pair:" + token}


def render_research_record_authoring(
    *,
    st_api: Any,
    profile_key: str,
    ticker: str,
    paths: AuthoringPaths,
    identity_scope: str | None = None,
) -> None:
    """Render a locked-scope, preview-first authoring composer without direct writes."""
    from src.hosted_access_control import WorkspaceAction, WorkspaceResource
    from src.workspace_authorization import can_workspace_access
    if not can_workspace_access(profile_key, WorkspaceAction.APPEND, WorkspaceResource.RESEARCH_RECORD):
        st_api.caption('Read-only workspace. An editor membership is required to save research records.')
        return

    symbol = ticker.upper()
    scope = _authoring_scope(profile_key, symbol, identity_scope=identity_scope)
    session_key = partial(
        authoring_session_key, profile_key, symbol, identity_scope=identity_scope
    )
    _show_reloaded_save_receipt(
        st_api,
        profile_key=profile_key,
        ticker=symbol,
        paths=paths,
        identity_scope=identity_scope,
    )
    with st_api.expander("Add a reviewed research record", expanded=False):
        st_api.markdown(
            f"Profile: {profile_key} | Ticker: {symbol} — locked to this Company Workbench."
        )
        kind = st_api.selectbox(
            "Record type",
            tuple(FIELD_CONTRACTS),
            format_func=lambda value: value.replace("_", " ").title(),
            key=session_key("kind"),
        )
        thesis_options: tuple[tuple[str, str], ...] = ()
        active_thesis: JournalEntry | None = None
        if kind in JOURNAL_KINDS or kind == "outcome":
            try:
                scoped_theses = _scoped_theses(paths, profile_key, symbol)
                thesis_options = tuple(
                    (row.thesis_id, row.entry_id) for row in scoped_theses
                )
                active_thesis = _active_thesis(scoped_theses)
            except (OSError, ValueError) as exc:
                st_api.error(f"Thesis references could not be loaded; no record can be saved: {exc}")
                render_authoring_error_binding(None)
                return
        if kind not in {"thesis", "catalyst"} and not thesis_options:
            st_api.warning(
                "This record type requires an existing thesis in this locked profile and ticker. "
                "Add and confirm a thesis first."
            )
            render_authoring_error_binding(None)
            return
        if kind == "thesis" and active_thesis is not None:
            st_api.caption(
                "This record will be a revision of the active thesis. "
                f"Lineage {active_thesis.thesis_id} and active entry "
                f"{active_thesis.entry_id} are locked."
            )
        if kind == "thesis":
            _sync_locked_thesis_lineage(
                st_api, active_thesis=active_thesis, session_key=session_key,
            )

        fields: dict[str, str] = {}
        if kind in THESIS_FOLLOW_UPS:
            st_api.caption("Active thesis · " + active_thesis.recorded_at)
            st_api.text(active_thesis.summary)
        if kind == "review":
            st_api.caption("Explain your conclusion in Summary. Cite a source for Supported or Challenged. "
                           "Confidence is optional (0 to 1). Enter the next review date as YYYY-MM-DD "
                           "or leave it blank to clear the previous reminder.")
            fields.update(_selected_pair_source(st_api, profile_key, symbol, identity_scope, session_key))
        for name in authoring_field_contract(kind):
            if name in fields:
                continue
            if name in {"annual_period_end", "annual_test", "annual_usd"} and not fields.get("annual_metric"):
                continue
            fields[name] = _render_field(
                st_api,
                name=name,
                kind=kind,
                profile_key=profile_key,
                ticker=symbol,
                thesis_options=thesis_options,
                active_thesis=active_thesis,
                current_fields=fields,
                identity_scope=identity_scope,
            )
        draft = build_authoring_draft(
            kind, profile_key=profile_key, ticker=symbol, fields=fields
        )
        preview_key = session_key("preview")
        confirmation_key = session_key("confirmed")
        reset_key = session_key("reset-confirmation")
        if st_api.session_state.pop(reset_key, False):
            st_api.session_state.pop(confirmation_key, None)
        validation_attempted = st_api.button(
            "Validate and preview",
            key=session_key("validate"),
            use_container_width=True,
        )
        if validation_attempted:
            st_api.session_state.pop(
                confirmation_key, None
            )
            st_api.session_state[preview_key] = preview_authoring_record(
                draft,
                paths=paths,
                previewed_at=_utc_now(),
                generated_id=_generated_id(kind),
            )
        preview: AuthoringPreview | None = st_api.session_state.get(preview_key)
        field_error = None
        if (
            validation_attempted
            and preview is not None
            and preview.draft_digest == authoring_draft_digest(draft)
            and preview.state == "rejected"
        ):
            field_error = authoring_field_error(
                preview.reason,
                profile_key=profile_key,
                ticker=symbol,
                kind=kind,
            )
            if field_error is not None and identity_scope is not None:
                field_error = replace(
                    field_error, error_id=f"{field_error.error_id}-cik-{identity_scope}"
                )
        render_authoring_error_binding(field_error)
        if preview is None:
            st_api.caption(
                "No record is saved until this draft passes preview and you confirm the exact reviewed source evidence."
            )
            return
        if preview.draft_digest != authoring_draft_digest(draft):
            current_digest = authoring_draft_digest(draft)
            message = research_state_message(
                "draft_changed",
                scope=f"{scope}:{kind}",
                title="Draft changed",
                detail="Validate and preview this edited draft again before saving.",
                identity=f"{preview.receipt or preview.draft_digest}:{current_digest}",
            )
            _render_authoring_state_message(
                st_api,
                message,
                session_key=session_key(f"state:{kind}"),
            )
            return
        if preview.state == "rejected":
            message = research_state_message(
                "validation_rejected",
                scope=f"{scope}:{kind}",
                title="Validation rejected",
                detail=preview.reason,
                identity=f"{preview.draft_digest}:{preview.reason}",
            )
            _render_authoring_state_message(
                st_api,
                message,
                session_key=session_key(f"state:{kind}"),
            )
            return

        message = research_state_message(
            "preview_ready",
            scope=f"{scope}:{kind}",
            title="Preview ready",
            detail="This exact record is ready for review and is not saved.",
            identity=preview.receipt,
        )
        _render_authoring_state_message(
            st_api,
            message,
            session_key=session_key(f"state:{kind}"),
        )
        _render_preview(st_api, preview)
        confirmed = st_api.checkbox(
            "I reviewed this exact record and its source evidence",
            key=confirmation_key,
        )
        if st_api.button(
            "Confirm and save",
            key=session_key("save"),
            use_container_width=True,
        ):
            result = confirm_authoring_preview(
                preview,
                current_draft=draft,
                paths=paths,
                active_profile_key=profile_key,
                active_ticker=symbol,
                active_kind=kind,
                confirm_reviewed=confirmed,
            )
            if result.state in {"saved", "save_pending_reload"}:
                del st_api.session_state[preview_key]
                st_api.session_state[reset_key] = True
                st_api.session_state[
                    session_key("pending-reload-receipt")
                ] = {"record_kind": result.record_kind, "record_id": result.record_id}
                st_api.rerun()
            else:
                st_api.error(result.reason)
