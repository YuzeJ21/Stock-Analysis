"""Owner-confirmed learning from one linked estimate and its checked original 10-Q."""
from dataclasses import asdict
from datetime import timedelta
import fcntl
from hashlib import sha256

from src import holdings_review as view
from src.company_research_notes import CompanyNotesScope, load_company_notes, notes_paths
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_expectations import (
    MatchedEstimate, _BASES, _comparable_estimates, _direct_quarter, _read, _theses, _thesis_index,
)
from src.holdings_fundamentals import _inventory, latest_snapshot
from src.holdings_measure_guidance import Comparison, measure_amount, similar_quarter_length
from src.holdings_operating_test import OperatingTest, operating_tests, render_threshold_changes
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


def _source(entry):
    return "SEC 10-Q and owner operating records" if entry.measure_ref else "SEC 10-Q"


def _assessment_id(figure, anchor, operating=None):
    identity = (figure.entry.identity_fields(), anchor["accession"], anchor["accepted_at"],
                str(figure.reported.normalize()))
    if figure.entry.measure_ref:
        if not operating or not operating.receipt:
            raise ValueError("Check the operating test.")
        identity += (operating.receipt,)
    return "estimate-" + sha256(_json(identity)).hexdigest()


def _matches(row, figure, thesis, anchor, cutoff, operating=None):
    entry = figure.entry
    return (row.outcome_id == _assessment_id(figure, anchor, operating)
            and row.original_thesis_entry_id == thesis.entry_id and row.thesis_id == thesis.thesis_id
            and row.observation_start == entry.saved_at
            and row.observation_end == row.source_published_at == anchor["accepted_at"]
            and row.source == _source(entry)
            and row.source_ref == f"{anchor['source_url']} · {entry.basis} · {entry.end}"
            and _parse_timestamp("recorded_at", thesis.recorded_at) <= _utc_timestamp(entry.saved_at)
            and _parse_timestamp("reviewed_at", row.reviewed_at) <= cutoff)


def _same_estimate(row, entry):
    return (row.outcome_id.startswith("estimate-") and row.observation_start == entry.saved_at
            and row.source_ref.endswith(f" · {entry.basis} · {entry.end}"))


def _existing(outcomes, figure, thesis, anchor, now, operating=None):
    """A correction changes the result ID, but cannot make an assessed estimate new again."""
    record_id = _assessment_id(figure, anchor, operating)
    candidates = [r for r in outcomes if r.outcome_id == record_id or _same_estimate(r, figure.entry)]
    if not candidates:
        return None
    if len(candidates) != 1 or not _matches(candidates[0], figure, thesis, anchor, now, operating):
        raise ValueError("Check the previously assessed result in Notes.")
    return candidates[0]


def _assessment_record(figure, anchor, root, now, cache, *, operating=None):
    """Classify only figures already matched to the currently checked original filing."""
    entry = figure.entry
    if not entry.thesis_ref:
        return "No thesis link", None
    if entry.measure_ref and (not operating or operating.problem):
        return "Check test", None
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
        return "Check Notes", None
    try:
        outcome = _existing(outcomes, figure, thesis, anchor, now, operating)
        return ("Confirmed", outcome) if outcome else ("Open", None)
    except ValueError:
        return "Check Notes", None


def assessment_state(figure, anchor, root, now, cache, *, operating=None):
    return _assessment_record(figure, anchor, root, now, cache, operating=operating)[0]


def _operating_conflicts(st, by_result, selection):
    """Count forecasts, including unreviewed ones, only when both comparisons are available."""
    conflicts = []
    for met, outcomes in by_result.items():
        if not outcomes:
            continue
        cases = [entry for entry, within in outcomes if met != within]
        conflicts.extend(cases)
        status, side = ("met", "outside") if met else ("missed", "inside")
        st.caption(f"Condition {status} · {len(cases)} of {len(outcomes)} financial results {side} your range.")
    if not any(by_result.values()):
        return
    st.caption("Counts use forecasts with a locked range, a checked 10-Q and a comparable private reading. "
               "Two forecasts can share a reading. A mismatch raises a question about the assumption, "
               "even before you assess it.")
    if conflicts:
        labels = list(dict.fromkeys(f"{e.ticker} · {e.end}" for e in sorted(conflicts, key=lambda e: e.end,
                                                                          reverse=True)))
        label = (st.selectbox("Quarter with a mismatch", labels, key="hp-conflicts-" + selection)
                 if len(labels) > 1 else labels[0])
        st.button("Inspect mismatch · " + label, key="hp-mismatch-" + selection,
                  on_click=st.session_state.__setitem__, args=(selection, label))


