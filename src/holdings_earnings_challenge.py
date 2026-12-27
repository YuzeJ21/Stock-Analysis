"""Test personal estimate differences against a second, independently dated comparison."""
from decimal import Decimal, localcontext
from hashlib import sha256

from src import holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_estimate_outcomes import _previous_lesson, lesson_reference, render_other_assessment
from src.holdings_expectations import _INCOME, _direct_quarter, _income_effects, prior_year_estimate_basis
from src.holdings_forecast_revision import ForecastRevision, year_ago_reasoning
from src.holdings_fundamentals import latest_snapshot
from src.holdings_measure_guidance import similar_quarter_length
from src.holdings_scenarios import scenario_rate


def _interpretation(figure, previous):
    """The estimate gap and the year-on-year change answer different questions, including for losses."""
    surprise, annual = figure.difference, figure.reported - previous
    if surprise > 0 and annual < 0:
        return "Above my estimate, still below last year"
    if surprise < 0 and annual > 0:
        return "Below my estimate, still above last year"
    if not surprise and not annual:
        return "Matched my estimate and last year"
    if not annual:
        return "Unchanged from last year"
    if not surprise:
        return "Matched my estimate"
    return "Above both comparisons" if surprise > 0 else "Below both comparisons"


def _margin_test(income, sales, previous):
    if sales.reported <= 0:
        return None
    with localcontext() as precision:
        precision.prec = 60
        reported = 100 * income.reported / sales.reported
        required = 100 * previous / sales.reported
        difference = 100 * (previous - income.reported) / sales.reported
        return (f"At reported revenue of {view.exact_usd(sales.reported)}, matching last year’s "
                f"{income.label.lower()} would require a {required:,.2f}% margin. "
                f"Reported margin was {reported:,.2f}% · Change needed {scenario_rate(difference, unit=' pp')}.")


def _operating_change(issuer, comparison, prior, income, sales, snapshot, inventory, now):
    """Reconcile two reported years, independent of the personal estimate gap."""
    profit, old_income = income
    revenue, old_sales = sales
    old_op = prior.facts.get("operating_income")
    if (not old_op or old_op.definition != ("us-gaap", "OperatingIncomeLoss")
            or min(old_sales, revenue.reported) <= 0 or comparison.gap or len(comparison.figures) != 2):
        return None
    current, _ = _direct_quarter(issuer, snapshot, inventory, now, comparison.end)
    if (not current or current.period.source_url != comparison.source_url
            or current.accepted_at != comparison.accepted_at
            or any(not current.matches(f.entry) or current.figures[f.basis] != f.reported
                   for f in comparison.figures)):
        return None
    new_op = current.period.facts.get("operating_income")
    if not new_op or new_op.definition != old_op.definition:
        return None
    with localcontext() as ctx:
        ctx.prec = 60
        before, after = Decimal(str(old_op.value)), Decimal(str(new_op.value))
        prior_margin, margin = 100 * before / old_sales, 100 * after / revenue.reported
        sales_effect, margin_effect = _income_effects(old_sales, before, revenue.reported, after)
        operating, total = after - before, profit.reported - old_income
        remaining = total - operating
        detail = (f"Operating margin · {view.pct(prior_margin, signed=False)} to {view.pct(margin, signed=False)} "
                  f"({view.pct(margin - prior_margin, unit=' pp')})\n"
                  f"Revenue at prior operating margin {view.exact_usd(sales_effect, signed=True)} · "
                  f"Operating margin effect {view.exact_usd(margin_effect, signed=True)}\n"
                  f"Operating profit change {view.exact_usd(operating, signed=True)} · "
                  f"Remaining change {view.exact_usd(remaining, signed=True)} · "
                  f"{profit.label} change {view.exact_usd(total, signed=True)}")
    if operating * total <= 0 and operating:
        question = "Which items offset the operating change? Check taxes, interest and other lines in both filings."
    elif abs(remaining) > abs(operating):
        question = "Most of the change lies outside operating profit. Which other items changed, and could they recur?"
    elif abs(margin_effect) > abs(sales_effect):
        question = "Which costs or shifts in sales mix could explain the change in operating margin?"
    elif revenue.reported == old_sales:
        question = "Did changes in price, volume or mix offset each other at unchanged revenue?"
    else:
        question = "How much of the revenue change came from price, volume or mix?"
    return detail, question


