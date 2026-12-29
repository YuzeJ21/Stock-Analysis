"""Reopen private business reasoning separately from the price scenario."""
from dataclasses import dataclass, replace
from hashlib import sha256

from src.company_sec_online_preview import _utc_timestamp
from src.holdings_explanation_search import later_test_matches, render_hypothesis_search
from src.holdings_hypothesis_store import HypothesisLink, load_hypotheses, save_hypothesis
from src.holdings_kpi_review import CheckedThreshold
from src.holdings_test_review_store import (
    filing_digest, kpi_digest, latest_test_review, load_filing_reviews, load_test_reviews, review_digest,
    save_filing_review, save_kpi_review, save_test_review,
)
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
    thresholds: tuple[CheckedThreshold, ...] = ()
    filings: tuple[tuple[str, str], ...] = ()
    reading_version: str = ""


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


def _later_hits(row, thresholds, now):
    saved_at = _utc_timestamp(row.saved_at)
    return tuple(hit for link in row.links if (hit := thresholds.get(link.identity))
                 and hit.identity == link.identity and saved_at < hit.accepted <= now)


def _filed_records(row, watchlist):
    from src.holdings_thesis_filings import filing_prediction

    comparisons = {}
    for link in row.links:
        if link.identity not in watchlist or not filing_prediction(link.test):
            continue
        record = watchlist[link.identity][2](hypothesis=row)
        if record.link_test:
            comparisons[link.identity] = record
    return comparisons


def changed_hypotheses(root, profile, evidence_for, summaries, now, *, thresholds=None, watchlist=()):
    if not profile or not profile.confirmed or profile.unmatched:
        return ()
    try:
        rows, revision = load_hypotheses(root)
    except (OSError, ValueError, RecursionError):
        return None
    targets = []
    reviews = None
    kpi_reviews = None
    filing_reviews = None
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
        triggers = _later_hits(row, thresholds, now) if compatible == row and thresholds else ()
        if triggers and kpi_reviews is None:
            try:
                kpi_reviews, _ = load_test_reviews(root, kpi=True)
            except (OSError, ValueError, RecursionError):
                kpi_reviews = ()
        if triggers and kpi_reviews:
            triggers = tuple(hit for hit in triggers
                             if not (previous := latest_test_review(kpi_reviews, row, hit.identity))
                             or previous.evidence_sha256 != kpi_digest(row, hit))
        records = (_filed_records(row, watchlist)
                   if watchlist and compatible == row and _utc_timestamp(row.saved_at) <= now else {})
        comparisons = {k: r.link_test for k, r in records.items()}
        filings = tuple(k for k, test in comparisons.items() if test.direction == "Same direction")
        if filings and filing_reviews is None:
            try:
                filing_reviews, _ = load_filing_reviews(root)
            except (OSError, ValueError, RecursionError):
                filing_reviews = ()
        if filings and filing_reviews:
            filings = tuple(k for k in filings if not (prior := latest_test_review(filing_reviews, row, k))
                            or prior.evidence_sha256 != filing_digest(row, k, records[k]))
        if not (missing or changed or wording or triggers or filings):
            continue
        scope = profile.revision, revision, row.saved_at, tuple(evidence.items()), wording, triggers, comparisons
        receipt = sha256(repr(scope).encode()).hexdigest()
        changes = (row, tuple((k, evidence.get(k)) for k in row.group[2]), wording,
                   tuple(kpi_digest(row, hit) for hit in triggers),
                   tuple(filing_digest(row, k, records[k]) for k in filings))
        targets.append(HypothesisTarget(row.question, row.saved_at, tuple(link.ticker for link in row.links),
                                        changed, missing, tuple(wording), receipt, revision, triggers, filings,
                                        sha256(repr(changes).encode()).hexdigest()))
    return tuple(targets)


def _show_thresholds(st, groups, *, label_events=False):
    st.markdown("**Later filings to compare with the saved tests**")
    seen = set()
    for row, hits in groups:
        if label_events:
            st.text(f"{row.event} · Threshold met by {', '.join(hit.identity[0] for hit in hits)}", width="stretch")
        for trigger in hits:
            if trigger.identity in seen:
                continue
            seen.add(trigger.identity)
            name, cik = trigger.identity
            st.text(f"{name} · {trigger.detail}", width="stretch")
            st.link_button(f"{name} · KPI source · SEC accepted {trigger.accepted:%Y-%m-%d %H:%M} UTC",
                           trigger.source, key="hp-hypothesis-kpi-" + cik)
            if trigger.prior and trigger.prior[1] != trigger.source:
                st.link_button(f"{name} · Prior KPI period · {trigger.prior[0]}", trigger.prior[1],
                               key="hp-hypothesis-prior-" + cik)
    st.caption("The filing came after you saved the assumption. The threshold is your current rule. "
               "Check whether this measure actually tests the link and what evidence you would "
               "need for the other holdings.")


