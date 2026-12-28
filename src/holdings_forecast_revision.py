"""Test a draft against earlier estimates without assigning probabilities or inferring intent."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from hashlib import sha256

from src import holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_explanation_search import annual_predictions, dollar_direction, sequential_predictions
from src.holdings_review import exact_usd


def year_ago_reasoning(entry, prior, *, reported=None):
    return _direction_reasoning(entry, prior, reported, annual_predictions(entry), "YoY")


def sequential_reasoning(entry, prior, *, reported=None):
    return _direction_reasoning(entry, prior, reported, sequential_predictions(entry), "QoQ")


def _unflagged_alternative(entry, prior, reported, predictions):
    """Intersect a closed range and a silent review rule with an open directional prediction."""
    assumption, alternative = predictions
    if not (assumption and alternative and assumption != alternative and entry.low_usd and entry.review_when):
        return ""
    low, high, threshold = map(Decimal, (entry.low_usd, entry.high_usd, entry.review_usd))
    if entry.review_when == "Below":
        low = max(low, threshold)
    else:
        high = min(high, threshold)
    if (low > high or (alternative == "Up" and high <= prior) or (alternative == "Down" and low >= prior)):
        return ""
    if reported is not None and not (low <= reported <= high and dollar_direction(prior, reported) == alternative):
        return ""
    if low == high:
        interval = f"only {exact_usd(low)}"
    elif alternative == "Up" and low <= prior:
        interval = f"above {exact_usd(prior)} through {exact_usd(high)}"
    elif alternative == "Down" and high >= prior:
        interval = f"{exact_usd(low)} up to but excluding {exact_usd(prior)}"
    else:
        interval = f"{exact_usd(low)} through {exact_usd(high)}"
    outcome = ("Filed inside this interval." if reported is not None
               else "Would you want to revisit your assumption for a result inside this interval?")
    return f"Alternative without review trigger · Within your range, {interval} fits the other direction. {outcome}"


def _direction_reasoning(entry, prior, reported, predictions, window):
    """Test explicit predictions against signed dollars without judging the explanation itself."""
    assumption, alternative = predictions
    if not (assumption or alternative):
        return ""

    estimate = dollar_direction(prior, Decimal(entry.usd))
    actual = dollar_direction(prior, reported) if reported is not None else None
    checks = (("Assumption", assumption), ("Alternative", alternative), ("Estimate", estimate), ("Filed", actual))
    summary = " · ".join(f"{label} {value}" for label, value in checks if value)
    notes = [f"{window} from {exact_usd(prior)} · {summary}."]
    if assumption and assumption != estimate:
        notes.append("The assumption and dollar estimate disagree on direction.")
    if assumption == alternative:
        notes.append("Both explanations predict the same move. Direction alone cannot distinguish them.")
    if actual:
        if assumption and alternative and actual not in (assumption, alternative):
            notes.append("The filed change matches neither prediction.")
        elif assumption != alternative:
            label = "assumption" if actual == assumption else "alternative" if actual == alternative else None
            if label:
                qualifier = "only " if assumption and alternative else ""
                notes.append(f"The filed direction matches {qualifier}the {label}. The cause remains open.")
            else:
                notes.append("The filed direction differs from the stated prediction.")
    elif assumption:
        if entry.low_usd:
            if assumption == "Up" and Decimal(entry.high_usd) <= prior:
                notes.append("Your range excludes an increase.")
            if assumption == "Down" and Decimal(entry.low_usd) >= prior:
                notes.append("Your range excludes a decrease.")
        if entry.test_result(prior) is False:
            notes.append("An unchanged result would miss the prediction without triggering your review condition.")
    if interval := _unflagged_alternative(entry, prior, reported, predictions):
        notes.append(interval)
    return " ".join(notes)


def year_ago_challenge(draft, prior):
    """Compare the unsaved point with a flat year, using only a verified pre-lock baseline."""
    comparison = ForecastRevision(prior, Decimal(draft.usd))
    note = comparison.test(draft.low_usd, draft.high_usd, against_last_year=True)
    checks = []
    if draft.low_usd:
        checks.append(draft.range_result(prior))
    if draft.review_when:
        checks.append("Review condition met" if draft.test_result(prior) else "Review condition not met")
    if checks:
        note += f"\nIf the result repeats {exact_usd(prior)} · " + " · ".join(checks)
    return note


def _overshoot(figure, prior):
    """A nonzero move in the expected direction can still leave the prior amount closer."""
    expected, actual = figure.target - prior, figure.reported - prior
    saved = figure.error_saved(prior)
    if expected * actual <= 0 or saved >= 0:
        return None
    entry = figure.entry
    distance = entry.range_distance(figure.reported) if entry.low_usd else None
    outcome = entry.test_result(figure.reported)
    return (entry.ticker, figure.label, entry.end, exact_usd(expected, signed=True), exact_usd(actual, signed=True),
            exact_usd((prior + figure.target) / 2), exact_usd(-saved),
            "—" if distance is None else "Outside" if distance else "Inside",
            "—" if outcome is None else "Met" if outcome else "Not met")


def render_overshoots(st, pairs, scope):
    rows, choices = [], []
    for figure, prior in pairs:
        if row := _overshoot(figure, prior):
            rows.append(row)
            entry = figure.entry
            if entry.reason or entry.alternative or entry.lesson_change:
                choices.append((row[:3], entry))
    if not rows:
        return
    fields = ("Holding", "Figure", "End", "Expected change", "Reported change", "Result for a tie",
              "Extra error", "Range", "Review condition")
    st.html(view._wrap(view._table("Right direction, larger error than a flat year", fields, rows)))
    st.caption("Both changes start at last year’s figure. The result moved in the expected direction, "
               "but by less than half the expected amount. Extra error compares absolute errors in USD. "
               "Which assumption drove the size of the expected move?")
    if not choices:
        return
    token = sha256(repr((rows, choices)).encode()).hexdigest()[:24]
    index = st.selectbox("Revisit the expected change", range(len(choices)), index=None,
                         format_func=lambda i: " · ".join(choices[i][0]), key=f"hp-overshoot-{scope}-{token}")
    if index is not None:
        _, entry = choices[index]
        notes = (("Original assumption", entry.reason), ("Alternative", entry.alternative),
                 ("Change after a lesson", entry.lesson_change))
        st.text("\n".join(f"{name} · {note}" for name, note in notes if note), width="stretch")


def render_year_ago(st, comparisons, estimates, baselines, lessons):
    """Evaluate each forecast against information available before its own lock."""
    rows, saved, sources, both, exceptions = [], [], {}, [], []
    paired = []
    count = sum(len(gaps) for gaps in comparisons.values())
    if not count:
        return
    for key, gaps in comparisons.items():
        for figure, _ in gaps:
            entry = figure.entry
            prior = baselines.get(entry)
            if not prior:
                continue
            amount = prior.figures[entry.basis]
            paired.append((figure, amount))
            gain = figure.error_saved(amount)
            saved.append(gain)
            rows.append((entry.ticker, figure.label, entry.end, figure.locked, prior.period.end, exact_usd(amount),
                         exact_usd(figure.target), exact_usd(figure.reported), exact_usd(gain, signed=True)))
            sources[key, prior.period.end, "Year-ago baseline"] = prior.period.source_url
            sources[key, entry.end, "Current result"] = estimates[key].source_url
            if lessons and lessons.get(entry) and entry.before_lesson_usd:
                improvement = figure.error_saved(Decimal(entry.before_lesson_usd))
                both.append(improvement > 0 and gain > 0)
                if improvement > 0 and gain < 0:
                    exceptions.append(f"{entry.ticker} · {figure.label} · {entry.end}")
    st.caption(f"{len(rows)} of {count} selected forecasts have a comparable year-ago 10-Q accepted before lock.")
    if not rows:
        return
    columns = ("Holding", "Figure", "Quarter end", "Locked UTC", "Prior end", "Last year", "My estimate",
               "Reported", "Error saved")
    st.html(view._wrap(view._table("Forecast accuracy versus prior-year filings", columns, rows)))
    st.caption(f"Compared with repeating last year’s amount · {sum(v > 0 for v in saved)} closer · "
               f"{saved.count(0)} tied · {sum(v < 0 for v in saved)} farther. "
               "Error saved is the reduction in absolute error for each forecast, in USD.")
    if both:
        st.caption(f"{sum(both)} of {len(both)} forecasts with both references were closer than both "
                   "the recalled starting amount and the year-ago figure.")
        for name in exceptions:
            st.caption(f"{name} · The revision reduced the error, but the year-ago figure was closer.")
    render_overshoots(st, paired, "portfolio")
    with st.expander("Check the year-ago and current filings"):
        for ((ticker, cik), end, label), url in sources.items():
            st.link_button(f"{label} · {ticker} · 10-Q ended {end}", url, key=f"hp-year-ago-{cik}-{end}-{label}")


def _revision_crossings(st, choices):
    """Count one-boundary moves separately from reversals across the entire range at lock."""
    from src.holdings_guidance import crossed_boundary, guidance_reversal

    groups, reversals, details = {}, {}, {}
    for index, (figure, _, revision, guide) in enumerate(choices):
        if reversal := guidance_reversal(guide, revision.earlier, revision.updated):
            closer, detail = reversal.result(figure.reported)
            reversals.setdefault(reversal.direction, []).append((figure.entry.ticker, closer))
            details[index] = f"Guidance at lock · {guide.interval} · {detail}"
            continue
        crossing = crossed_boundary(guide, revision.earlier, revision.updated)
        if not crossing:
            continue
        boundary, side = crossing
        earlier, edge, locked = (abs(figure.reported - n) for n in (revision.earlier, boundary, revision.updated))
        groups.setdefault(side, []).append((figure.entry.ticker, locked < min(earlier, edge)))
        details[index] = (f"Crossed {exact_usd(boundary)} · Absolute errors · Recalled {exact_usd(earlier)} · "
                          f"At boundary {exact_usd(edge)} · Locked {exact_usd(locked)}")
    for side, results in groups.items():
        tickers, wins = zip(*results, strict=True)
        st.caption(f"Moved {side} guidance after a lesson · {sum(wins)} of {len(wins)} closer than both the earlier "
                   f"amount and the crossed boundary · {', '.join(tickers)}")
    if groups:
        st.caption("These moves cross one bound of the guidance recorded before lock. Endpoints count "
                   "as inside. Revisit a revision to compare all three errors against reported revenue.")
    for direction, results in reversals.items():
        tickers, wins = zip(*results, strict=True)
        st.caption(f"{direction.capitalize()} guidance · {sum(wins)} of {len(wins)} closer than the recalled "
                   f"amount and both bounds · {', '.join(tickers)}. Revisit the revision to see all four errors.")
    return details


def render_portfolio_revisions(st, comparisons, estimates, lessons, guidance):
    """Score each linked point estimate once against the same verified result at both amounts."""
    from src.holdings_expectations import _lesson_counts, _lesson_repeat, _render_lesson_conditions

    rows, savings, sources = [], [], {}
    repeats, choices, conditions = {}, [], []
    guides = {figure: guide for figure, _, guide, _ in guidance.values()}
    missing = unverified = 0
    for key, gaps in comparisons.items():
        for figure, _ in gaps:
            entry = figure.entry
            if not entry.lesson_ref:
                continue
            source = lessons.get(entry)
            if source:
                conditions.append((source, figure, estimates[key].source_url))
            if not entry.before_lesson_usd:
                missing += 1
                continue
            if not source:
                unverified += 1
                continue
            previous, assessment, url = source
            earlier = Decimal(entry.before_lesson_usd)
            saved = figure.error_saved(earlier)
            savings.append(saved)
            revision = ForecastRevision(earlier, figure.target)
            side, repeated = _lesson_repeat(repeats, previous, figure, revision)
            choices.append((figure, assessment, revision, guides.get(figure)))
            timing = "Before" if _utc_timestamp(entry.saved_at).date() < _iso_date(entry.start) else "During"
            rows.append((key[0], figure.label, timing, previous.entry.end, entry.end, side, repeated, exact_usd(earlier),
                         exact_usd(figure.target), exact_usd(figure.reported), exact_usd(saved, signed=True)))
            sources[key, previous.entry.end, "Earlier lesson"] = url
            sources[key, entry.end, "Reported result"] = estimates[key].source_url
    count = len(rows) + missing + unverified
    if not count:
        st.caption("No checked estimates for the selected holdings link to earlier lessons.")
        return
    st.markdown("**Did my revisions get closer to the reported figures?**")
    st.caption(f"{len(rows)} of {count} lesson-linked forecasts compared · {missing} missing earlier amount · "
               f"{unverified} unverified. Only checked results in this selection count.")
    _render_lesson_conditions(st, conditions, "portfolio")
    if not rows:
        return
    st.caption(f"{sum(d > 0 for d in savings)} closer · {savings.count(0)} tied · "
               f"{sum(d < 0 for d in savings)} farther. Each figure counts once, regardless of holding size.")
    columns = ("Holding", "Figure", "Locked vs quarter", "Lesson quarter", "Result quarter", "Lesson estimate",
               "Repeated by", "Earlier", "Locked", "Reported", "Error saved")
    st.html(view._wrap(view._table("Forecast revisions across holdings", columns, rows)))
    st.caption("Both amounts were entered at lock. The earlier amount is your recollection. "
               "Error saved is the drop in absolute error against the same reported USD result. "
               "A smaller error cannot establish what caused the improvement.")
    for side, total, before, locked, closer in _lesson_counts(repeats):
        st.caption(f"{side} again · Earlier amounts {before} of {total} · Locked estimates {locked} of {total} · "
                   f"Closer but still {side.lower()} · {closer}")
    st.caption("A repeat means missing on the same side as the lesson’s estimate. Exact prior estimates and "
               "quarters differing in length by more than 14 days are excluded from repeat counts.")
    _revisit_lesson(st, choices, rows, sources)
    with st.expander("Check the filings for these revisions"):
        for ((ticker, cik), end, label), url in sources.items():
            st.link_button(f"{label} · {ticker} · 10-Q ended {end}", url,
                           key=f"hp-forecast-revision-{cik}-{end}-{label}")


def _revisit_lesson(st, choices, rows, sources):
    def label(index):
        figure = choices[index][0]
        return f"{figure.entry.ticker} · {figure.label} · {figure.entry.end}"

    crossings = _revision_crossings(st, choices)
    scope = sha256(repr((rows, sources, choices)).encode()).hexdigest()[:24]
    selected = st.selectbox("Revisit a lesson and revision", range(len(choices)), index=None,
                            format_func=label, key="hp-revisit-revision-" + scope)
    if selected is None:
        return
    figure, assessment, revision, _ = choices[selected]
    entry = figure.entry
    notes = [f"Lesson confirmed {assessment.reviewed_at[:10]} · {assessment.learning}",
             f"Change recorded at lock {entry.saved_at[:10]} · {entry.lesson_change}"]
    if entry.reason:
        notes.append("Original assumption · " + entry.reason)
    if entry.alternative:
        notes.append("Alternative · " + entry.alternative)
    st.text("\n".join(notes), width="stretch")
    st.caption(f"{revision.description(figure.reported)} · {revision.test(entry.low_usd, entry.high_usd)}")
    if selected in crossings:
        st.caption(crossings[selected])


def _replay_checks(draft, amount):
    cells = []
    outside = triggered = False
    if draft.low_usd:
        distance = draft.range_distance(amount)
        outside = bool(distance)
        side = "below" if distance < 0 else "above"
        cells.append(f"{exact_usd(abs(distance))} {side}" if distance else "Inside")
    if draft.review_when:
        triggered = draft.test_result(amount)
        cells.append("Met" if triggered else "Not met")
    return cells, outside, triggered


def render_review_examples(st, draft, guidance):
    """Probe only amounts supplied by the owner or present in the matching guidance at preview."""
    if not draft.review_when or not (draft.low_usd or guidance):
        return
    points = {}

    def add(label, amount):
        points.setdefault(Decimal(amount), []).append(label)

    add("Review threshold", draft.review_usd)
    add("My estimate", draft.usd)
    if draft.low_usd:
        add("My low", draft.low_usd)
        add("My high", draft.high_usd)
    if guidance:
        low, high = Decimal(guidance.low), Decimal(guidance.high)
        if low == high:
            add("Guidance target", low)
        else:
            add("Guidance low", low)
            add("Guidance high", high)
    rows, missed, flagged = [], [], []
    for amount, labels in sorted(points.items()):
        cells, outside, triggered = _replay_checks(draft, amount)
        band = ()
        if guidance:
            band = ("Below" if amount < low else "Above" if amount > high else "Inside",)
        if outside and not triggered:
            missed.append((amount, guidance is not None and low <= amount <= high))
        if draft.low_usd and not outside and triggered:
            flagged.append(amount)
        rows.append((" · ".join(labels), exact_usd(amount), *band, *cells))
    with st.expander("Which results would trigger my review?"):
        fields = ("Reference", "If reported", *(("Guidance",) if guidance else ()),
                  *(("My range",) if draft.low_usd else ()), "Review condition")
        st.html(view._wrap(view._table("Draft review condition at key amounts", fields, rows)))
        if missed:
            amount, inside = next((case for case in missed if case[1]), missed[0])
            detail = " and inside guidance" if inside else ""
            st.text(f"{exact_usd(amount)} would be outside your range{detail} without triggering a review.")
        if flagged:
            st.text(f"{exact_usd(flagged[0])} would be inside your range and trigger a review.")
        st.caption("These are hypothetical results. A threshold tie leaves the condition unmet. "
                   "An endpoint counts as inside. A one-sided rule may intentionally ignore some misses.")


def scaled_revenue_amount(estimate, target, reported):
    """Apply the earlier reported-to-estimated ratio before rounding the hypothetical result to cents."""
    if target is None or target <= 0 or estimate <= 0 or reported < 0:
        return None
    with localcontext() as ctx:
        ctx.prec = 60
        return (estimate * reported / target).quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)


def _scaled_revenue_row(draft, end, target, gap):
    if target is None:
        return None
    with localcontext() as ctx:
        # A small positive base can produce more than 28 digits, including in range distances.
        ctx.prec = 60
        reported = target + gap
        amount = scaled_revenue_amount(Decimal(draft.usd), target, reported)
        if amount is None:
            return None
        rate = 100 * gap / target
        checks, missed, hit = _replay_checks(draft, amount)
        cells = [end, exact_usd(target), exact_usd(reported), view.pct(rate), exact_usd(amount), *checks]
        return cells, missed, hit


def _review_gaps(st, draft, outcomes):
    if not (draft.low_usd and draft.review_when):
        return
    for pair, label in (
        ((True, False), "Outside your range without meeting your review condition"),
        ((False, True), "Inside your range and meeting your review condition"),
    ):
        ends = [end for end, result in outcomes.items() if result == pair]
        if ends:
            st.caption(f"{label} · {', '.join(ends)}")


def _review_miss_replay(st, misses, fixed, scaled):
    """Keep a historical rule's actual result separate from either hypothetical replay."""
    def outcome(pair):
        outside, met = pair
        return ("Outside" if outside else "Inside") + (" · Met" if met else " · Not met")

    rows = []
    include_scaled = any(end in scaled for end in misses)
    for end, (value, distance, when, limit, met) in misses.items():
        amount = exact_usd(abs(distance)) + (" below" if distance < 0 else " above")
        row = [end, exact_usd(value), amount, f"{when} {exact_usd(limit)}", "Met" if met else "Not met",
               outcome(fixed[end])]
        if include_scaled:
            row.append(outcome(scaled[end]) if end in scaled else "—")
        rows.append(row)
    with st.expander("Would my draft flag the errors behind earlier range misses?"):
        columns = ["Quarter end", "Reported", "Original miss", "Locked rule", "Review then", "Same USD error"]
        if include_scaled:
            columns.append("Same % error")
        st.html(view._wrap(view._table("Earlier range misses and draft review conditions", columns, rows)))
        for name, results in (("dollar", fixed), ("percentage", scaled)):
            repeated = [end for end, miss in misses.items() if not miss[-1] and results.get(end) == (True, False)]
            if repeated:
                st.caption(f"Still outside without review at the same {name} error · {', '.join(repeated)}")
        st.caption("Only verified misses with a locked range and rule appear here. Review then uses the original "
                   "condition. The scenarios use your draft estimate, range and rule together. A dash means that "
                   "error could not be scaled.")


