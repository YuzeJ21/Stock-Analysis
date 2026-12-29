"""Check an owner's locked condition separately from management's latest range."""
from dataclasses import asdict, dataclass
from datetime import timedelta
from decimal import Decimal
from hashlib import sha256

from src import holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_business_store import BusinessReading, operating_evidence
from src.holdings_measure_guidance import (
    Comparison, ExecutionReview, _comparable_previous, _source, comparison_history, measure_amount, original_target,
    similar_quarter_length, test_wording,
)
from src.personal_research_list import _json


def _meets(target, rule, value):
    low, high = Decimal(target.low), Decimal(target.high)
    if rule == "floor":
        return value >= low
    if rule == "ceiling":
        return value <= high
    return low <= value <= high


@dataclass(frozen=True)
class BaselineRevision:
    before: BusinessReading
    current: BusinessReading | None
    issue: str


@dataclass(frozen=True)
class OperatingTest:
    rule: str
    comparison: Comparison
    baselines: tuple = ()
    superseded: tuple[BusinessReading, ...] = ()
    baseline_revisions: tuple[BaselineRevision, ...] = ()

    @property
    def target(self):
        return self.comparison.versions[0]

    @property
    def problem(self):
        return self.comparison.problem

    def baseline_update(self, baseline):
        return next((r for r in self.baseline_revisions if r.before == baseline), None)

    @property
    def met(self):
        if self.problem:
            return None
        return _meets(self.target, self.rule, Decimal(self.comparison.reading.amount))

    @property
    def status(self):
        state = self.problem or ("Condition met" if self.met else "Condition missed")
        if self.comparison.interrupted:
            return state + (" · Target later withdrawn" if self.comparison.versions[-1].withdrawn
                            else " · Withdrawn and reissued")
        return state + (" · Target later revised" if len(self.comparison.versions) > 1 else "")

    @property
    def summary(self):
        text = f"{self.target.metric} · {test_wording(self.target, self.rule)} · {self.status}"
        if not self.problem:
            text += " · My reading " + measure_amount(self.comparison.reading.amount, self.target.unit)
        return text

    @property
    def receipt(self):
        # Even a same-amount source correction changes the evidence the owner reviewed.
        # Historical context is separate from the original target and reading used to assess this test.
        evidence = {"rule": self.rule, "comparison": asdict(self.comparison)}
        return "" if self.problem else sha256(_json(evidence)).hexdigest()


def evaluate(entry, guidance, readings, *, now=None):
    """Use the original pre-lock test and the latest reading, including corrections."""
    target = original_target(entry, guidance)
    if not target:
        return None
    for review, earlier in comparison_history(guidance, readings, target.identity, now, period=entry):
        if target in review.versions:
            versions = review.versions[review.versions.index(target):]
            locked = _utc_timestamp(entry.saved_at)
            baselines = _baselines(target, readings, locked)
            revisions = _baseline_revisions(target, readings, baselines, locked, now)
            return OperatingTest(entry.measure_rule, Comparison(versions, review.reading), baselines, earlier, revisions)


def operating_tests(entries, root, *, now=None, directory=None):
    linked = [entry for entry in entries if entry.measure_ref]
    if not linked:
        return {}
    try:
        guides, readings = operating_evidence(root, directory=directory)
    except (OSError, ValueError, RecursionError):
        return {}
    return {entry: evaluate(entry, guides, readings, now=now) for entry in linked}


def range_question(entry, reported, met):
    """Only the owner's explicit financial interval defines a hit or miss."""
    if not entry.low_usd or met is None:
        return ""
    distance = entry.range_distance(reported)
    if met and distance:
        side = "below" if distance < 0 else "above"
        return (f"The operating condition held, but the financial result was {side} your range. "
                "Which other assumption could explain the gap?")
    if not met and not distance:
        return ("The financial result was inside your range even though the operating condition failed. "
                "What could have offset the miss?")
    return ""


def _baselines(target, readings, locked):
    return _preview_baselines(target, readings, locked, include_changes=False)[0]