def _split_assessments(records, matched):
    """Compare the owner's assessments of different assumptions tied to one thesis and filing."""
    groups = {}
    for entry, (state, outcome) in records.items():
        if state != "Confirmed" or not outcome or not entry.thesis_ref or entry not in matched:
            continue
        if outcome.outcome_state not in ("supported", "not_supported"):
            continue
        anchor = matched[entry][1]
        key = (entry.end, entry.ticker, entry.sec_cik, entry.start, entry.thesis_ref, anchor["accession"])
        sides = groups.setdefault(key, {"supported": [], "not_supported": []})
        sides[outcome.outcome_state].append(_BASES[entry.basis])
    return [(f"{ticker} · {end}", ", ".join(sides["supported"]), ", ".join(sides["not_supported"]))
            for (end, ticker, *_), sides in sorted(groups.items(), reverse=True) if all(sides.values())]


def _review_table(st, records, matched, tests, selection):
    """Keep owner judgments separate from signed errors and inclusive range hits."""
    rows, inside, outside = [], [], []
    show_tests = any(entry.measure_ref for entry in records)
    by_result = {False: [], True: []}
    for entry, (state, outcome) in records.items():
        difference = band = judgment = "—"
        test = tests.get(entry)
        condition = "—"
        if entry.measure_ref:
            condition = test.summary if test else ("Check test" if entry in matched else "Check 10-Q")
        if outcome:
            judgment = outcome.outcome_state.replace("_", " ").capitalize()
        if entry in matched:
            figure = matched[entry][0]
            difference = view.exact_usd(figure.difference, signed=True)
            band = "No range"
            if entry.low_usd:
                gap = entry.range_distance(figure.reported)
                band = "Below" if gap < 0 else "Above" if gap > 0 else "Inside"
                if test and test.met is not None:
                    by_result[test.met].append((entry, gap == 0))
                if outcome:
                    (outside if gap else inside).append(judgment)
        rows.append((entry.ticker, entry.end, _BASES[entry.basis], difference, band,
                     *((condition,) if show_tests else ()), state, judgment))
    fields = ("Holding", "Quarter end", "Figure", "Difference", "My range",
              *(("My operating test",) if show_tests else ()), "Review", "My judgment")
    st.html(view._wrap(view._table("Forecast results and thesis reviews", fields, rows)))
    st.caption("Each row is one closed forecast. Difference is reported USD minus your estimate. "
               "Only a confirmed assessment matching the current evidence supplies a judgment.")
    if inside:
        st.caption(f"{inside.count('Not supported')} of {len(inside)} reviewed results inside your range "
                   "had a judgment of Not supported.")
    if outside:
        st.caption(f"{outside.count('Supported')} of {len(outside)} reviewed results outside your range "
                   "had a judgment of Supported.")
    if split := _split_assessments(records, matched):
        choices = {label: (positive, negative) for label, positive, negative in split}
        label = (st.selectbox("Quarter with different assessments", list(choices), key="hp-split-" + selection)
                 if len(choices) > 1 else split[0][0])
        positive, negative = choices[label]
        st.caption(f"{label} · Same thesis version and 10-Q · Supported · {positive} · Not supported · {negative}. "
                   "Which part of your reasoning held up? The assessments can address different assumptions.")
        st.button("Revisit both assessments · " + label, key="hp-split-review-" + selection,
                  on_click=st.session_state.__setitem__, args=(selection, label))
    _operating_conflicts(st, by_result, selection)
    render_threshold_changes(st, records, matched, tests)


