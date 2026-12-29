"""Explain thesis review prompts without interpreting private notes or changing decisions."""
from dataclasses import dataclass, field
from datetime import datetime, timezone

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_concentration import stock_exposure
from src.holdings_event_moves import render_estimate_moves
from src.holdings_expectations import ExpectationReview, expectation_review, expectations
from src.holdings_fundamentals import _inventory
from src.holdings_kpi_review import CheckedThreshold, preferences, review_threshold
from src.monitor_brief import note_query, research_values
from src.research_thesis_journal import _parse_timestamp
from src.verified_workbench_evidence import _private_evidence_available, accession_counts


@dataclass
class ReviewSignals:
    baseline: datetime | None = None
    thesis: str = ""
    decision: str = ""
    condition: str = ""
    condition_at: datetime | None = None
    challenge: str = ""
    observed: str = ""
    documents: list = field(default_factory=list)
    reasons: list = field(default_factory=list)
    estimates: ExpectationReview | None = None
    prior_kpi: tuple[str, str] | None = None
    threshold: CheckedThreshold | None = None
    gap: str = ""
    first_review: bool = False


def _recorded(entry):
    return _parse_timestamp("recorded_at", entry.recorded_at).astimezone(timezone.utc)


def latest_thesis_item(thesis, rows, now):
    """Use the same active revision and UTC cutoff for display and local evidence searches."""
    return next((r for r in reversed(rows) if r.thesis_id == thesis.thesis_id
                 and _recorded(thesis) < _recorded(r) <= now), None)


def render_thesis_context(st, issuer, follow, now):
    """Display only the active revision's notes. Publication and owner recording have distinct dates."""
    journal = follow.journal
    if follow.note_status == "unavailable" or (journal and (
            journal.profile_key != "local" or journal.ticker != issuer.ticker)):
        st.warning("The saved journal could not be verified.")
        return
    if not journal or not journal.current_thesis:
        st.caption("No saved thesis.")
        return
    thesis = journal.current_thesis
    if _recorded(thesis) > now:
        st.warning("Check the date of the current thesis.")
        return
    st.caption(f"{issuer.ticker} · Thesis recorded {thesis.recorded_at}")
    st.text(thesis.summary, width="stretch")
    review = journal.latest_thesis_review
    if review and _recorded(review) <= now:
        st.text(f"{journal.thesis_disposition or 'Review'} · {review.recorded_at}\n{review.summary}", width="stretch")
    else:
        review = None
    for label, rows in (("Supports", journal.supporting_evidence), ("Challenges", journal.conflicting_evidence),
                        ("Revisit if", journal.invalidation_conditions)):
        item = latest_thesis_item(thesis, rows, now)
        if not item:
            continue
        when = "Recorded after review" if review and _recorded(item) > _recorded(review) else "Recorded"
        st.text(f"{label} · {item.summary}\n{item.source} · {item.source_ref} · Published {item.source_published_at}"
                f"\n{when} {item.recorded_at}", width="stretch")
    return thesis