def _review_timing(st, draft, cases):
    allowed = (_iso_date(draft.review_by) - _iso_date(draft.end)).days
    rows = []
    longer = 0
    for end, _, _, _, accepted, *_ in cases:
        days = (accepted.date() - _iso_date(end)).days
        longer += days > allowed
        label = "Longer" if days > allowed else "Shorter" if days < allowed else "Same"
        rows.append((end, accepted.date(), days, label))
    with st.expander("How soon did earlier 10-Qs arrive?"):
        unit = "day" if allowed == 1 else "days"
        st.caption(f"Your review date is {allowed} calendar {unit} after quarter end. SEC acceptance took longer "
                   f"in {longer} of {len(rows)} comparable quarters.")
        columns = ("Quarter end", "SEC acceptance · UTC", "Calendar days", "Compared with draft")
        st.html(view._wrap(view._table("Review date compared with earlier 10-Q timing", columns, rows)))
        st.caption("These are historical filing dates. They cannot predict the next filing or establish when "
                   "you saw the results. The company may announce earnings earlier.")


def render_error_replay(st, draft, replay):
    _, count, cases = replay
    rows, scaled = [], []
    estimate = Decimal(draft.usd)
    fixed_results, scaled_results, misses = {}, {}, {}
    columns = ["Earlier quarter", "Earlier error", "Draft plus error"]
    summary = [f"{len(cases)} of {count} earlier forecasts comparable"]
    for end, gap, *_, target, prior_miss in cases:
        if prior_miss:
            misses[end] = prior_miss
        hypothetical = estimate + gap
        checks, missed, hit = _replay_checks(draft, hypothetical)
        fixed_results[end] = missed, hit
        rows.append([end, exact_usd(gap, signed=True), exact_usd(hypothetical), *checks])
        if result := _scaled_revenue_row(draft, end, target, gap):
            cells, missed, hit = result
            scaled.append(cells)
            scaled_results[end] = missed, hit
    if draft.low_usd:
        columns.append("Draft range")
        outside = sum(miss for miss, _ in fixed_results.values())
        summary.append(f"{outside} outside your range")
    if draft.review_when:
        columns.append("Review condition")
        triggered = sum(hit for _, hit in fixed_results.values())
        summary.append(f"{triggered} met your review condition")
    st.markdown("**What if an earlier forecast error repeated?**")
    st.caption(" · ".join(summary))
    st.html(view._wrap(view._table("Draft tested against earlier errors", columns, rows)))
    _review_gaps(st, draft, fixed_results)
    st.caption("Earlier error is the reported amount minus your estimate, in USD. Each row adds that error "
               "to your draft. These examples ignore changes in business size and seasonality and carry no "
               "probability. Open Recent estimates to check each original 10-Q.")
    if scaled:
        st.markdown("**What if the same percentage error repeated?**")
        headers = ("Earlier quarter", "My estimate", "Reported", "Earlier error", "Scaled draft", *columns[3:])
        st.html(view._wrap(view._table("Draft revenue at earlier percentage errors", headers, scaled)))
        _review_gaps(st, draft, scaled_results)
        changed = [end for end, result in scaled_results.items() if result != fixed_results[end]]
        if changed:
            st.caption(f"Scaling changes the range or review result · {', '.join(changed)}")
        st.caption(f"{len(scaled)} of {len(cases)} verified cases use positive revenue estimates and nonnegative "
                   "reported sales. Multiply the draft by earlier reported revenue divided by the earlier estimate. "
                   "Range and review tests use the result rounded to cents. These scenarios carry no probability.")
    if misses:
        _review_miss_replay(st, misses, fixed_results, scaled_results)
    if draft.review_by:
        _review_timing(st, draft, cases)