def _preview_baselines(target, readings, locked, *, include_changes=True):
    """Use the latest correction strictly before lock, even when it makes a comparison unavailable."""
    from src.holdings_business_history import _as_of, _baseline

    series = _as_of(readings, target.identity, target.start, locked, strict=True).get(target.metric, {})
    rows, changes = [], []
    for label, annual in (("Prior quarter", False), ("Year ago", True)):
        base, issue = _baseline(target, series.values(), annual)
        rows.append((label, base, issue))
        if issue or not include_changes:
            continue
        later = base
        for _ in range(4):
            earlier, issue = _baseline(later, series.values(), annual)
            if issue:
                break
            changes.append((label, base, earlier, later))
            later = earlier
    baselines = tuple(rows) if any(issue != "Missing baseline" for _, _, issue in rows) else ()
    return baselines, tuple(changes)


def _baseline_revisions(target, readings, baselines, locked, now):
    """Keep the original evidence in place. A later version can only explain the change in context."""
    from src.holdings_business_history import _baseline

    if not baselines:
        return ()
    latest, tied = {}, set()
    for row in readings:
        if row.identity != target.identity or row.metric != target.metric or row.end >= target.start:
            continue
        saved = _utc_timestamp(row.saved_at)
        if now is not None and saved > now:
            continue
        latest[row.end] = row
        if saved == locked:
            tied.add(row.end)
    revisions = []
    for interval, before, issue in baselines:
        if issue:
            continue
        after, problem = _baseline(target, latest.values(), interval == "Year ago")
        if before == after:
            continue
        if before.end in tied:
            problem = "Lock timing unclear"
        elif after and ((before.start, before.end) != (after.start, after.end)
                        or _utc_timestamp(after.saved_at) <= locked):
            problem = "Dates differ"
        revisions.append(BaselineRevision(before, after, problem))
    return tuple(revisions)


def _signed_change(delta, unit):
    amount = measure_amount(delta, unit)
    if unit == "Percent":
        amount = amount.removesuffix("%") + " pp"
    return ("+" if delta > 0 else "") + amount


def _threshold_change(target, rule, reading):
    base = Decimal(reading.amount)
    low, high = Decimal(target.low) - base, Decimal(target.high) - base

    def show(delta):
        return _signed_change(delta, target.unit)

    if rule == "floor":
        change = show(low)
    elif rule == "ceiling":
        change = show(high)
    else:
        change = show(low) if low == high else f"{show(low)} to {show(high)}"
    direction = "Unchanged would pass"
    if rule != "ceiling" and low > 0:
        direction = "Must rise"
    elif rule != "floor" and high < 0:
        direction = "Must fall"
    return change, direction


def _change_rows(target, rule, changes):
    """Apply each historical difference once, starting from the same current baseline."""
    rows = []
    for label, base, earlier, later in changes:
        delta = Decimal(later.amount) - Decimal(earlier.amount)
        value = Decimal(base.amount) + delta
        if target.unit == "Count" and value < 0:
            amount, state = "Below zero", "—"
        else:
            amount = measure_amount(value, target.unit)
            state = "Met" if _meets(target, rule, value) else "Missed"
        rows.append([label, earlier.end, later.end, _signed_change(delta, target.unit),
                     measure_amount(base.amount, target.unit), amount, state])
    return rows