def _lesson_comparison(old, current):
    """Keep point errors comparable when only one forecast included a range."""
    headers = ("Quarter end", "Estimate", "Reported", "Gap", "Absolute gap")
    figures = (old, current)
    rows = [(figure.entry.end, view.exact_usd(figure.target), view.exact_usd(figure.reported),
             view.exact_usd(figure.difference, signed=True), view.exact_usd(abs(figure.difference)))
            for figure in figures]
    if not any(figure.entry.low_usd for figure in figures):
        return headers, rows, ""
    headers += ("Locked range", "Width", "Gap outside range")
    comparisons = []
    for index, figure in enumerate(figures):
        entry = figure.entry
        if not entry.low_usd:
            rows[index] += ("—", "—", "—")
            continue
        low, high = Decimal(entry.low_usd), Decimal(entry.high_usd)
        distance = entry.range_distance(figure.reported)
        comparisons.append((high - low, distance))
        rows[index] += (f"{view.exact_usd(low)} to {view.exact_usd(high)}", view.exact_usd(high - low),
                        view.exact_usd(distance, signed=True) if distance else "Inside")
    note = ""
    if len(comparisons) == 2:
        (old_width, old_miss), (width, miss) = comparisons
        if old_miss and not miss and width > old_width:
            note = ("The later result fell inside a wider range. Compare the absolute gaps to see whether "
                    "the point estimate also got closer.")
    return headers, rows, note


def _revision_result(st, figure):
    """Compare both amounts on a single verified result. No causal attribution."""
    entry = figure.entry
    if not entry.lesson_ref:
        st.caption("Use of this lesson was not recorded. It was available before the forecast was locked.")
        return
    if not entry.before_lesson_usd:
        st.caption("You recorded a change in reasoning with no earlier amount to compare.")
        return
    initial = Decimal(entry.before_lesson_usd)
    rows = []
    for name, value in (("Earlier amount", initial), ("Locked estimate", figure.target)):
        gap = figure.reported - value
        rows.append((name, entry.end, view.exact_usd(value), view.exact_usd(figure.reported),
                     view.exact_usd(gap, signed=True), view.exact_usd(abs(gap))))
    columns = ("Same quarter", "Quarter end", figure.label, "Reported", "Gap", "Absolute error")
    st.html(view._wrap(view._table("Same-quarter forecast revision", columns, rows)))
    revision = ForecastRevision(initial, figure.target)
    if initial != figure.target:
        path = revision.path(figure.reported)
        if path == "moved away":
            path += " from"
        st.caption(f"The revision {path} the reported result. " + revision.test())
    saved = figure.error_saved(initial)
    if saved:
        direction = "reduced" if saved > 0 else "increased"
        result = f"The revision {direction} absolute error by {view.exact_usd(abs(saved))}."
    else:
        result = "The absolute error was unchanged."
    st.caption(result + " Both amounts were recorded together at lock. This comparison cannot establish "
               "what caused the difference.")


def _recall(st, issuer, comparison, entries, snapshot, inventory, now, root):
    for current in comparison.figures:
        entry = current.entry
        locked = _utc_timestamp(entry.saved_at)
        try:
            context = dict(root=root, cutoff=now, start=_iso_date(entry.start), end=_iso_date(entry.end),
                           basis=entry.basis, locked_at=locked, reference=entry.lesson_ref)
            prior = _previous_lesson(issuer, entries, snapshot, inventory, **context)
        except (ValueError, OSError, RecursionError):
            st.caption("The earlier assessment could not be verified. Check Notes.")
            continue
        if entry.lesson_ref and (not prior or lesson_reference(prior[1]) != entry.lesson_ref):
            st.caption(f"{current.label} · Cannot verify the lesson linked at lock. "
                       "Check its original assessment and filing in Notes.")
            continue
        if not prior:
            continue
        old, row, url = prior
        st.markdown(f"**{current.label} · What had I planned to test?**")
        judgment = row.outcome_state.replace("_", " ").capitalize()
        st.text(f"{old.label} · {judgment} · Lesson recorded {row.reviewed_at[:10]} · {row.learning}", width="stretch")
        _revision_result(st, current)
        if entry.reason:
            st.text(f"Assumption locked {entry.saved_at[:10]} · {entry.reason}", width="stretch")
        st.link_button(f"Lesson source · {entry.ticker} · {current.label} · 10-Q ended {old.entry.end}", url,
                       key="hp-lesson-source-" + row.outcome_id)
        if not similar_quarter_length(old.entry, _iso_date(entry.start), _iso_date(entry.end)):
            st.caption("Quarter lengths differ by more than 14 days. Compare the two estimates for the current "
                       "quarter separately from the earlier lesson.")
            continue
        if entry.lesson_ref:
            render_other_assessment(st, issuer, entries, snapshot, inventory, prior, context)
        headers, rows, note = _lesson_comparison(old, current)
        st.html(view._wrap(view._table("Forecast gaps before and after a lesson", headers, rows)))
        if note:
            st.caption(note)
        if old.difference > 0 and current.difference > 0:
            prompt = "Both estimates were below the reported figures. Did the same assumption recur?"
        elif old.difference < 0 and current.difference < 0:
            prompt = "Both estimates were above the reported figures. Did the same assumption recur?"
        else:
            prompt = "What changed between these estimates, and did the earlier test help distinguish the causes?"
        st.caption(prompt + " These two USD gaps alone cannot show whether the lesson improved the estimate.")