def _threshold_weights(st, groups, result):
    from src import holdings_review as view
    from src.holdings_concentration import stock_exposure, stock_values
    from src.holdings_scenarios import scenario_dollars, scenario_weight

    triggered = {hit.identity for _, hits in groups for hit in hits}
    linked = {link.identity for row, _ in groups for link in row.links}
    positions = {(r["ticker"], r["sec_cik"]): r for r in result["positions"]}
    if not triggered or not triggered <= linked <= positions.keys():
        return
    values = stock_values(result["positions"])
    rows = []
    for label, members in (("Met current rule", triggered), ("Other linked holdings", linked - triggered)):
        names = [key[0] for key in positions if key in members]
        amount, weight = stock_exposure(values, names)
        rows.append((label, ", ".join(names) or "None", scenario_dollars(amount), scenario_weight(weight)))
    columns = ("Later filing", "Holdings", "Stock value", "Portfolio weight")
    st.html(view._wrap(view._table("Stock weights linked to KPI prompts", columns, rows)))
    st.caption(f"At {result['as_of']} closes, each stock counts once across the assumptions with a later KPI hit. "
               "Other linked holdings can include companies with missing evidence. These weights use all stocks "
               "as the denominator and cannot establish business impact.")


_TEST_COLUMNS = ("Matches disproof test", "Opposite direction", "No change", "No comparison")


def _test_coverage(links, tests, values=None):
    """Assign each link to a single column. A missing test is never counterevidence."""
    from src.holdings_concentration import stock_exposure
    from src.holdings_scenarios import scenario_weight

    groups = {"Same direction": [], "Opposite direction": [], "No change": [], None: []}
    for link in links:
        test = tests.get(link.identity)
        groups[test.direction if test else None].append(link.ticker)
    cells = []
    for names in groups.values():
        text = ", ".join(names) or "—"
        if names and values:
            text += " · " + scenario_weight(stock_exposure(values, names)[1])
        cells.append(text)
    return cells


def _show_coverage(st, groups, *, weighted):
    from src import holdings_review as view

    fields = ("Assumption", *_TEST_COLUMNS)
    st.html(view._wrap(view._table("Evidence by shared assumption", fields, groups)))
    st.caption("Direction is relative to each holding’s own test. Opposite results alone cannot confirm an "
               "assumption. A missing comparison leaves the question open.")
    if weighted:
        st.caption("Each holding counts once per assumption. Weights use all stocks. "
                   "The same holding can appear in several rows, so do not add rows together.")


def _overlap_tests(st, selected, watchlist, result, now, consent, held):
    """Each disproof test belongs to a link. Each holding contributes value once per group."""
    from src import holdings_review as view
    from src.company_sec_online_preview import _iso_date
    from src.holdings_concentration import stock_exposure, stock_values
    from src.holdings_scenarios import scenario_dollars, scenario_weight
    from src.holdings_sessions import close_time, trading_day

    day = _iso_date(result["as_of"]) if result else None
    if result and (not day or not trading_day(day) or close_time(day) > now):
        return
    label = "Check the selected tests against original 10-Qs" if day else "Compare the linked tests without prices"
    if not st.checkbox(label, key="hp-overlap-tests-" + consent):
        return
    values = stock_values(result["positions"]) if result else None
    rows, sources, hits, measures, groups = [], {}, {}, {}, []
    verified = 0
    for index, row in selected:
        tests = {}
        for link in row.links:
            key = link.identity
            record = watchlist[key][2](hypothesis=row) if key in watchlist and key in held else None
            test = record.link_test if record else None
            name = f"#{index + 1}", link.ticker
            if not test:
                rows.append((*name, "—", "—", "No comparable test"))
                continue
            if day and record.statement[1] >= close_time(day):
                rows.append((*name, "—", "—", "Accepted at or after close"))
                continue
            verified += 1
            tests[key] = test
            rows.append((*name, test.sources[0][0], test.sources[1][0], test.result))
            for end, url in test.sources:
                sources[link.ticker, end] = url
            if test.direction == "Same direction":
                hits.setdefault(key, set()).add(index)
            fact = key, test.subject, test.revenue_basis, test.window, test.starts, test.sources, test.before, test.after
            measures.setdefault(fact, set()).add(index)
        groups.append((f"#{index + 1}", *_test_coverage(row.links, tests, values)))
    _show_coverage(st, groups, weighted=bool(day))
    fields = ("Assumption", "Holding", "Baseline end", "Quarter end", "Filed change vs my test")
    st.html(view._wrap(view._table("Filed changes against the selected tests", fields, rows)))
    timing = f" accepted before close on {day}" if day else ""
    st.caption(f"{verified} of {len(rows)} linked tests have comparable filings{timing}. "
               "Each company uses its own fiscal dates.")
    if not verified:
        return
    with st.expander("Inspect the original 10-Qs behind these tests"):
        for (ticker, end), url in sources.items():
            st.link_button(f"{ticker} · 10-Q · {end}", url, key=f"hp-overlap-source-{ticker}-{end}")
    for (key, subject, *_), indexes in measures.items():
        if len(indexes) > 1:
            numbers = ", ".join(f"#{i + 1}" for i in sorted(indexes))
            st.caption(f"{key[0]} · {numbers} rely on the same {subject} change in the same two filings. "
                       "Count this as one observation when weighing the evidence.")
    if not values:
        return
    weights = []
    for minimum, label in ((1, "At least one assumption"), (2, "Two or more assumptions")):
        names = [key[0] for key in held if len(hits.get(key, ())) >= minimum]
        amount, weight = stock_exposure(values, names)
        weights.append((label, ", ".join(names) or "None", scenario_dollars(amount), scenario_weight(weight)))
    fields = ("Same direction as my disproof test", "Holdings", "Stock value", "Portfolio weight")
    st.html(view._wrap(view._table("Exposure to filed disproof directions", fields, weights)))
    st.caption("Each row counts a holding once against all stocks. The second row is part of the first. "
               "These weights cannot estimate a loss.")