@dataclass(frozen=True)
class ForecastRevision:
    earlier: Decimal
    updated: Decimal

    @property
    def direction(self):
        if self.updated == self.earlier:
            return "Unchanged"
        return "Raised" if self.updated > self.earlier else "Lowered"

    def repeat(self, prior_gap, reported):
        """Would either forecast miss in the same direction as the original lesson's point estimate?"""
        if prior_gap == 0:
            return None
        if prior_gap < 0:
            return self.earlier > reported, self.updated > reported
        return self.earlier < reported, self.updated < reported

    def test(self, low="", high="", *, against_last_year=False):
        """Keep the half-cent when neighboring cent amounts have an odd sum."""
        if self.updated == self.earlier:
            if against_last_year:
                return "Your draft is the same as last year’s amount. Both have equal absolute error for every result."
            return "The amount is unchanged. Both estimates have equal absolute error for every result."
        midpoint = (self.earlier + self.updated) / 2
        raised = self.updated > self.earlier
        side = "above" if raised else "below"
        comparison = "Your draft is closer than last year’s amount" if against_last_year else "The revised estimate is closer"
        message = (f"{comparison} only for results {side} {exact_usd(midpoint)}. "
                   "At that amount both estimates have equal absolute error.")
        if not low or not high:
            return message
        # A validated range contains the new point. Only the opposite endpoint can favor the old one.
        edge = Decimal(low if raised else high)
        name = "draft" if against_last_year else "revision"
        if edge == midpoint:
            endpoint = "lower" if raised else "upper"
            return message + f" The estimates tie at the {endpoint} bound and the {name} is closer elsewhere in range."
        if (edge > midpoint) == raised:
            return message + f" The {name} is closer for every result in your range."
        return message + " Your range includes results that could favor either estimate."

    def path(self, reported):
        """Crossing a result can reduce, preserve or increase the absolute error."""
        if self.earlier == self.updated:
            return "unchanged"
        if self.updated == reported:
            return "matched"
        if min(self.earlier, self.updated) < reported < max(self.earlier, self.updated):
            return "crossed"
        return "moved toward" if abs(self.updated - reported) < abs(self.earlier - reported) else "moved away"

    def description(self, reported):
        return "Unchanged" if self.earlier == self.updated else f"{self.direction} · {self.path(reported)}"
