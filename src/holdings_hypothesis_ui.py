"""Reopen private business reasoning separately from the price scenario."""
from dataclasses import dataclass, replace
from hashlib import sha256

from src.company_sec_online_preview import _utc_timestamp
from src.holdings_explanation_search import later_test_matches, render_hypothesis_search
from src.holdings_hypothesis_store import HypothesisLink, load_hypotheses, save_hypothesis
from src.holdings_test_review_store import latest_test_review, load_test_reviews, review_digest, save_test_review
from src.personal_research_list import _json


def disclosure_digest(status, rows):
    """Fingerprint only the dated excerpts and status displayed for this question."""
    facts = [(day.isoformat(), topic, excerpt, url) for day, topic, excerpt, url in rows]
    return sha256(_json((status, facts))).hexdigest()


@dataclass(frozen=True)
class HypothesisTarget:
    question: str
    saved_at: str
    names: tuple[str, ...]
    changed: tuple[tuple[str, str], ...]
    missing: tuple[tuple[str, str], ...]
    wording: tuple[tuple[str, str], ...]
    receipt: str
    history_revision: tuple


def _current_groups(rows, evidence_for):
    """One version per event and issuer group. Check the latest reasoning against today's notes."""
    reviewed = {r.content: r for r in rows}
    latest = set()
    by_question = {}
    for row in reversed(rows):
        identities = row.group[2]
        if row.group in latest:
            continue
        latest.add(row.group)
        if row.question not in by_question:
            by_question[row.question] = evidence_for(row.question)
        evidence = by_question[row.question]
        if not all(key in evidence for key in identities):
            yield row, evidence, None
            continue
        current = tuple(replace(link, evidence_sha256=evidence[link.identity]) for link in row.links)
        yield row, evidence, reviewed.get((row.question, row.event, current))


def changed_hypotheses(root, profile, evidence_for, summaries, now):
    if not profile or not profile.confirmed or profile.unmatched:
        return ()
    try:
        rows, revision = load_hypotheses(root)
    except (OSError, ValueError, RecursionError):
        return None
    targets = []
    reviews = None
    held = {position.identity for position in profile.positions}
    for row, evidence, compatible in _current_groups(rows, evidence_for):
        if not all(link.identity in held for link in row.links):
            continue
        missing = tuple(link.identity for link in row.links if link.identity not in evidence)
        changed = () if compatible else tuple(link.identity for link in row.links
                                               if link.identity in evidence and link.evidence_sha256 != evidence[link.identity])
        wording = {} if missing else later_test_matches(row, summaries, now.date())
        if wording and reviews is None:
            try:
                reviews, _ = load_test_reviews(root)
            except (OSError, ValueError, RecursionError):
                # Unreadable interpretations must never hide a lead or a changed disclosure.
                reviews = ()
        if reviews and wording:
            for identity in tuple(wording):
                previous = latest_test_review(reviews, row, identity)
                if previous and previous.evidence_sha256 == review_digest(row, identity, summaries, now.date()):
                    del wording[identity]
        if not (missing or changed or wording):
            continue
        scope = profile.revision, revision, row.saved_at, tuple(evidence.items()), wording
        receipt = sha256(repr(scope).encode()).hexdigest()
        targets.append(HypothesisTarget(row.question, row.saved_at, tuple(link.ticker for link in row.links),
                                        changed, missing, tuple(wording), receipt, revision))
    return tuple(targets)