def render_overlap(st, root, profile, checks, now, evidence_for, *, thresholds, watchlist=(), limits=None, summaries=None,
                   linked_forecasts=None):
    """Compare membership across owner-selected questions, counting each stock once per row."""
    from src import holdings_review as view
    from src.holdings_analytics import analyze_holdings
    from src.holdings_concentration import stock_exposure, stock_values
    from src.holdings_benchmarks import benchmark_review
    from src.holdings_risk import render_linked_weights, render_overlap_benchmarks, render_overlap_losses
    from src.holdings_scenarios import _hold, _scenario_key, render_linked_scenario, scenario_dollars, scenario_weight

    try:
        rows, revision = load_hypotheses(root)
    except (OSError, ValueError, RecursionError):
        st.caption("Saved hypotheses unavailable. Check the private history before comparing assumptions.")
        rows, revision = (), None
    current = list(_current_groups(rows, evidence_for))
    # A disclosure can return to earlier wording. Only the latest saved version can supply an active link.
    choices = [row for row, _, match in current if match == row and _utc_timestamp(row.saved_at) <= now]
    if choices and len(rows) > 1 and summaries and profile.confirmed and not profile.unmatched:
        from src.holdings_dependency_history import compare_membership
        compare_membership(st, profile, root, checks, now, summaries, choices, rows, revision)
    comparison = None
    if watchlist:
        from src.holdings_watchlist_fit import render_candidate
        comparison = render_candidate(st, watchlist, profile, choices, revision, checks, now, project_root=root,
                                      limits=limits, summaries=summaries, linked_forecasts=linked_forecasts)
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
    memberships = {}
    for index, row in zip(indexes, selected, strict=True):
        st.text(f"#{index + 1} · {row.question} · {row.event}", width="stretch")
        for link in row.links:
            st.text(f"{link.ticker} · {link.role} · What would disprove it · {link.test}", width="stretch")
            memberships.setdefault(link.identity, set()).add(index + 1)
    counts = {key: len(numbers) for key, numbers in memberships.items()}
    prompts = [(row, hits) for row in selected
               if (hits := _later_hits(row, thresholds(), now))]
    if prompts:
        _show_thresholds(st, prompts, label_events=True)
    overlap = any(count > 1 for count in counts.values())
    benchmarks, sources = {}, ()
    if overlap and st.session_state.get("hp-overlap-funds"):
        benchmarks, sources = benchmark_review(profile_key="local", project_root=root, today=now.date())
    result = analyze_holdings(profile.positions, checks, today=now.date(), positions_as_of=profile.as_of,
                              benchmarks=benchmarks)
    held = tuple(p.identity for p in profile.positions)
    reason = _hold(result)
    if reason:
        st.caption(reason)
    consent = None if reason else _scenario_key(result, True, (scope, indexes, prompts))
    if not consent or not st.checkbox("I reviewed the selected links and current disclosures",
                                      key="hp-overlap-ok-" + consent):
        if watchlist and profile.confirmed and not profile.unmatched:
            key = sha256(repr((scope, indexes, reason)).encode()).hexdigest()[:24]
            _overlap_tests(st, zip(indexes, selected, strict=True), watchlist, None, now, "notes-" + key, held)
        return
    values = stock_values(result["positions"])
    groups = [(label, [p.ticker for p in profile.positions if counts.get(p.identity, 0) >= minimum])
              for label, minimum in (("In any selection", 1), ("In two or more", 2))]
    weights = []
    for label, names in groups:
        value, weight = stock_exposure(values, names)
        weights.append((label, ", ".join(names) or "None", scenario_dollars(value), scenario_weight(weight)))
    fields = ("Selected assumptions", "Holdings", "Stock value", "Portfolio weight")
    st.html(view._wrap(view._table("Overlap across assumptions", fields, weights)))
    st.caption(f"At {result['as_of']} closes, each row counts a holding once. The second row is part of the first. "
               "These weights measure shared holdings. The direction and size of any business effect remain unknown.")
    if prompts:
        _threshold_weights(st, prompts, result)
    if watchlist:
        _overlap_tests(st, zip(indexes, selected, strict=True), watchlist, result, now, consent, held)
    baskets = render_linked_weights(st, profile.history, groups, checks, now, result, memberships=memberships,
                                    drawdown_limit=(limits or {}).get("drawdown"))
    render_overlap_losses(st, profile, memberships, checks, now, result["as_of"])
    if overlap and st.checkbox("Compare linked holdings when SPY or QQQ fell", key="hp-overlap-funds"):
        render_overlap_benchmarks(st, result["horizons"]["21"], memberships, sources)
    if comparison:
        from src.holdings_watchlist_fit import render_watchlist_overlap
        if comparison.mix and comparison.dates[-1] == result["as_of"]:
            from src.holdings_watchlist_scenario import render_candidate_links
            events = {i + 1: choices[i].event for i in indexes}
            render_candidate_links(st, comparison, memberships, events, consent)
        render_watchlist_overlap(st, comparison, memberships)
    if st.checkbox("Test these assumptions together", key="hp-overlap-test-" + consent):
        render_linked_scenario(st, result, counts, "hp-overlap-" + consent, limits, combined=True, baskets=baskets)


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