def _render_baselines(st, target, rule, baselines, changes):
    if not baselines:
        st.caption("No prior-quarter or year-ago reading on file for this measure.")
        return
    rows, sources = [], {}
    for label, row, issue in baselines:
        if issue:
            rows.append((label, row.end if row else "—", "—", "—", issue))
            continue
        rows.append((label, row.end, measure_amount(row.amount, row.unit), *_threshold_change(target, rule, row)))
        sources[row] = label
    heading = {"floor": "Change to minimum", "ceiling": "Change to maximum", "range": "Allowed change"}[rule]
    st.markdown("**What would have to change to pass my operating test?**")
    columns = ("Baseline", "Quarter end", "My reading", heading, "Test at the prior level")
    st.html(view._wrap(view._table("Operating change implied by my test", columns, rows)))
    if sources:
        st.caption("Changes are measured from each private reading to your selected bounds. "
                   "Percentage measures use percentage points. The test leaves your dollar estimate unchanged.")
        if changes:
            with st.expander("Would a past change be enough to pass my draft test?"):
                fields = ("Baseline", "From", "To", "Past change", "Starting level", "If repeated", "Draft test")
                rows = _change_rows(target, rule, changes)
                st.html(view._wrap(view._table("Past operating changes against my draft", fields, rows)))
                st.caption("Each scenario adds one past change to the starting level above. Prior quarter uses "
                           "consecutive quarters. Year ago compares the same quarter across consecutive years. "
                           "Each series stops at a gap or a change of basis, up to four changes. "
                           "These scenarios leave the draft unchanged.")
            for label, _, earlier, _ in changes:
                sources.setdefault(earlier, label + " history")
        with st.expander("Check the readings behind the operating test"):
            for index, (row, label) in enumerate(sources.items()):
                _source(st, row, label, f"hp-test-baseline-{index}")


def _test_history(root, draft, history, *, directory=None):
    # History is already limited to four checked 10-Qs with matching fiscal dates,
    # accounting definition and before/during-quarter timing.
    candidates = [(e, r) for e, r in history if e.measure_ref and e.measure_rule == draft.measure_rule]
    guides, readings = operating_evidence(root, directory=directory)
    target = original_target(draft, guides)
    if not target:
        raise ValueError("The selected target changed.")
    locked = _utc_timestamp(draft.saved_at)
    baselines, changes = _preview_baselines(target, readings, locked)
    now = locked if directory is None else None
    matches, evidence = [], []
    for entry, report in candidates:
        result = evaluate(entry, guides, readings, now=now)
        if not result or result.problem or result.target.series != target.series:
            continue
        matches.append((entry, report, result))
        evidence.append((entry.identity_fields(), result.receipt, report.period.accession, report.period.source_url,
                         report.accepted_at.isoformat(), str(report.figures[entry.basis])))
    earlier = sha256(_json(evidence)).hexdigest() if matches else ""
    baseline = sha256(repr((baselines, changes)).encode()).hexdigest() if baselines else ""
    return target, baselines, changes, matches, (earlier, baseline)


def history_still_matches(directory, draft, history, receipts):
    try:
        return _test_history(None, draft, history, directory=directory)[-1] == receipts
    except (OSError, ValueError, RecursionError):
        return False


def render_test_history(st, root, draft, history):
    try:
        target, baselines, changes, matches, receipts = _test_history(root, draft, history)
    except (OSError, ValueError, RecursionError):
        st.caption("Operating history could not be verified. Check your records and preview again.")
        return "unverified", "unverified"
    _render_baselines(st, target, draft.measure_rule, baselines, changes)
    if not matches:
        return receipts
    rows, questions = [], []
    newly_missed = newly_met = 0
    for entry, report, result in matches:
        actual = report.figures[entry.basis]
        reading = result.comparison.reading
        replay = _meets(target, draft.measure_rule, Decimal(reading.amount))
        newly_missed += result.met and not replay
        newly_met += replay and not result.met
        rows.append((entry.end, test_wording(result.target, result.rule), measure_amount(reading.amount, reading.unit),
                     result.status, "Would meet" if replay else "Would miss",
                     view.exact_usd(Decimal(entry.usd)), view.exact_usd(actual),
                     entry.range_result(actual) or "No range saved"))
        if question := range_question(entry, actual, result.met):
            questions.append(f"{entry.end} · {question}")
    st.markdown("**Earlier operating tests for this assumption**")
    st.caption(f"Draft condition · {test_wording(target, draft.measure_rule)} · {target.metric}")
    columns = ("Quarter end", "Original condition", "My reading", "Original test", "If applied today",
               "Estimate", "Reported", "Financial range")
    st.html(view._wrap(view._table("Earlier operating tests for this assumption", columns, rows)))
    st.caption("From your last four comparable estimates with the same type of test. Each row applies the "
               "original and draft conditions to the same private reading. The draft is hypothetical. "
               "The original score and the financial result from the 10-Q stay unchanged.")
    if newly_missed or newly_met:
        st.caption(f"Met then, would miss now · {newly_missed}. Missed then, would meet now · {newly_met}. "
                   "What has changed in the business to justify the new condition?")
    for question in questions:
        st.caption(question)
    with st.expander("Check earlier assumptions and sources"):
        for entry, report, result in matches:
            key = "hp-similar-test-" + entry.measure_ref
            st.text(f"{entry.end} · {entry.reason}\n{result.summary}", width="stretch")
            st.link_button("Earlier target · " + result.target.published, result.target.source, key=key + "-target")
            reading = result.comparison.reading
            st.link_button("Operating result · " + reading.published, reading.source, key=key + "-reading")
            st.link_button("Original 10-Q · " + entry.end, report.period.source_url, key=key + "-filing")
    return receipts