def render_challenge(st, issuer, comparison, snapshot, inventory, now, *, entries, project_root):
    """Called only for estimates already matched to the selected, recently checked original 10-Q."""
    latest = latest_snapshot(snapshot)
    scope = latest["snapshot_id"], inventory["packet_digest"], comparison.figures
    control = "hp-challenge-" + sha256(repr(scope).encode()).hexdigest()[:24]
    if not st.checkbox("Challenge my estimates against last year", key=control):
        return
    _recall(st, issuer, comparison, entries, snapshot, inventory, now, project_root)
    rows, verified, prior = [], {}, None
    for figure in comparison.figures:
        # Two estimates may have been locked at different times. Verify the information available to each.
        source = prior_year_estimate_basis(issuer, [figure.entry], snapshot, inventory, now)
        if not source:
            st.caption(f"{figure.label} · No matching prior-year 10-Q verified before the estimate was locked.")
            continue
        prior = source.period
        previous = source.figures[figure.basis]
        verified[figure.basis] = (figure, previous)
        rows.append((figure.label, view.exact_usd(previous), view.exact_usd(figure.target),
                     view.exact_usd(figure.reported), view.exact_usd(figure.difference, signed=True),
                     view.exact_usd(figure.reported - previous, signed=True),
                     view.exact_usd(figure.error_saved(previous), signed=True), _interpretation(figure, previous)))
    if not rows:
        return
    st.markdown(f"**{issuer.ticker} · Did the business and my estimate tell the same story?**")
    st.caption("Reported figures come from two direct quarters. The estimate is your assumption. "
               "Both differences use the current reported amount as the starting point. Positive error saved "
               "means your estimate was closer than repeating last year’s figure.")
    headers = ("Figure", "Prior year", "My estimate", "Reported", "vs estimate", "vs prior year",
               "Absolute error saved", "Interpretation")
    st.html(view._wrap(view._table("Estimate and prior-year comparisons", headers, rows)))
    with st.container(horizontal=True):
        st.link_button(f"Earlier 10-Q · {prior.start} to {prior.end}", prior.source_url, key=control + "-prior")
        st.link_button(f"Current 10-Q · {comparison.end}", comparison.source_url, key=control + "-current")
    income = next((pair for basis, pair in verified.items() if basis in _INCOME), None)
    sales = next((pair for basis, pair in verified.items() if basis not in _INCOME), None)
    explanation = None
    if income and sales:
        if detail := _margin_test(income[0], sales[0], income[1]):
            st.text("Fixed revenue test · " + detail, width="stretch")
        explanation = _operating_change(issuer, comparison, prior, income, sales, snapshot, inventory, now)
        if explanation:
            st.text("Year over year · " + explanation[0], width="stretch")
            st.caption("Revenue and margin effects add to the operating change. The remainder is the change "
                       "in reported income less the operating change. Its components need separate review.")
    for figure, previous in verified.values():
        entry = figure.entry
        if check := year_ago_reasoning(entry, previous, reported=figure.reported):
            st.text(f"{figure.label} · {check}", width="stretch")
        if entry.alternative:
            locked = _utc_timestamp(entry.saved_at)
            st.text(f"My competing explanation · {figure.label} · Locked {locked:%Y-%m-%d %H:%M UTC}\n"
                    f"{entry.alternative}", width="stretch")
    if explanation:
        question = explanation[1]
    elif income and sales and (income[0].reported - income[1]) * (sales[0].reported - sales[1]) < 0:
        question = ("Revenue and income moved in opposite directions year over year. "
                    "Did operating margin move with income, or did items below operating income explain the difference?")
    elif income:
        question = ("Would the change in income still hold after separating operating profit, tax and other items? "
                    "Compare each line with the prior-year quarter.")
    else:
        question = ("How much of the revenue change came from price, volume or mix? "
                    "Check the disclosed volumes and prices on the same basis.")
    st.text("Next test · " + question, width="stretch")
    st.caption("The underlying cause and whether it will persist are unknown. "
               "This calculation makes no judgment about your thesis.")