def _compare_reasoning(st, eligible, index, scope, current, evidence):
    """Look backwards within this event and exact issuer group, never through a later revision."""
    from src import holdings_review as view

    row = eligible[index]
    if not current:
        st.caption("Historical version · A newer version exists for this event and these companies.")
    older = [i for i in range(index + 1, len(eligible)) if eligible[i].group == row.group]
    if not older:
        return
    today = tuple(replace(link, evidence_sha256=evidence[link.identity]) for link in row.links)
    if current and today != row.links:
        match = next((i for i in older if eligible[i].links == today), None)
        if match is not None:
            st.caption(f"The current disclosures and reasoning match version #{len(eligible) - match}. "
                       "Daily research skips a duplicate disclosure alert. The latest version still "
                       "needs matching references for comparisons.")
    key = scope + f"-compare-{index}"
    if not st.checkbox("Compare saved reasoning", key=key):
        return
    earlier = older[0]
    if len(older) > 1 and st.radio("Compare with", ("Previous version", "Original version"),
                                  horizontal=True, key=key + "-base") == "Original version":
        earlier = older[-1]
    baseline = eligible[earlier]
    changes = []
    references_changed = False
    for before, after in zip(baseline.links, row.links, strict=True):
        if before.role != after.role:
            changes.append((after.ticker, "Expected effect", before.role, after.role))
        if before.test != after.test:
            changes.append((after.ticker, "Disproof test", before.test, after.test))
        if before.evidence_sha256 != after.evidence_sha256:
            references_changed = True
            changes.append((after.ticker, "Disclosure references", "Earlier reference", "Changed"))
    st.caption(f"Comparing #{len(eligible) - earlier} from {_utc_timestamp(baseline.saved_at):%Y-%m-%d %H:%M UTC} "
               f"with #{len(eligible) - index} for the same event and companies.")
    if not changes:
        st.caption("The expected effects, tests and disclosure references match that version.")
        return
    columns = ("Holding", "What changed", f"Earlier · #{len(eligible) - earlier}", f"Selected · #{len(eligible) - index}")
    st.html(view._wrap(view._table("Changes to saved reasoning", columns, changes)))
    if references_changed:
        st.caption("A changed reference can reflect different excerpts, sources or filing status. "
                   "The saved fingerprint cannot recover the earlier text.")
    elif current:
        return baseline