def history_reviews(st, details, holdings, snapshots, inventories, checks, coverage, root, now, *, selection):
    """Allow the same owner review after a newer quarter displaces the original 10-Q."""
    from src.holdings_post_earnings import _checked_inventory
    from src.verified_workbench_evidence import _private_evidence_available

    closed = [(entry, quarter) for entry, _, _, quarter in details
              if (selection or entry.thesis_ref or entry.measure_ref) and _iso_date(entry.end) < now.date()
              and _utc_timestamp(entry.saved_at) <= now]
    if not closed or not _private_evidence_available():
        return {}
    detail = selection and st.checkbox("Compare forecast accuracy with my thesis reviews",
                                       key="hp-estimate-review-detail")
    packets, matched = {}, {}
    for entry, quarter in closed:
        if not (detail or entry.thesis_ref or entry.measure_ref):
            continue
        if not quarter or not quarter.matches(entry):
            continue
        key = entry.ticker, entry.sec_cik
        if key not in packets:
            packets[key] = _checked_inventory(holdings[key], inventories.get(key), checks.get(key, {}),
                                              coverage.get(key), now)
        packet = packets[key]
        anchor = original_period_filing(packet, entry.end) if packet else None
        if (not anchor or anchor["form"] != "10-Q" or anchor["accession"] != quarter.period.accession
                or anchor["source_url"] != quarter.period.source_url
                or _utc_timestamp(anchor["accepted_at"]) != quarter.accepted_at):
            continue
        evidence = "history", latest_snapshot(snapshots[key])["snapshot_id"], packet["packet_digest"]
        matched[entry] = MatchedEstimate(entry, quarter.figures[entry.basis]), anchor, evidence
    tests = operating_tests(matched, root, now=now)
    if selection:
        cache, records = {}, {}
        for entry, _ in closed:
            if not entry.thesis_ref:
                records[entry] = "No thesis link", None
            elif entry not in matched:
                records[entry] = "Check 10-Q", None
            else:
                figure, anchor, _ = matched[entry]
                records[entry] = _assessment_record(figure, anchor, root, now, cache, operating=tests.get(entry))
        pending = [entry for entry, (state, _) in records.items() if state == "Open"]
        linked = sum(bool(entry.thesis_ref) for entry in records)
        reviewed = sum(outcome is not None for _, outcome in records.values())
        st.caption(f"{reviewed} of {len(records)} closed forecasts reviewed · "
                   f"{len(records) - linked} without a thesis link.")
        if linked:
            st.caption(f"{linked} closed forecasts with a thesis · {reviewed} reviewed · {len(pending)} open · "
                       f"{linked - reviewed - len(pending)} held for evidence or Notes. "
                       "Select a saved quarter to check the original filing and any assessment.")
        if detail:
            _review_table(st, records, matched, tests, selection)
        if pending:
            oldest = min(pending, key=lambda e: (e.end, e.saved_at, e.ticker))
            label = f"{oldest.ticker} · {oldest.end}"
            st.button("Review oldest open forecast · " + label, key="hp-oldest-" + selection,
                      on_click=st.session_state.__setitem__, args=(selection, label))
        return {}
    return {entry: (*values, tests.get(entry)) for entry, values in matched.items()}


def _previous_lesson(issuer, entries, snapshot, inventory, *, root, cutoff, start, basis, end=None,
                     locked_at=None, directory=None, reference=""):
    """Determine what was known when estimating, but check filing integrity through today's cutoff."""
    key = issuer.ticker, issuer.sec_cik
    as_of = locked_at or cutoff
    if as_of > cutoff:
        return None
    candidates = [e for e in _comparable_estimates(entries, key, start, basis, as_of) if e.thesis_ref]
    if not candidates or not snapshot or not inventory:
        return None
    notes = load_company_notes(CompanyNotesScope("local", *key), project_root=root)
    for entry in candidates:
        # Existing links must still resolve to the exact original assessment. A new link
        # uses the same period-length rule as the draft preview and repeat counts.
        if end and not reference and not similar_quarter_length(entry, start, end):
            continue
        rows = [r for r in notes.outcomes if _same_estimate(r, entry)
                and (not locked_at or _parse_timestamp("reviewed_at", r.reviewed_at) < locked_at)]
        if not rows or (reference and not any(lesson_reference(r) == reference for r in rows)):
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
        operating = operating_tests((entry,), root, now=cutoff, directory=directory).get(entry)
        if entry.measure_ref and (not operating or operating.problem):
            return None
        if _matches(rows[0], figure, thesis, anchor, as_of, operating):
            return figure, rows[0], anchor["source_url"]
        return None
    return None


