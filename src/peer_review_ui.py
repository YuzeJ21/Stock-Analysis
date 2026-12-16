"""Inspect existing local peer evidence and preview one operator-reviewed revision."""

from __future__ import annotations

import csv
from dataclasses import replace
from pathlib import Path

import pandas as pd

from src.data_health_peer_readiness import peer_review_tickers
from src.paths import resolve_data_profile
from src.peer_evidence_quality import ALLOWED_PEER_ROLES
from src.peer_mapping_source_review import (
    PeerMappingReviewRow,
    build_peer_mapping_source_review_packet,
    build_peer_mapping_writeback_guard,
)
from src.staged_peer_review import load_staged_peer_review
from src.workspace_authorization import protected_workspace_mode


def render_saved_peer_reviews(st, root: Path, report: pd.DataFrame | None, *, focus: str, operator: bool) -> None:
    if protected_workspace_mode() or resolve_data_profile(project_root=root).name != "local":
        return
    _render_saved(st, root, report, focus, operator)
    _render_staged(st, root, focus, operator)


def _field_label(name: str) -> str:
    return name.replace("as_of_date", "source date").replace("valuation_anchor_eligible", "valuation use").replace("_", " ")


def _render_staged(st, root: Path, focus: str, operator: bool) -> None:
    review = load_staged_peer_review(root)
    if review.warning:
        st.warning(review.warning)
        return
    if not review.rows and not review.excluded and not review.unchanged:
        return

    tickers = sorted({row.ticker for row in review.rows})
    held = sum(bool(row.hold_reasons) for row in review.rows)
    additions = sum(row.status == "new" and not row.hold_reasons for row in review.rows)
    with st.expander("Compare staged peer relationships", expanded=focus in tickers):
        st.caption(
            f"{additions:,} new · {len(review.rows) - additions - held:,} changed · {review.unchanged:,} unchanged · {held:,} held. "
            "This preview leaves saved relationships, coverage and valuation eligibility unchanged."
        )
        if review.excluded:
            reasons = " · ".join(
                f"{count:,} {label.lower().removesuffix('s') if count == 1 else label.lower()}"
                for label, count in review.exclusion_counts
            )
            noun = "row" if review.excluded == 1 else "rows"
            st.caption(f"Excluded {review.excluded:,} {noun}. {reasons}")
        if held or review.excluded:
            st.caption("Resolve held rows and check exclusions before applying this file.")
        if not tickers:
            return
        ticker = st.selectbox(
            "Company with staged changes", tickers, index=tickers.index(focus) if focus in tickers else None,
            key=f"staged-peer-company-{operator}-{focus}",
        )
        if ticker not in tickers:
            return
        rows = [row for row in review.rows if row.ticker == ticker]
        show_saved = any(row.status == "changed" for row in rows)
        comparison = []
        for row in rows:
            item = {
                "Peer": row.peer_ticker, "Change": "Held" if row.hold_reasons else row.status.title(),
                "Group": row.peer_group,
                "Needs review": ", ".join(_field_label(field) for field in row.missing_fields)
                or "Verify source and comparison",
                "Staged date": row.as_of_date, "Staged source": row.source,
            }
            if row.hold_reasons:
                item["Import hold"] = ", ".join(_field_label(reason) for reason in row.hold_reasons)
            if show_saved:
                item["Changed fields"] = ", ".join(_field_label(field) for field in row.changed_fields)
                item.update({"Saved date": row.saved_as_of_date, "Saved source": row.saved_source})
            for label, staged, saved in row.review_fields:
                item[f"Staged {label}"] = staged
                if show_saved:
                    item[f"Saved {label}"] = saved
            comparison.append(item)
        st.dataframe(pd.DataFrame(comparison), hide_index=True, width="stretch")
        st.caption("Check each source, the business model and material differences before using a peer in valuation.")