def render_operating_replay(st, pairs):
    """Compare changes from the same historical reading for the original test and the later actual."""
    rows, sources, revised, holds = [], [], [], []
    for figure, result in pairs:
        if not result or result.problem:
            continue
        target, actual = result.target, result.comparison.reading
        for interval, baseline, issue in result.baselines:
            if issue:
                continue
            bound, _ = _threshold_change(target, result.rule, baseline)
            change = _signed_change(Decimal(actual.amount) - Decimal(baseline.amount), target.unit)
            rows.append((figure.label, target.metric, f"{interval} · {baseline.end}",
                         measure_amount(baseline.amount, baseline.unit), result.rule.capitalize(),
                         bound, change, "Met" if result.met else "Missed"))
            sources.append(baseline)
            update = result.baseline_update(baseline)
            if not update:
                continue
            if update.issue:
                holds.append(f"{figure.label} · {interval} · {update.issue}")
                continue
            current = update.current
            sources.append(current)
            needed, direction = _threshold_change(target, result.rule, current)
            revised.append((figure.label, target.metric, f"{interval} · {current.end}",
                            measure_amount(current.amount, current.unit), needed,
                            _signed_change(Decimal(actual.amount) - Decimal(current.amount), target.unit), direction))
    if not rows:
        return
    with st.expander("Did the business change enough to meet my test?"):
        columns = ("Forecast", "Measure", "Baseline", "Reading at lock", "Rule", "Change to target",
                   "Actual change", "My test")
        st.html(view._wrap(view._table("Operating change since forecast lock", columns, rows)))
        st.caption("Each row starts with the latest comparable reading saved strictly before that forecast. "
                   "The target uses your original condition. Actual change uses your latest private reading "
                   "for the forecast quarter. Later baseline corrections stay separate.")
        if revised:
            st.markdown("**Operating test after a baseline correction**")
            fields = ("Forecast", "Measure", "Period", "Corrected baseline", "Change to target", "Actual change",
                      "Test from revised level")
            st.html(view._wrap(view._table("Operating test after a baseline correction", fields, revised)))
            st.caption("Compare the revised starting point with the first table. "
                       "The locked target, latest result and test outcome stay fixed.")
        for hold in holds:
            st.caption(f"Cannot compare the corrected baseline · {hold}")
        for index, row in enumerate(dict.fromkeys(sources)):
            _source(st, row, "Baseline · " + measure_amount(row.amount, row.unit), f"hp-replay-source-{index}")


def _changed_operating_results(records, matched, tests):
    """Apply two original conditions to the later reading without re-scoring either forecast."""
    groups = {}
    for entry, (state, _) in records.items():
        test = tests.get(entry)
        if (state not in ("Open", "Confirmed") or entry not in matched or not entry.thesis_ref
                or not test or test.problem):
            continue
        before = _utc_timestamp(entry.saved_at).date() < _iso_date(entry.start)
        key = entry.ticker, entry.sec_cik, entry.thesis_ref, entry.basis, before, test.target.series, test.rule
        groups.setdefault(key, []).append(entry)
    for entries in groups.values():
        entries.sort(key=lambda e: e.end)
        for old, new in zip(entries, entries[1:]):
            start = _iso_date(new.start)
            if (start - _iso_date(old.end) != timedelta(days=1)
                    or not similar_quarter_length(old, start, _iso_date(new.end))
                    or _utc_timestamp(old.saved_at) >= _utc_timestamp(new.saved_at)):
                continue
            first, last = tests[old], tests[new]
            replay = _meets(first.target, first.rule, Decimal(last.comparison.reading.amount))
            if replay != last.met:
                yield old, new, first, last