def _compare_filed_tests(st, baseline, row, records, watchlist):
    """Hold the evidence fixed while replaying each test with its own original save date."""
    from src import holdings_review as view

    rows = []
    for old, new in zip(baseline.links, row.links, strict=True):
        key = new.identity
        if old.test == new.test or key not in records:
            continue
        prior = watchlist[key][2](hypothesis=baseline)
        current = records[key].link_test
        earlier = prior.link_test
        # Each receipt includes the original hypothesis. Require every financial field to match.
        if (not earlier or prior.statement[1] != records[key].statement[1]
                or replace(earlier, expected_up=current.expected_up, receipt=current.receipt) != current):
            continue
        rows.append((new.ticker, current.sources[0][0], current.sources[1][0], earlier.direction, current.direction))
    if rows:
        columns = ("Holding", "Baseline end", "Quarter end", "Earlier test", "Selected test")
        st.html(view._wrap(view._table("Did changing my test change the result?", columns, rows)))
        st.caption("Both tests use the same two filings and amounts. Each was saved before the later quarter ended. "
                   "A different result here comes from the direction you tested. It does not establish the cause.")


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


def _test_reviews(st, root, profile, row, displayed, summaries, now, history_revision, current, filings):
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
            receipt = prefix + sha256(repr((revision, note, filings.get(identity))).encode()).hexdigest()[:24]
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


def _monitor_revision(st):
    stored = st.session_state.get("personal-sec-filings:local")
    return stored[2][1] if stored and len(stored) == 3 and stored[2] else None


def _filing_reviews(st, root, profile, row, records, watchlist, history_revision, now):
    from src.holdings_events import _market_day

    try:
        reviews, revision = load_filing_reviews(root)
    except (ValueError, OSError, RecursionError):
        st.warning("Cannot verify earlier filing reviews. The filing prompts remain open.")
        return
    cache = _monitor_revision(st)
    for key, record in records.items():
        test = record.link_test
        digest = filing_digest(row, key, record) if test.direction == "Same direction" else None
        previous = latest_test_review(reviews, row, key)
        ticker = key[0]
        if previous:
            same = previous.evidence_sha256 == digest
            title = "Filing reviewed" if same else "Previous filing review"
            st.text(f"{ticker} · {title} · {previous.saved_at}\n{previous.reading}\n"
                    f"{previous.interpretation}{previous.follow_up}",
                    width="stretch")
            if same:
                continue
        if not digest:
            continue
        scope = profile.revision, history_revision, digest
        prefix = "hp-link-filing-" + sha256(repr(scope).encode()).hexdigest()[:24]
        slot = st.empty()
        with slot.container():
            note = st.text_input(f"What does the {ticker} filing change?", max_chars=240, key=prefix).strip()
            follow = st.text_input(f"Next {ticker} test (optional)", max_chars=240, key=prefix + "-next",
                                   help="Record what you want to check next. This does not change the active test.").strip()
            due = None
            if follow:
                due = st.date_input(f"Revisit {ticker} test on (ET)", value=None, min_value=_market_day(now),
                                    key=prefix + "-due", help="Optional. Show this question in Daily research "
                                    "from that date. No external reminders are sent.")
            generation = st.session_state.get("hp-filing-review-generation", 0)
            snapshots = tuple(s["snapshot_sha256"] for s in record.saves)
            approval = revision, test.receipt, snapshots, cache, note, follow, due, generation
            receipt = prefix + sha256(repr(approval).encode()).hexdigest()[:24]
            checked = st.checkbox(f"I checked both {ticker} filings against my test", key=receipt + "-confirm",
                                  disabled=not note)
            st.caption("This clears only this filing prompt. A correction or a new comparison can reopen it.")
            save = st.button(f"Record {ticker} filing review", key=receipt + "-save", disabled=not (note and checked))
        if save and note and checked:
            try:
                save_filing_review(root, row, watchlist[key][0], record, note, follow, evidence_sha256=digest,
                                   profile_revision=profile.revision, history_revision=history_revision,
                                   revision=revision, monitor_revision=cache, review_by=due.isoformat() if due else None)
            except (ValueError, OSError, RecursionError):
                st.session_state["hp-filing-review-generation"] = generation + 1
                st.warning("Could not verify this review. Reopen the latest filing comparison.")
                return
            slot.success(f"Recorded your {ticker} filing review. The original test is unchanged.")