def _other_assessment(issuer, entries, snapshot, inventory, prior, draft):
    """Only the other comparable figure from the same checked filing can challenge this lesson."""
    figure, outcome, url = prior
    entry = figure.entry
    opposed = {"supported": "not_supported", "not_supported": "supported"}.get(outcome.outcome_state)
    if not opposed:
        return
    others = [e for e in entries if e.basis != entry.basis and e.thesis_ref == entry.thesis_ref
              and (e.ticker, e.sec_cik, e.start, e.end) == (entry.ticker, entry.sec_cik, entry.start, entry.end)]
    if len(others) != 1:
        return
    # The saved lesson reference identifies only the selected figure. Preserve its lock cutoff for both.
    other = _previous_lesson(issuer, others, snapshot, inventory, **dict(draft, basis=others[0].basis, reference=""))
    if not other:
        return
    peer, record, source = other
    if (source == url and record.outcome_state == opposed and record.source_published_at == outcome.source_published_at
            and record.original_thesis_entry_id == outcome.original_thesis_entry_id):
        return peer, record


def render_other_assessment(st, issuer, entries, snapshot, inventory, prior, draft):
    try:
        other = _other_assessment(issuer, entries, snapshot, inventory, prior, draft)
    except (OSError, ValueError, RecursionError):
        return
    if not other:
        return
    peer, record = other
    replay = draft.get("locked_at") is not None
    title = "Before lock · Same thesis and quarter" if replay else "Same thesis and quarter"
    judgment = record.outcome_state.replace("_", " ").capitalize()
    st.text(f"{title} · {peer.label} · {judgment} · Reviewed {record.reviewed_at[:10]}\n"
            f"{record.summary}\nNext test · {record.learning}", width="stretch")
    if replay:
        st.caption("This other assessment was available at the time. Whether you used it is unknown.")
    else:
        st.caption(f"What would explain the difference between your assessments? Only the {prior[0].label.lower()} "
                   "lesson can be linked to this estimate.")
    return lesson_reference(record)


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
    st.caption(f"Lesson quarter · {entry.start} to {entry.end}. The two quarters differ in length by at most 14 days.")
    lines = [f"Next test · {row.learning}"]
    if entry.reason:
        lines.append(f"Original assumption · {entry.reason}")
    lines.append(f"{state} · Reviewed {row.reviewed_at[:10]} · {row.summary}")
    lines.append(f"Reported minus estimated · USD {figure.difference:+,f}")
    if entry.low_usd:
        lines.append(f"{entry.range_label} · {entry.range_result(figure.reported)}")
    st.text("\n".join(lines), width="stretch")
    st.link_button(f"Original 10-Q · {entry.end}", url, key="hp-prior-" + row.outcome_id)
    other = render_other_assessment(st, issuer, entries, snapshot, inventory, prior, draft)
    return lesson_reference(row), other


def _confirm(root, profile, cache, entry, thesis, preview, draft, paths, *, operating=None):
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
        if entry.measure_ref:
            # Include changes after the render cutoff, even when only the source changed.
            latest = operating_tests((entry,), root, directory=directory).get(entry)
            if not latest or latest.problem or latest != operating:
                return AuthoringSaveResult(
                    "preview_stale", "The operating evidence changed or is unavailable. Check the test and preview again.",
                    preview.record_kind, "", preview.destination_label, write_performed=False,
                )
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


def _previous_filing(entry, inventory):
    """Use the checked packet for this forecast. An earlier fiscal end alone cannot date the information."""
    if not inventory or (inventory["ticker"], inventory["sec_cik"]) != (entry.ticker, entry.sec_cik):
        return None
    end = (_iso_date(entry.start) - timedelta(days=1)).isoformat()
    prior = original_period_filing(inventory, end)
    current = original_period_filing(inventory, entry.end)
    if not prior or not current or current["form"] != "10-Q":
        return None
    accepted = _utc_timestamp(prior["accepted_at"])
    if accepted >= _utc_timestamp(current["accepted_at"]):
        return None
    locked = _utc_timestamp(entry.saved_at)
    timing = "before lock" if accepted < locked else "after lock" if accepted > locked else "same time as lock"
    return prior, timing


def _interpretation(st, entry, inventory, key):
    if previous := _previous_filing(entry, inventory):
        prior, timing = previous
        label = f"{prior['form']} · {prior['period_end']}"
        accepted = _utc_timestamp(prior["accepted_at"])
        locked = _utc_timestamp(entry.saved_at)
        st.caption(f"Previous {label} · SEC accepted {accepted:%Y-%m-%d %H:%M:%S} UTC · {timing}. "
                   f"Forecast locked {locked:%Y-%m-%d %H:%M:%S} UTC. The company may have released results earlier.")
        st.link_button("Check previous " + label, prior["source_url"], key=key + "-prior")
    else:
        st.caption("Previous filing timing unknown. No verified adjacent original 10-Q or 10-K for this comparison.")
    questions = {
        "Assumption was wrong": "Which fact available at lock challenged the assumption?",
        "Timing shifted": "Which future period or operating measure could show whether the activity shifted?",
        "New information after lock": "What became public after lock? Check whether it was already public elsewhere.",
        "Still unresolved": "What observation would distinguish the possible explanations?",
    }
    choice = st.selectbox("How do you explain the gap? (optional)", tuple(questions), index=None,
                          key=key + "-interpretation", placeholder="Choose your interpretation")
    if choice:
        st.caption(questions[choice])
        return f"My interpretation · {choice}. "
    return ""