def render_overlap(st, root, profile, checks, now, evidence_for, *, watchlist=()):
    """Compare membership across owner-selected questions, counting each stock once per row."""
    from src import holdings_review as view
    from src.holdings_analytics import analyze_holdings
    from src.holdings_concentration import stock_exposure, stock_values
    from src.holdings_scenarios import _hold, _scenario_key, scenario_dollars, scenario_weight

    try:
        rows, revision = load_hypotheses(root)
    except (OSError, ValueError, RecursionError):
        st.caption("Saved hypotheses unavailable. Check the private history before comparing assumptions.")
        rows, revision = (), None
    choices = [match for _, _, match in _current_groups(rows, evidence_for) if match]
    if watchlist:
        from src.holdings_watchlist_fit import render_candidate
        render_candidate(st, watchlist, profile, choices, revision, checks, now)
    if len(choices) < 2 or not st.checkbox("Compare overlap across saved assumptions", key="hp-business-overlap"):
        return
    st.caption("Only assumptions that still match all linked issuers and displayed disclosures appear here. "
               "Each event and group uses its latest reasoning.")
    options = tuple(r.saved_at for r in choices)
    scope = sha256(repr((revision, profile.revision, options)).encode()).hexdigest()[:24]
    indexes = st.multiselect("Assumptions to compare", range(len(choices)), key="hp-compare-" + scope,
                             format_func=lambda i: f"#{i + 1} · {choices[i].event} · {_description(choices[i])}")
    if len(indexes) < 2:
        return
    selected = [choices[i] for i in indexes]
    counts = {}
    for row in selected:
        st.text(f"{row.question} · {row.event}", width="stretch")
        for link in row.links:
            st.text(f"{link.ticker} · {link.role} · What would disprove it · {link.test}", width="stretch")
            counts[link.identity] = counts.get(link.identity, 0) + 1
    result = analyze_holdings(profile.positions, checks, today=now.date(), positions_as_of=profile.as_of)
    if reason := _hold(result):
        st.caption(reason)
        return
    consent = _scenario_key(result, True, (scope, indexes))
    if not st.checkbox("I reviewed the selected links and current disclosures", key="hp-overlap-ok-" + consent):
        return
    values = stock_values(result["positions"])
    groups = []
    for label, minimum in (("In any selection", 1), ("In two or more", 2)):
        names = [p.ticker for p in profile.positions if counts.get(p.identity, 0) >= minimum]
        value, weight = stock_exposure(values, names)
        groups.append((label, ", ".join(names) or "None", scenario_dollars(value), scenario_weight(weight)))
    fields = ("Selected assumptions", "Holdings", "Stock value", "Portfolio weight")
    st.html(view._wrap(view._table("Overlap across assumptions", fields, groups)))
    st.caption(f"At {result['as_of']} closes, each row counts a holding once. The second row is part of the first. "
               "These weights measure shared holdings. The direction and size of any business effect remain unknown.")


def _start(state, prefix, row, evidence):
    # Pending edits can arrive in the same rerun as the click.
    if state.get(prefix + "-event") or any(state.get(prefix + field + cik)
                                          for _, cik in evidence for field in ("-", "-role-", "-test-")):
        return False
    fields = {prefix + "-event": row.event}
    fields["hp-business-generation"] = state.get("hp-business-generation", 0) + 1
    for link in row.links:
        fields[prefix + "-" + link.sec_cik] = True
        fields[prefix + "-role-" + link.sec_cik] = link.role
        fields[prefix + "-test-" + link.sec_cik] = link.test
    state.update(fields)
    return True


def _description(row):
    names = ", ".join(link.ticker for link in row.links)
    return f"{_utc_timestamp(row.saved_at):%Y-%m-%d %H:%M:%S UTC} · {names}"


def _show_links(st, row):
    st.text(row.event, width="stretch")
    for link in row.links:
        st.text(f"{link.ticker} · {link.role}\nWhat would disprove it · {link.test}", width="stretch")


def show_missing_tests(st, root, focus, summaries):
    """Keep the original test visible even when there is no longer a comparable excerpt."""
    try:
        rows, revision = load_hypotheses(root)
    except (OSError, ValueError, RecursionError):
        rows, revision = (), None
    row = next((item for item in rows if item.saved_at == focus.saved_at), None)
    if not row or revision != focus.history_revision:
        st.warning("Shared assumptions changed. Reopen Daily research.")
        return
    st.text(f"Saved question · {row.question} · {_description(row)}", width="stretch")
    _show_links(st, row)
    for key in focus.missing:
        issue = "No matching topic in the current notes" if summaries.get(key) else "No local disclosure available"
        st.caption(f"{key[0]} · {issue}.")
    if focus.changed:
        st.caption("Other changed disclosures · " + ", ".join(k[0] for k in focus.changed))
    st.caption("The missing comparison leaves the question open. Recheck the original sources before reusing "
               "these links. Exposure and scenario controls for this hypothesis are withheld.")