def _kpi_reviews(st, root, profile, row, hits, history_revision):
    cache = _monitor_revision(st)
    try:
        reviews, revision = load_test_reviews(root, kpi=True)
    except (ValueError, OSError, RecursionError):
        st.warning("Cannot verify earlier KPI reviews. The shared KPI prompts remain open.")
        return
    current = {hit.identity: hit for hit in hits}
    for link in row.links:
        hit = current.get(link.identity)
        digest = kpi_digest(row, hit) if hit else None
        previous = latest_test_review(reviews, row, link.identity)
        if previous:
            same = previous.evidence_sha256 == digest
            title = "KPI reviewed" if same else "Previous KPI review"
            reading = "" if same else previous.reading + "\n"
            st.text(f"{link.ticker} · {title} · {previous.saved_at}\n{reading}{previous.interpretation}", width="stretch")
            if same:
                continue
        if not hit:
            continue
        scope = profile.revision, history_revision, digest
        prefix = "hp-link-kpi-" + sha256(repr(scope).encode()).hexdigest()[:24]
        slot = st.empty()
        with slot.container():
            note = st.text_input(f"What does the {link.ticker} KPI mean for this assumption?",
                                 max_chars=240, key=prefix,
                                 help="Which part of your test does it address? What remains uncertain?").strip()
            # A refresh may preserve the interpretation, but never an unsubmitted confirmation.
            receipt = prefix + sha256(repr((revision, hit, cache, note)).encode()).hexdigest()[:24]
            checked = st.checkbox(f"I checked the {link.ticker} KPI against the filing and my test",
                                  key=receipt + "-confirm", disabled=not note)
            st.caption("Recording clears only this link's KPI prompt. The company threshold stays active.")
            save = st.button(f"Record {link.ticker} KPI review", key=receipt + "-save", disabled=not (note and checked))
        if save and note and checked:
            try:
                save_kpi_review(root, row, hit, note, evidence_sha256=digest, profile_revision=profile.revision,
                                history_revision=history_revision, revision=revision, monitor_revision=cache)
            except (ValueError, OSError, RecursionError):
                st.warning("Could not verify the review. Reopen the filing and check the current rule.")
                return
            slot.success(f"Recorded your {link.ticker} KPI interpretation. The saved assumption is unchanged.")


def render_filing_lesson(st, root, profile, key, summaries, watchlist, cutoff, start, end, figure):
    """Only recall a current reviewed test for an earlier quarter of this issuer."""
    from src.holdings_drivers import _displayed_evidence
    from src.holdings_test_review_store import DraftFilingReview

    if key not in watchlist or key not in summaries or not profile.confirmed or profile.unmatched:
        return
    try:
        reviews, _ = load_filing_reviews(root)
        if not any(r.identity == key for r in reviews):
            return
        rows, _ = load_hypotheses(root)
    except (ValueError, OSError, RecursionError):
        st.caption("Prior filing reviews could not be verified. You can still draft an independent estimate.")
        return
    held = tuple(p.identity for p in profile.positions)
    candidates = [r for r in rows if key in r.group[2] and set(r.group[2]).issubset(held)]
    current = _current_groups(candidates, lambda q: _displayed_evidence(q, held, summaries))
    matches = []
    for row, _, compatible in current:
        previous = latest_test_review(reviews, row, key)
        if not previous or compatible != row or _utc_timestamp(previous.saved_at) > cutoff:
            continue
        record = watchlist[key][2](hypothesis=row)
        if (record.link_test and record.link_test.direction == "Same direction"
                and record.statement[0].end < start.isoformat()
                and previous.evidence_sha256 == filing_digest(row, key, record)):
            matches.append((previous, row, record))
    if not matches:
        return
    previous, row, record = max(matches, key=lambda match: _utc_timestamp(match[0].saved_at))
    cache = _monitor_revision(st)
    scope = (previous, start, end, figure, profile.revision, cache, record.link_test.receipt,
             tuple(s["snapshot_sha256"] for s in record.saves))
    receipt = sha256(repr(scope).encode()).hexdigest()
    if not st.checkbox(f"Revisit my {key[0]} filing review before forecasting", key="hp-draft-filing-" + receipt):
        return
    link = next(item for item in row.links if item.identity == key)
    st.text(f"{row.event}\n{key[0]} · {link.role}\nWhat would disprove it · {link.test}\n{previous.reading}\n"
            f"My interpretation · {previous.saved_at[:10]} UTC · {previous.interpretation}{previous.follow_up}",
            width="stretch")
    for day, url in record.link_test.sources:
        st.link_button(f"{key[0]} · Reviewed 10-Q · {day}", url, key=f"hp-draft-filing-{receipt}-{day}")
    st.caption(f"Latest matching review. Does this earlier test apply to {figure.lower()} for the new quarter? "
               "Nothing here changes your draft.")
    return receipt, DraftFilingReview(previous, row, record, profile.revision, cache)