def review_signals(issuer, follow, inventory, *, now):
    """Compare SEC acceptance times with the owner's active revision or later explicit review."""
    journal = follow.journal
    if follow.note_status == "unavailable" or (journal and (
            journal.profile_key != "local" or journal.ticker != issuer.ticker)):
        return ReviewSignals(gap="Verify the private journal.")
    if not journal or not journal.current_thesis:
        return ReviewSignals(gap="Write a thesis to start comparing evidence.", first_review=True)
    thesis, decision = journal.current_thesis, journal.latest_thesis_review
    baseline = _recorded(decision or thesis)
    if baseline > now or _recorded(thesis) > baseline:
        return ReviewSignals(gap="Verify the journal dates.")
    item = ReviewSignals(baseline=baseline, thesis=thesis.summary, decision=journal.thesis_disposition)
    if follow.journal_due and follow.journal_due <= now.date().isoformat():
        item.reasons.append("Review due")
    elif decision and not follow.journal_due and decision.evidence_direction in {
            "requires_review", "insufficient_evidence"}:
        item.reasons.append("Open review")
    condition = latest_thesis_item(thesis, journal.invalidation_conditions, now)
    if condition:
        item.condition, item.condition_at = condition.summary, _recorded(condition)
    for note in reversed(journal.entries):
        if note.entry_id == thesis.entry_id:
            break
        if note.thesis_id != thesis.thesis_id or _recorded(note) > now:
            continue
        if (note.entry_type == "evidence" and note.evidence_direction == "conflicting"
                and _recorded(note) > baseline and not item.challenge):
            item.challenge = note.summary
            item.reasons.append("New conflicting evidence")

    verified = _inventory(issuer, inventory, now)
    if not verified or _utc_timestamp(verified["observed_at"]) <= baseline:
        item.gap = "Refresh filings to cover the time since your review."
        return item
    item.observed = verified["observed_at"]
    periodic = [a for anchors in verified["periods"].values() for a in anchors]
    gaps = verified.get("metadata_gaps", [])
    counts = accession_counts(verified)
    if any(_utc_timestamp(a["accepted_at"]) > baseline for a in gaps):
        item.gap = "Some filing links could not be verified."
    releases = [t["anchor"] for t in verified["review_triggers"] if t["trigger_type"] == "reported_earnings_filing"]
    for anchor in periodic + releases:
        if _utc_timestamp(anchor["accepted_at"]) <= baseline:
            continue
        if counts[anchor["accession"]] != 1:
            item.gap = "Check ambiguous filing versions."
        else:
            item.documents.append(anchor)
    item.documents.sort(key=lambda a: _utc_timestamp(a["accepted_at"]), reverse=True)
    if count := len(item.documents):
        item.reasons.append(f"{count} filing{'s' if count != 1 else ''} since review")
    return item


def overview_expectations(st, project_root):
    """Read one private record for the calendar and thesis prompts in this render."""
    if not _private_evidence_available():
        return None
    try:
        return expectations(project_root)[0]
    except (OSError, ValueError, RecursionError):
        st.warning("Saved expectations could not be verified. The calendar and review prompts exclude them.")
        return None


