"""Test personal estimate differences against a second, independently dated comparison."""
from decimal import localcontext
from hashlib import sha256

from src import holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_estimate_outcomes import _previous_lesson
from src.holdings_expectations import _INCOME, prior_year_estimate_basis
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


def _recall(st, issuer, comparison, entries, snapshot, inventory, now, root):
    for current in comparison.figures:
        entry = current.entry
        locked = _utc_timestamp(entry.saved_at)
        try:
            prior = _previous_lesson(issuer, entries, snapshot, inventory, root=root, cutoff=now,
                                     start=_iso_date(entry.start), basis=entry.basis, locked_at=locked)
        except (ValueError, OSError, RecursionError):
            st.caption("The earlier assessment could not be verified. Check Notes.")
            continue
        if not prior:
            continue
        old, row, url = prior
        st.markdown(f"**{current.label} · What had I planned to test?**")
        st.text(f"Lesson recorded {row.reviewed_at[:10]} · {row.learning}", width="stretch")
        if entry.reason:
            st.text(f"Assumption locked {entry.saved_at[:10]} · {entry.reason}", width="stretch")
        rows = [(figure.entry.end, view.exact_usd(figure.target), view.exact_usd(figure.reported),
                 view.exact_usd(figure.difference, signed=True), view.exact_usd(abs(figure.difference)))
                for figure in (old, current)]
        st.html(view._wrap(view._table("Forecast gaps before and after a lesson",
                                       ("Quarter end", "Estimate", "Reported", "Gap", "Absolute gap"), rows)))
        st.link_button(f"Lesson source · {entry.ticker} · {current.label} · 10-Q ended {old.entry.end}", url,
                       key="hp-lesson-source-" + row.outcome_id)
        if old.difference > 0 and current.difference > 0:
            prompt = "Both estimates were below the reported figures. Did the same assumption recur?"
        elif old.difference < 0 and current.difference < 0:
            prompt = "Both estimates were above the reported figures. Did the same assumption recur?"
        else:
            prompt = "What changed between these estimates, and did the earlier test help distinguish the causes?"
        st.caption(prompt + " These two USD gaps alone cannot show whether the lesson improved the estimate.")


def render_challenge(st, issuer, comparison, snapshot, inventory, now, *, entries, project_root):
    """Called only for estimates already matched to the selected, recently checked original 10-Q."""
    scope = snapshot["snapshot_id"], inventory["packet_digest"], comparison.figures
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
                     view.exact_usd(figure.reported - previous, signed=True), _interpretation(figure, previous)))
    if not rows:
        return
    st.markdown(f"**{issuer.ticker} · Did the business and my estimate tell the same story?**")
    st.caption("Reported figures come from two direct quarters. The estimate is your assumption. "
               "Both differences use the current reported amount as the starting point.")
    headers = ("Figure", "Prior year", "My estimate", "Reported", "vs estimate", "vs prior year", "Interpretation")
    st.html(view._wrap(view._table("Estimate and prior-year comparisons", headers, rows)))
    with st.container(horizontal=True):
        st.link_button(f"Earlier 10-Q · {prior.start} to {prior.end}", prior.source_url, key=control + "-prior")
        st.link_button(f"Current 10-Q · {comparison.end}", comparison.source_url, key=control + "-current")
    income = next((pair for basis, pair in verified.items() if basis in _INCOME), None)
    sales = next((pair for basis, pair in verified.items() if basis not in _INCOME), None)
    if income and sales:
        if detail := _margin_test(income[0], sales[0], income[1]):
            st.text("Fixed revenue test · " + detail, width="stretch")
    for figure, _ in verified.values():
        entry = figure.entry
        if entry.alternative:
            locked = _utc_timestamp(entry.saved_at)
            st.text(f"My competing explanation · {figure.label} · Locked {locked:%Y-%m-%d %H:%M UTC}\n"
                    f"{entry.alternative}", width="stretch")
    if income and sales and (income[0].reported - income[1]) * (sales[0].reported - sales[1]) < 0:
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