def render_draft_review(st, root, profile, issuer, summaries, snapshots, inventories, checks, coverage,
                        cutoff, start, end, figure):
    """Optional context for an unsaved forecast. No amount or prior judgment populates the draft."""
    from src.holdings_drivers import _displayed_evidence
    from src.holdings_kpi_review import recheck_thresholds

    key = issuer.ticker, issuer.sec_cik
    if (not profile or not profile.confirmed or profile.unmatched or key not in summaries
            or coverage.get(key) != "Checked"):
        return
    try:
        reviews, _ = load_test_reviews(root, kpi=True)
        if not any(r.identity == key for r in reviews):
            return
        rows, _ = load_hypotheses(root)
    except (ValueError, OSError, RecursionError):
        st.caption("Prior KPI reviews could not be verified. You can still prepare an independent estimate.")
        return
    hit = recheck_thresholds(root, (issuer,), snapshots, inventories, checks, coverage, cutoff).get(key)
    if not hit or not any(anchor and anchor["source_url"] == hit.source and anchor["period_end"] < start.isoformat()
                          for anchor in inventories[key]["latest"].values()):
        return
    held = tuple(p.identity for p in profile.positions)
    candidates = [r for r in rows if key in r.group[2] and set(r.group[2]).issubset(held)]
    current = _current_groups(candidates, lambda q: _displayed_evidence(q, held, summaries))
    matches = []
    for row, _, compatible in current:
        previous = latest_test_review(reviews, row, key)
        if (previous and compatible == row and _utc_timestamp(previous.saved_at) <= cutoff
                and previous.evidence_sha256 == kpi_digest(row, hit)):
            matches.append((previous, row))
    if not matches:
        return
    previous, row = max(matches, key=lambda pair: _utc_timestamp(pair[0].saved_at))
    link = next(item for item in row.links if item.identity == key)
    scope = (previous, start, end, figure, profile.revision)
    receipt = sha256(repr(scope).encode()).hexdigest()
    if not st.checkbox(f"Revisit my {issuer.ticker} KPI review before forecasting", key="hp-draft-kpi-" + receipt):
        return ()  # A shared review is available. Avoid offering the same KPI twice.
    st.caption("Latest matching review of a shared business assumption. The KPI can cover a different "
               "measure or reporting period from this estimate.")
    st.text(f"{row.event}\n{issuer.ticker} · {link.role}\nWhat would disprove it · {link.test}\n"
            f"{previous.reading}\nMy interpretation · {previous.saved_at[:10]} UTC · {previous.interpretation}",
            width="stretch")
    st.link_button(f"{issuer.ticker} · KPI review filing", hit.source, key="hp-draft-source-" + receipt)
    if hit.prior and hit.prior[1] != hit.source:
        st.link_button(f"Earlier KPI period · {hit.prior[0]}", hit.prior[1], key="hp-draft-prior-" + receipt)
    st.caption(f"Would the same assumption affect {figure.lower()} this quarter? "
               "What could offset it? Nothing here is copied to your estimate.")
    return receipt, hit


def _linked_statements(st, row, watchlist, scope, summaries):
    """Compare the latest verified filings independently of estimates, weights and price history."""
    from src import holdings_review as view
    from src.holdings_cash_quality import render_linked_cash
    from src.holdings_post_earnings import _operating_changes

    if not watchlist or not st.checkbox("Compare the latest filings for these links", key=scope):
        return {}, {}
    saved = _utc_timestamp(row.saved_at)
    rows, periods, sources, gaps, later = [], {}, [], [], []
    comparisons, aligned, records = {}, {}, {}
    for link in row.links:
        record = watchlist[link.identity][2](hypothesis=row) if link.identity in watchlist else None
        if not record or not record.statement:
            rows.append((link.ticker, "Check needed", *("—",) * 6))
            if record:
                gaps.append(f"{link.ticker} · {record.issue}")
            continue
        period, accepted = record.statement
        revenue, margin = _operating_changes(period)
        timing = "After link" if accepted > saved else "At or before link"
        rows.append((link.ticker, period.form, period.start, period.end, accepted.strftime("%Y-%m-%d %H:%M"),
                     timing, view.pct(revenue), view.pct(margin, unit=" pp")))
        sources.append((link.ticker, period))
        if record.link_test:
            records[link.identity] = record
            comparisons[link.ticker] = link.test, record.link_test
            summary = summaries.get(link.identity)
            if (summary and not summary.get("eps_conflict") and summary["accession"] == period.accession
                    and saved.date() < summary["released"] <= _utc_timestamp(record.inventory["observed_at"]).date()
                    and record.link_test.aligned(summary)):
                aligned[link.identity] = record.link_test
        if period.prior_issue:
            gaps.append(f"{link.ticker} · {period.prior_issue}")
        if accepted > saved and period.comparison_window:
            later.append((link.ticker, period))
            periods.setdefault(period.comparison_window, []).append((link.ticker, revenue, margin))
    columns = ("Holding", "Form", "Start", "End", "SEC acceptance UTC", "Timing", "Revenue YoY", "Margin YoY")
    st.html(view._wrap(view._table("Results for the saved business links", columns, rows)))
    st.caption("Timing compares SEC acceptance with when you saved the link. A later filing can cover an earlier "
               "period. Each change uses the same company’s comparable year-ago figures.")
    if comparisons:
        cells = _test_coverage(row.links, {k: r.link_test for k, r in records.items()})
        st.caption("  |  ".join(f"{label} · {names}" for label, names in zip(_TEST_COLUMNS, cells, strict=True)
                               if names != "—"))
        st.caption(f"Checked {len(comparisons)} of {len(row.links)} company tests against original 10-Qs. "
                   "The earlier filing predates the link and the later quarter ended after it. "
                   "The direction alone cannot establish the cause or decide whether to keep the link.")
        for ticker, (test, comparison) in comparisons.items():
            st.text(f"{ticker} · Filed comparison · {comparison.sources[-1][0]}\n{test}\n"
                    f"{comparison.intervals} · {comparison.result}",
                    width="stretch")
    for (form, _, end, _, _), figures in periods.items():
        for index, metric in ((1, "Revenue"), (2, "Operating margin")):
            values = [(item[0], round(item[index], 2)) for item in figures if item[index] is not None]
            up = ", ".join(name for name, value in values if value > 0)
            down = ", ".join(name for name, value in values if value < 0)
            if up and down:
                st.caption(f"{metric} moved in opposite directions for the {form} period ending {end}. "
                           f"Up · {up}. Down · {down}. Did you expect different effects from the same event? "
                           "Check the original tests and other explanations.")
    render_linked_cash(st, later, scope)
    for text in gaps:
        st.caption(text)
    for ticker, period in sources:
        with st.container(horizontal=True):
            st.link_button(f"{ticker} · {period.form} · {period.end}", period.source_url,
                           key=scope + "-statement-" + ticker)
            if period.prior_source:
                st.link_button(f"{ticker} · Year ago · {period.prior_end}", period.prior_source,
                               key=scope + "-previous-" + ticker)
            if ticker in comparisons:
                end, url = comparisons[ticker][1].sources[0]
                if (end, url) != (period.prior_end, period.prior_source):
                    st.link_button(f"{ticker} · Test baseline · {end}", url, key=scope + "-baseline-" + ticker)
    return aligned, records