def _render_saved(st, root: Path, report: pd.DataFrame | None, focus: str, operator: bool) -> None:
    tickers = peer_review_tickers(report)
    if not tickers:
        return
    with st.expander("Review saved peer relationships", expanded=focus in tickers):
        st.caption("These companies have saved peers. Valuation stays on hold until their comparability is verified.")
        ticker = st.selectbox(
            "Company to review", tickers, index=tickers.index(focus) if focus in tickers else None,
            key=f"saved-peer-company-{operator}-{focus}",
        )
        if ticker not in tickers:
            return
        try:
            packet = build_peer_mapping_source_review_packet(root, tickers=ticker)
        except (OSError, ValueError, csv.Error):
            st.warning("Could not read saved peer evidence. Check the local peer files.")
            return
        pairs = {row.proposed_peer_ticker: row for row in packet.rows if row.existing_pair_sha256}
        if not pairs:
            st.warning("No unique saved relationships could be verified for this company.")
            return
        st.dataframe(pd.DataFrame([
            {"Peer": row.proposed_peer_ticker, "Group": row.peer_group, "As of": row.as_of_date, "Source": row.source}
            for row in pairs.values()
        ]), hide_index=True, width="stretch")
        if not operator:
            st.caption("Check each source for a shared business model and material differences. Operator mode can preview revisions.")
            return
        selected = st.selectbox("Peer to review", list(pairs), index=None, key=f"saved-peer-choice-{ticker}")
        if selected in pairs:
            _render_revision(st, root, pairs[selected])


def _render_revision(st, root: Path, row: PeerMappingReviewRow) -> None:
    # Binding the widgets to the original row prevents an acknowledgement
    # carrying over to another peer or to a changed source.
    key = row.existing_pair_sha256
    with st.form(f"peer-review-{key}"):
        st.caption("Preview only. This form leaves the saved relationship and staged file unchanged.")
        group = st.text_input("Peer group", row.peer_group, key=f"group-{key}")
        source = st.text_input("Source reference", row.source, key=f"source-{key}")
        as_of = st.text_input("Source date", row.as_of_date, key=f"as-of-{key}")
        role = st.selectbox("Peer role", sorted(ALLOWED_PEER_ROLES), index=None, key=f"role-{key}")
        eligible = st.selectbox("Use for valuation?", ("Yes", "No"), index=None, key=f"eligible-{key}")
        rationale = st.text_area("Why are these companies peers?", key=f"why-{key}")
        basis = st.text_area("What is comparable and what differs?", key=f"basis-{key}")
        reviewer = st.text_input("Reviewer", key=f"reviewer-{key}")
        reviewed = st.text_input("Review date", placeholder="YYYY-MM-DD", key=f"date-{key}")
        checked = st.checkbox("I checked the source and the proposed comparison.", key=f"checked-{key}")
        if not st.form_submit_button("Preview reviewed row"):
            return
    if not checked:
        st.warning("Check the supporting source before previewing this row.")
        return
    revision = replace(
        row, peer_group=group.strip(), source=source.strip(), as_of_date=as_of.strip(),
        peer_role=role or "", valuation_anchor_eligible=(eligible or "").lower(),
        relationship_rationale=rationale.strip(), comparability_basis=basis.strip(),
        reviewer=reviewer.strip(), review_date=reviewed.strip(), source_proof_status="reviewed", import_row_ready="yes",
    )
    try:
        guard = build_peer_mapping_writeback_guard(root, revision)
    except (OSError, ValueError, csv.Error):
        st.warning("Could not recheck the saved relationship. Reopen the review before continuing.")
        return
    if not guard.csv_row:
        reasons = ", ".join(reason.replace("_", " ") for reason in guard.blocking_reasons)
        st.warning(f"Review required for {reasons}.")
        return
    st.code(f"{guard.csv_header}\n{guard.csv_row}", language="csv")
    st.caption(guard.apply_boundary)
    st.code(guard.validation_command, language="bash")