def render_threshold_changes(st, records, matched, tests):
    pairs = sorted(_changed_operating_results(records, matched, tests), key=lambda p: p[1].end, reverse=True)
    if not pairs:
        return
    rows = []
    for old, new, first, last in pairs:
        unit = first.target.unit
        rows.append((new.ticker, matched[new][0].label, last.target.metric, old.end,
                     test_wording(first.target, first.rule), measure_amount(first.comparison.reading.amount, unit),
                     new.end, test_wording(last.target, last.rule), measure_amount(last.comparison.reading.amount, unit),
                     "Missed → Met" if last.met else "Met → Missed"))
    columns = ("Holding", "Forecast", "Measure", "Earlier end", "Earlier condition", "Earlier reading",
               "Later end", "Later condition", "Later reading", "Both tests on later reading")
    st.html(view._wrap(view._table("Operating thresholds on the same thesis", columns, rows)))
    st.caption("Only adjacent quarters where the earlier threshold and the later one disagree on the later reading. "
               "The arrow compares the hypothetical result with the actual test. Both forecasts used the same "
               "thesis version, measure definition, rule type and timing. Your assessments stay unchanged.")
    versions = {entry: (matched[entry], records[entry]) for pair in pairs for entry in pair[:2]}
    scope = sha256(repr((pairs, versions)).encode()).hexdigest()[:24]

    def label(i):
        old, new, _, last = pairs[i]
        return f"{new.ticker} · {matched[new][0].label} · {last.target.metric} · {old.end} → {new.end}"

    index = st.selectbox("Inspect a change in operating conditions", range(len(rows)), index=None,
                         key="hp-thesis-conditions-" + scope, format_func=label)
    if index is None:
        return
    old, new, first, last = pairs[index]
    earlier, later = first.comparison.reading, last.comparison.reading
    delta = _signed_change(Decimal(later.amount) - Decimal(earlier.amount), earlier.unit)
    timing = ("saved before the later lock" if _utc_timestamp(earlier.saved_at) < _utc_timestamp(new.saved_at)
              else "unavailable at the later lock")
    st.text(f"Change in {earlier.metric} · {delta}\nEarlier reading version · {timing}", width="stretch")
    for name, entry, test in (("Earlier", old, first), ("Later", new, last)):
        state, outcome = records[entry]
        judgment = outcome.outcome_state.replace("_", " ").capitalize() if outcome else state
        st.text(f"{name} assumption · {entry.reason}\n{test.status} · My assessment · {judgment}", width="stretch")
        key = f"hp-shift-{scope}-{index}-{name}"
        with st.expander(f"Check {entry.end} sources"):
            _source(st, test.target, "Locked target", key + "-target")
            _source(st, test.comparison.reading, "Current reading", key + "-reading")
            st.link_button(f"10-Q ended {entry.end}", matched[entry][1]["source_url"], key=key + "-filing")


def _corrections(result):
    if not result.superseded:
        return []
    rows = []
    for reading in (*result.superseded, result.comparison.reading):
        test = OperatingTest(result.rule, Comparison((result.target,), reading))
        outcome = test.problem or ("Met" if test.met else "Missed")
        state = "Latest" if reading is result.comparison.reading else "Superseded"
        rows.append((state, reading.saved_at, reading.published, measure_amount(reading.amount, reading.unit), outcome))
    return rows


def revised_test(entry, result):
    """Apply the same rule to a changed target known after lock and before the close."""
    comparison = result.comparison
    if result.problem or len(comparison.versions) < 2 or comparison.interrupted:
        return None, ""
    target, revised = result.target, comparison.versions[-1]
    if comparison.retrospective:
        return None, "The latest target was saved on or after quarter end. Only the original test is shown."
    if _iso_date(revised.published) <= _utc_timestamp(entry.saved_at).date():
        return None, ("The latest target was published on or before the lock date. Its timing cannot establish "
                      "a later change to your test.")
    if (revised.series != target.series
            or test_wording(target, result.rule) == test_wording(revised, result.rule)):
        return None, ""
    return OperatingTest(result.rule, Comparison((revised,), comparison.reading)), ""