def _reviewed_reading(st, outcomes, figure, thesis, anchor, now, operating):
    """Only explain a correction when the original assessment authenticates the reconstructed evidence."""
    if not figure.entry.measure_ref or not operating or operating.problem or not operating.superseded:
        return
    matches = [row for row in outcomes if _same_estimate(row, figure.entry)]
    if len(matches) != 1:
        return
    outcome = matches[0]
    reviewed = _parse_timestamp("reviewed_at", outcome.reviewed_at)
    latest = operating.comparison.reading
    if not reviewed < _utc_timestamp(latest.saved_at) <= now:
        return
    earlier = next((r for r in reversed(operating.superseded) if _utc_timestamp(r.saved_at) <= reviewed), None)
    versions = tuple(v for v in operating.comparison.versions if _utc_timestamp(v.saved_at) <= reviewed)
    if not earlier or not versions:
        return
    original = OperatingTest(operating.rule, Comparison(versions, earlier))
    if original.problem or not _matches(outcome, figure, thesis, anchor, now, original):
        return

    rows = []
    for label, test in (("At assessment", original), ("Latest", operating)):
        reading = test.comparison.reading
        rows.append((label, reading.saved_at, measure_amount(reading.amount, reading.unit),
                     "Met" if test.met else "Missed"))
    fields = ("Evidence", "Reading saved", operating.target.metric, "Original test")
    st.html(view._wrap(view._table("Operating reading at assessment and now", fields, rows)))
    change = f"{rows[0][-1]} → {rows[1][-1]}"
    if rows[0][2] == rows[1][2]:
        change += " · Same amount, updated evidence"
    st.caption(f"Since the {reviewed:%Y-%m-%d %H:%M:%S} UTC assessment · {change}. "
               "Check the dated sources above. The earlier judgment stays in Notes and is excluded from "
               "lessons for the corrected result.")


def render_estimate_outcome(st, figure, thesis, anchor, *, profile, evidence, inventory, project_root, now,
                            operating=None):
    """Only called for figures in the checked comparison table with a resolved original revision."""
    entry = figure.entry
    scope = CompanyNotesScope("local", entry.ticker, entry.sec_cik)
    if not positions_enabled("local") or not entry.thesis_ref:
        return
    if entry.measure_ref and (not profile.confirmed or not operating or operating.problem):
        return
    # The result identity survives a fresh check. A preview is specific to the evidence actually displayed.
    record_id = _assessment_id(figure, anchor, operating)
    outcomes = ()
    try:
        paths = notes_paths(scope, project_root=project_root)
        outcomes = load_company_notes(scope, project_root=project_root).outcomes
        existing = _existing(outcomes, figure, thesis, anchor, now, operating)
    except (OSError, ValueError, RecursionError):
        _reviewed_reading(st, outcomes, figure, thesis, anchor, now, operating)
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
    interpretation = _interpretation(st, entry, inventory, key) if figure.difference else ""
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
    test_summary = f"Owner test · {operating.summary}. " if operating else ""
    draft = build_authoring_draft("outcome", profile_key="local", ticker=entry.ticker, fields=dict(
        thesis_id=thesis.thesis_id, original_thesis_entry_id=thesis.entry_id, reviewer=reviewer,
        observation_start=entry.saved_at, observation_end=anchor["accepted_at"], reviewed_at=stamp,
        source=_source(entry), source_ref=f"{anchor['source_url']} · {entry.basis} · {entry.end}",
        source_published_at=anchor["accepted_at"], outcome_state=_STATES[state],
        summary=f"{figure.label} · {entry.start} to {entry.end} · Estimated USD {figure.target:,f} · "
                f"Reported USD {figure.reported:,f}. {test_summary}{interpretation}{finding}", learning=lesson))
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
            result = _confirm(project_root, profile, cache, entry, thesis, preview, draft, paths, operating=operating)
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