def _test_reviews(st, root, profile, row, displayed, summaries, now, history_revision, current):
    try:
        reviews, revision = load_test_reviews(root)
    except (ValueError, OSError, RecursionError):
        st.warning("Cannot verify previous interpretations. The wording prompts remain open.")
        return
    for link in row.links:
        identity = link.identity
        prior = latest_test_review(reviews, row, identity)
        digest = review_digest(row, identity, summaries, now.date()) if identity in displayed else None
        if prior:
            title = "Reviewed" if prior.evidence_sha256 == digest else "Previous interpretation"
            st.text(f"{link.ticker} · {title} · {prior.saved_at}\n{prior.interpretation}", width="stretch")
            if prior.evidence_sha256 == digest:
                continue
        if not current or not digest:
            continue
        scope = profile.revision, history_revision, digest, now.date()
        prefix = "hp-test-review-" + sha256(repr(scope).encode()).hexdigest()[:24]
        count = len(displayed[identity])
        source_check = (f"the {link.ticker} passage against its source" if count == 1 else
                        f"all {count} {link.ticker} passages against their sources")
        slot = st.empty()
        with slot.container():
            note = st.text_input(f"My interpretation of the {link.ticker} passages", max_chars=240, key=prefix,
                                 help="What changed your view, and what is still uncertain?").strip()
            # Keep a sibling issuer's draft, but renew confirmation after any concurrent review.
            receipt = prefix + sha256(repr((revision, note)).encode()).hexdigest()[:24]
            checked = st.checkbox(f"I checked {source_check}", key=receipt + "-confirm", disabled=not note)
            st.caption("Recording clears only this wording prompt until the passages or release change. "
                       "Your saved assumption and disclosure checks stay separate.")
            save = st.button(f"Record {link.ticker} review", key=receipt + "-save", disabled=not (note and checked))
        if save and note and checked:
            try:
                save_test_review(root, row, identity, note, summaries=summaries, today=now.date(),
                                 evidence_sha256=digest, profile_revision=profile.revision,
                                 history_revision=history_revision, revision=revision)
            except (ValueError, OSError, RecursionError):
                st.warning("Could not verify this review. Reopen the latest passages before trying again.")
                return
            slot.success(f"Recorded your {link.ticker} interpretation. The original assumption is unchanged.")


def hypothesis_history(st, root, question, evidence, prefix, summaries, now, *, profile, focus=None, read_only=False):
    try:
        rows, revision = load_hypotheses(root)
    except (OSError, ValueError, RecursionError):
        st.warning("Could not verify saved hypotheses. You can still test a new one in this session.")
        return None
    if focus is not None and revision != focus.history_revision:
        st.warning("Shared assumptions changed. Reopen Daily research.")
        return None
    eligible = [r for r in reversed(rows) if r.question == question
                and all(link.identity in evidence for link in r.links)]
    if eligible:
        with st.expander(f"Saved hypotheses for this question · {len(eligible)}", expanded=focus is not None):
            key = prefix + "-history-" + sha256(repr(revision).encode()).hexdigest()[:24]
            if focus is not None:
                selected = next((i for i, item in enumerate(eligible) if item.saved_at == focus.saved_at), None)
                if selected is None:
                    st.warning("Shared assumptions changed. Reopen Daily research.")
                    return None
                st.session_state[key] = selected
            index = st.selectbox("Saved version", range(len(eligible)), key=key,
                                 format_func=lambda n: f"#{len(eligible) - n} · {_description(eligible[n])}")
            row = eligible[index]
            _show_links(st, row)
            changed = [link.ticker for link in row.links if link.evidence_sha256 != evidence[link.identity]]
            if changed:
                st.warning("Changed disclosures · " + ", ".join(changed) +
                           ". Check the current excerpts and filing status before reusing these assumptions.")
            if focus and focus.wording and row.saved_at == focus.saved_at:
                names = ", ".join(k[0] for k in focus.wording)
                st.caption(f"{names} · Later wording matches your test. Check the original text for context "
                           "and direction before drawing a conclusion.")
            displayed = render_hypothesis_search(st, row, summaries, now)
            if displayed is not None:
                current = not any(r.group == row.group for r in eligible[:index])
                _test_reviews(st, root, profile, row, displayed, summaries, now, revision, current)
            if not read_only and st.button("Start from saved hypothesis", key=key + "-start-" + row.saved_at):
                if not _start(st.session_state, prefix, row, evidence):
                    st.info("Clear the current description and uncheck every holding before starting a new draft.")
    return eligible, revision


def offer_save(st, root, profile, storage, question, event, links, evidence, version):
    if storage is None:
        return
    choices, revision = storage
    try:
        items = tuple(HypothesisLink(*k, *links[k], evidence[k]) for k in sorted(links))
        group = question, event, tuple(link.identity for link in items)
        if next((r.links for r in choices if r.group == group), None) == items:
            st.caption("These links and their disclosure references are already saved.")
            return
        key = version + "-save-" + sha256(repr(revision).encode()).hexdigest()[:24]
        if st.button("Save reviewed hypothesis", key=key,
                     help="Save the question, your reasoning, issuer identities and disclosure fingerprints "
                          "privately on this Mac. Shares, closes and price moves stay out of this history."):
            save_hypothesis(root, question, event, items, profile_revision=profile.revision, revision=revision)
            st.success("Hypothesis saved privately. Your price moves remain in this session.")
    except (OSError, ValueError, RecursionError):
        st.warning("Could not verify this save. Check the current holdings, text and saved hypotheses.")