def hypothesis_history(st, root, question, evidence, prefix, summaries, now, *, profile, thresholds, result, focus=None,
                       watchlist=(), linked_valuations=None):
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
            # A price refresh changes the weight consent, never the version the owner is reading.
            scope = revision, profile.revision, question, tuple(evidence.items())
            key = "hp-business-history-" + sha256(repr(scope).encode()).hexdigest()[:24]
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
            from src.holdings_gap_memory import recall
            recall(st, root, row, key, watchlist, now)
            current = not any(r.group == row.group for r in eligible[:index])
            baseline = _compare_reasoning(st, eligible, index, key, current, evidence)
            changed = [link.ticker for link in row.links if link.evidence_sha256 != evidence[link.identity]]
            hits = _later_hits(row, thresholds(), now) if current and not changed else ()
            if changed:
                st.warning("Changed disclosures · " + ", ".join(changed) +
                           ". Check the current excerpts and filing status before reusing these assumptions.")
            elif hits:
                groups = [(row, hits)]
                _show_thresholds(st, groups)
                consent = sha256(repr((prefix, key, groups)).encode()).hexdigest()[:24]
                if result and st.checkbox("I reviewed the links and KPI evidence for these weights",
                                          key="hp-kpi-weights-" + consent):
                    _threshold_weights(st, groups, result)
            filings = {}
            if current and not changed and _utc_timestamp(row.saved_at) <= now:
                statement_key = key + f"-statements-{index}"
                if focus and focus.filings and row.saved_at == focus.saved_at:
                    st.session_state[statement_key] = True
                filings, records = _linked_statements(st, row, watchlist, statement_key, summaries)
                if baseline and records:
                    _compare_filed_tests(st, baseline, row, records, watchlist)
                if result and records and linked_valuations:
                    from src.holdings_growth_review import render_link_valuations
                    render_link_valuations(st, records, result, now, statement_key, linked_valuations)
                if records:
                    _filing_reviews(st, root, profile, row, records, watchlist, revision, now)
            _kpi_reviews(st, root, profile, row, hits, revision)
            if focus and focus.wording and row.saved_at == focus.saved_at:
                names = ", ".join(k[0] for k in focus.wording)
                st.caption(f"{names} · Later wording matches your test. Check the original text for context "
                           "and direction before drawing a conclusion.")
            displayed = render_hypothesis_search(st, row, summaries, now, filings=filings)
            if displayed is not None:
                _test_reviews(st, root, profile, row, displayed, summaries, now, revision, current, filings)
            if result and st.button("Start from saved hypothesis", key=prefix + key + "-start-" + row.saved_at):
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
            st.success("Hypothesis saved privately with your links, tests and disclosure references.")
    except (OSError, ValueError, RecursionError):
        st.warning("Could not verify this save. Check the current holdings, text and saved hypotheses.")