def render_intelligence(st, issuers, rows, inventories, result, *, now, confirmed, snapshots, entries, project_root,
                        checks, benchmarks, prior_checks=(), coverage=None):
    if (result["historical"] or result.get("history_unverified") or not _private_evidence_available()):
        return
    try:
        choices, rules, revision = preferences(project_root)
    except (OSError, ValueError, RecursionError):
        choices, rules = {}, {}
        st.warning("KPI thresholds could not be verified. The review count excludes them.")
    follows = {issuer: follow for issuer, evidence, follow in rows if issuer == evidence.issuer}
    values = research_values(result)
    reports, flagged = [], []
    for issuer in issuers:
        key = issuer.ticker, issuer.sec_cik
        if key not in values or issuer not in follows:
            continue
        follow = follows[issuer]
        item = review_signals(issuer, follow, inventories.get(key), now=now)
        if entries and (item.baseline or item.first_review):
            item.estimates = expectation_review(issuer, entries, snapshots.get(key), inventories.get(key),
                                               now=now, baseline=item.baseline, incomplete=key in prior_checks)
            if item.estimates:
                if item.estimates.lines:
                    item.reasons.append("Results vs my estimates")
                if item.estimates.gap:
                    item.gap = (item.gap + " " + item.estimates.gap).strip()
        reading = None
        if key in rules:
            if key in prior_checks:
                reading = (None, "Refresh filings before checking the KPI. The latest check is incomplete.", None)
            else:
                reading, item.prior_kpi, item.threshold = review_threshold(
                    issuer, choices[key], rules[key], snapshots.get(key), inventories.get(key),
                    checks.get(key, {}), (coverage or {}).get(key), now, revision)
            if reading[0]:
                item.reasons.append("KPI threshold met")
            elif reading[0] is None:
                item.gap = (item.gap + " Check KPI evidence.").strip()
        reports.append((issuer, item, reading))
        if item.reasons:
            flagged.append(key)
    if not reports:
        return
    title = f"Portfolio intelligence · {len(flagged)} of {len(reports)} holdings with review prompts"
    if flagged and None not in values.values():
        _, weight = stock_exposure(values, flagged)
        title += " · " + view.pct(weight, signed=False) + " of stock value" + ("" if confirmed else " (estimate)")
    with st.expander(title, key="hp-intelligence", on_change="rerun") as panel:
        if not panel.open:
            return reports
        st.caption("Each holding counts once. SEC acceptance times are compared with the last thesis or review "
                   "you saved. A refresh or inbox action never changes that date. Coverage includes saved periodic "
                   "filings and identified earnings releases. Only you decide whether your thesis changed.")
        if not any(reading is not None for _, _, reading in reports):
            st.caption("To flag a specific result, save a KPI in Financials and set a review threshold.")
        first = st.session_state.pop("hp-first-signal", None)
        ordered = sorted(reports, key=lambda r: (r[0].ticker, r[0].sec_cik) != first) if first else reports
        for issuer, item, reading in ordered:
            with st.container(border=True):
                heading = " · ".join(item.reasons) or ("Check evidence" if item.gap else "No new prompt in saved data")
                st.markdown(f"**{issuer.ticker}** · {heading}")
                if item.estimates and item.estimates.lines:
                    from src.holdings_post_earnings import _checked_inventory
                    identity = issuer.ticker, issuer.sec_cik
                    if not _checked_inventory(issuer, inventories.get(identity), checks.get(identity, {}),
                                              (coverage or {}).get(identity), now):
                        st.caption("Saved comparison only. Refresh the filing check before assessing this result.")
                    st.caption(item.estimates.source_label)
                    for line in item.estimates.lines:
                        st.text(line, width="stretch")
                    if not any(doc["source_url"] == item.estimates.source_url for doc in item.documents[:3]):
                        st.link_button(f"Open results for {item.estimates.end}", item.estimates.source_url,
                                       key="hp-intel-result-" + issuer.sec_cik)
                    if item.estimates.accepted_at:
                        render_estimate_moves(st, issuer, item.estimates.accepted_at,
                                              checks.get((issuer.ticker, issuer.sec_cik)), benchmarks,
                                              positions_as_of=result["positions_as_of"], now=now)
                if reading:
                    hit, text, link = reading
                    st.text(text, width="stretch")
                    if hit is False:
                        st.caption("Threshold not met at the displayed observation.")
                    elif hit and not item.threshold:
                        st.caption("Saved KPI only. Verify the current filing and saved research before using "
                                   "the result to revisit a shared assumption.")
                    elif hit and item.baseline:
                        accepted = item.threshold.accepted
                        timing = "after" if accepted > item.baseline else "on or before"
                        st.caption(f"SEC accepted the filing {timing} your thesis or review · "
                                   f"{accepted:%Y-%m-%d %H:%M} UTC. This compares against your current rule. "
                                   "Does the result address the condition you wrote?")
                    if link:
                        st.link_button("Open KPI filing", link, key="hp-intel-kpi-" + issuer.sec_cik)
                    if item.prior_kpi and item.prior_kpi[1] != link:
                        end, url = item.prior_kpi
                        st.link_button(f"Prior KPI period · {end}", url, key="hp-intel-kpi-prior-" + issuer.sec_cik)
                if item.baseline:
                    st.caption(f"Last thesis or review · {item.baseline:%Y-%m-%d %H:%M} UTC"
                               + (f" · {item.decision}" if item.decision else ""))
                    st.text(item.thesis, width="stretch")
                    if item.condition_at:
                        st.text(f"Revisit if · {item.condition}\nTest saved {item.condition_at:%Y-%m-%d %H:%M:%S} UTC",
                                width="stretch")
                    if item.challenge:
                        st.text("Latest conflicting evidence · " + item.challenge, width="stretch")
                    if item.observed:
                        st.caption(f"Filing evidence through {item.observed[:10]} · UTC")
                    for doc in item.documents[:3]:
                        label = "Earnings release" if doc["form"] in ("8-K", "8-K/A") else "Periodic filing"
                        st.link_button(f"{label} · {doc['form']} filed {doc['filed']}", doc["source_url"],
                                       key=f"hp-change-{issuer.sec_cik}-{doc['accession']}")
                    if len(item.documents) > 3:
                        st.caption(f"Showing the latest 3 of {len(item.documents)}. Check filing history in Financials.")
                if item.gap:
                    st.caption(item.gap)
                if item.estimates:
                    target = issuer.ticker, issuer.sec_cik, item.estimates.end
                    st.button(f"Check {issuer.ticker} estimates for {item.estimates.end}",
                              key="hp-intel-estimates-" + issuer.sec_cik, on_click=st.session_state.update,
                              args=({"hp-section": "Financials", "hp-expectation-focus": target},))
                st.button(f"Review {issuer.ticker} in Notes", key="hp-intel-notes-" + issuer.sec_cik,
                          on_click=st.query_params.from_dict, args=(note_query(issuer),))
    return reports
