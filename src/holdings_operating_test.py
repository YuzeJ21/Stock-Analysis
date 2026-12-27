"""Check an owner's locked condition separately from management's latest range."""
from dataclasses import asdict, dataclass
from decimal import Decimal
from hashlib import sha256

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_store import BusinessReading, operating_evidence
from src.holdings_measure_guidance import (
    Comparison, _source, comparison_history, measure_amount, original_target, test_wording,
)
from src.personal_research_list import _json


@dataclass(frozen=True)
class OperatingTest:
    rule: str
    comparison: Comparison
    baselines: tuple = ()
    superseded: tuple[BusinessReading, ...] = ()

    @property
    def target(self):
        return self.comparison.versions[0]

    @property
    def problem(self):
        return self.comparison.problem

    @property
    def met(self):
        if self.problem:
            return None
        value = Decimal(self.comparison.reading.amount)
        low, high = Decimal(self.target.low), Decimal(self.target.high)
        if self.rule == "floor":
            return value >= low
        if self.rule == "ceiling":
            return value <= high
        return low <= value <= high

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
            baselines = _baselines(target, readings, _utc_timestamp(entry.saved_at))
            return OperatingTest(entry.measure_rule, Comparison(versions, review.reading), baselines, earlier)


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
    """Use the latest correction strictly before lock, even when it makes a comparison unavailable."""
    from src.holdings_business_history import _as_of, _baseline

    series = _as_of(readings, target.identity, target.start, locked, strict=True).get(target.metric, {})
    rows = tuple((label, *_baseline(target, series.values(), annual))
                 for label, annual in (("Prior quarter", False), ("Year ago", True)))
    return rows if any(issue != "Missing baseline" for _, _, issue in rows) else ()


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


def _render_baselines(st, target, rule, baselines):
    if not baselines:
        st.caption("No prior-quarter or year-ago reading on file for this measure.")
        return
    rows, sources = [], []
    for label, row, issue in baselines:
        if issue:
            rows.append((label, row.end if row else "—", "—", "—", issue))
            continue
        rows.append((label, row.end, measure_amount(row.amount, row.unit), *_threshold_change(target, rule, row)))
        sources.append((label, row))
    heading = {"floor": "Change to minimum", "ceiling": "Change to maximum", "range": "Allowed change"}[rule]
    st.markdown("**What would have to change to pass my operating test?**")
    columns = ("Baseline", "Quarter end", "My reading", heading, "Test at the prior level")
    st.html(view._wrap(view._table("Operating change implied by my test", columns, rows)))
    if sources:
        st.caption("Changes are measured from each private reading to your selected bounds. "
                   "Percentage measures use percentage points. The test leaves your dollar estimate unchanged.")
        with st.expander("Check the readings behind the operating test"):
            for index, (label, row) in enumerate(sources):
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
    baselines = _baselines(target, readings, locked)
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
    baseline = sha256(repr(baselines).encode()).hexdigest() if baselines else ""
    return target, baselines, matches, (earlier, baseline)


def history_still_matches(directory, draft, history, receipts):
    try:
        return _test_history(None, draft, history, directory=directory)[-1] == receipts
    except (OSError, ValueError, RecursionError):
        return False


def render_test_history(st, root, draft, history):
    try:
        target, baselines, matches, receipts = _test_history(root, draft, history)
    except (OSError, ValueError, RecursionError):
        st.caption("Operating history could not be verified. Check your records and preview again.")
        return "unverified", "unverified"
    _render_baselines(st, target, draft.measure_rule, baselines)
    if not matches:
        return receipts
    rows, questions = [], []
    for entry, report, result in matches:
        actual = report.figures[entry.basis]
        reading = result.comparison.reading
        rows.append((entry.end, test_wording(result.target, result.rule), measure_amount(reading.amount, reading.unit),
                     result.status, view.exact_usd(Decimal(entry.usd)), view.exact_usd(actual),
                     entry.range_result(actual) or "No range saved"))
        if question := range_question(entry, actual, result.met):
            questions.append(f"{entry.end} · {question}")
    st.markdown("**Earlier operating tests for this assumption**")
    columns = ("Quarter end", "Original condition", "My reading", "Test", "Estimate", "Reported", "Financial range")
    st.html(view._wrap(view._table("Earlier operating tests for this assumption", columns, rows)))
    st.caption("From your last four comparable estimates with the same type of test. Each row uses the target "
               "you chose then. The reading is your transcription and the financial result comes from the 10-Q.")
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
    rows, sources = [], []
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
    if not rows:
        return
    with st.expander("Did the business change enough to meet my test?"):
        columns = ("Forecast", "Measure", "Baseline", "Reading at lock", "Rule", "Change to target",
                   "Actual change", "My test")
        st.html(view._wrap(view._table("Operating change since forecast lock", columns, rows)))
        st.caption("Each row starts with the latest comparable reading saved strictly before that forecast. "
                   "The target uses your original condition. Actual change uses your latest private reading "
                   "for the forecast quarter. Later baseline corrections stay separate.")
        for index, row in enumerate(dict.fromkeys(sources)):
            _source(st, row, "Baseline · " + measure_amount(row.amount, row.unit), f"hp-replay-source-{index}")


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


def render_operating_test(st, figure, result):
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
    key = "hp-test-" + sha256(_json(figure.entry.identity_fields())).hexdigest()[:24]
    with st.expander(f"Check operating evidence for {figure.label.lower()}"):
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