def _revision_comparison(entry, result):
    """Vary the threshold and reading independently without rewriting the original comparison."""
    revised, note = revised_test(entry, result)
    if not revised:
        return [], note

    def row(label, reading):
        outcomes = (OperatingTest(result.rule, Comparison((version,), reading)).met
                    for version in (result.target, revised.target))
        return label, measure_amount(reading.amount, reading.unit), *("Met" if met else "Missed" for met in outcomes)

    latest = result.comparison.reading
    rows = [row("Latest", latest)]
    if result.superseded:
        prior = _comparable_previous(ExecutionReview(result.comparison.versions, latest, result.superseded[-1]))
        if prior and Decimal(prior.amount) != Decimal(latest.amount):
            rows.insert(0, row("Previous", prior))
    effect = "would leave the result unchanged"
    if result.met != revised.met:
        effect = "would turn a miss into a pass" if revised.met else "would turn a pass into a miss"
    return rows, (f"At the latest reading, changing only the target {effect}. "
                  "Your original test still determines the result.")


def _render_revision(st, entry, result):
    rows, note = _revision_comparison(entry, result)
    if not rows:
        if note:
            st.caption(note)
        return
    revised = result.comparison.versions[-1]
    st.markdown("**Would the revised target change my result?**")
    st.text(f"At lock · {result.target.published} · {test_wording(result.target, result.rule)}\n"
            f"Latest revision · {revised.published} · {test_wording(revised, result.rule)}", width="stretch")
    fields = ("Reading", "Amount", "Original test", "Revised test (hypothetical)")
    st.html(view._wrap(view._table("My operating rule at original and revised targets", fields, rows)))
    st.caption(note)


def render_operating_test(st, figure, result, *, prefix="hp-test-"):
    if not result:
        st.caption("Operating test unavailable. Check your confirmed holdings and the original target in Financials.")
        return
    st.text("My operating test · " + result.summary, width="stretch")
    corrections = _corrections(result)
    if corrections:
        before, current = corrections[-2:]
        note = f"Latest correction · {before[-1]} → {current[-1]}"
        previous, latest = result.superseded[-1], result.comparison.reading
        if (not result.problem and previous.series == latest.series and previous.start == latest.start
                and Decimal(previous.amount) == Decimal(latest.amount)):
            note += " · Same amount, updated evidence"
        st.caption(note + ". Check the operating evidence below.")
    if result.problem:
        st.caption("Check the quarter, units, timing and definition in Financials before assessing this forecast.")
    else:
        if question := range_question(figure.entry, figure.reported, result.met):
            st.caption(question)
        st.caption("This checks your original condition against your transcription. It cannot establish what "
                   "caused the financial result. Later guidance leaves the original test unchanged.")
    key = prefix + sha256(_json(figure.entry.identity_fields())).hexdigest()[:24]
    with st.expander(f"Check operating evidence for {figure.label.lower()}"):
        _render_revision(st, figure.entry, result)
        _source(st, result.target, "Target at lock · " + result.target.interval, key + "-original")
        for index, revision in enumerate(result.comparison.versions[1:]):
            _source(st, revision, "Recorded later · " + revision.interval, f"{key}-later-{index}")
        if corrections:
            columns = ("Reading", "Saved", "Published", "Amount", "Original test")
            st.html(view._wrap(view._table("Operating corrections against my original test", columns, corrections)))
            st.caption("Each transcription uses the condition you locked. Only the latest counts. "
                       "A change of dates or basis leaves the current test unresolved.")
            for index, reading in enumerate(result.superseded):
                _source(st, reading, "Superseded reading · " + measure_amount(reading.amount, reading.unit),
                        f"{key}-superseded-{index}")
        if result.comparison.reading:
            _source(st, result.comparison.reading, "Latest operating source", key + "-reading")
