"""Test the remaining annual sales needs against a dated, adjacent quarter of guidance."""
from datetime import timedelta
from decimal import Decimal, localcontext

from src import holdings_expectations as forecasts, holdings_guidance as guidance, holdings_review as view
from src.company_sec_online_preview import _iso_date, _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_earnings_hurdle import _plan_bound
from src.holdings_portfolio_valuation import _numbers


def _next(year, estimates, outlooks, now):
    last = year.reports[-1]
    basis = last.period.facts["revenue"].definition[1]
    start = (_iso_date(last.period.end) + timedelta(days=1)).isoformat()
    left = 3 - len(year.reports)

    def adjacent(row):
        if ((row.ticker, row.sec_cik) != last.identity or _utc_timestamp(row.saved_at) > now
                or row.start != start or row.basis not in guidance._REVENUE):
            return False
        if row.basis != basis:
            raise ValueError("Check the revenue definition for the next quarter against the filed sales.")
        return True

    mine = [e for e in estimates if adjacent(e)]
    versions = [g for g in outlooks if adjacent(g)]
    ends = {row.end for row in (*mine, *versions)}
    if not ends:
        raise ValueError(f"No saved revenue estimate or guidance starts on {start}.")
    if len(ends) != 1 or len(mine) > 1:
        raise ValueError("The next quarter has conflicting fiscal dates. Check the saved ranges.")
    end = ends.pop()
    if not 71 * left <= (year.end - _iso_date(end)).days <= 106 * left:
        raise ValueError("The next quarter does not align with the assumed fiscal year end.")
    return start, end, mine[0] if mine else None, versions


def _coverage(lo, hi, required):
    if required is None:
        return "—"
    if lo == hi:
        return "Meets" if lo >= required else "Below"
    return "All" if lo >= required else "None" if hi < required else "Part"


def _blind_spot(entry, low, high, required):
    """Could a value in this closed interval miss the target without crossing the strict rule?"""
    if required is None or not entry or not entry.review_when:
        return "—"
    limit = Decimal(entry.review_usd)
    if entry.review_when == "Below":
        low = max(low, limit)
    else:
        high = min(high, limit)
    return "Yes" if low <= high and low < required else "No"


def _bands(st, entry, versions, token):
    bands = []
    if entry:
        point = Decimal(entry.usd)
        st.text(f"My estimate · {entry.saved_at} · {view.exact_usd(point)}", width="stretch")
        if entry.review_when:
            st.caption(entry.test_label())
        if point >= 0:
            bands.append(("My estimate", point, point))
        if entry.low_usd and Decimal(entry.low_usd) >= 0:
            bands.append(("My range", Decimal(entry.low_usd), Decimal(entry.high_usd)))
        if point < 0 or entry.low_usd and Decimal(entry.low_usd) < 0:
            st.caption("Negative sales estimates or ranges are excluded from this test.")
    if not versions:
        st.caption("No matching guidance recorded.")
        return bands
    latest = versions[-1]
    prior = guidance._at_lock(versions, entry) if entry else None
    if entry and not prior:
        st.caption("No matching guidance was recorded before the forecast lock.")
    for name, row in (("Guidance at lock", prior), ("Latest guidance", latest)):
        if not row or name == "Guidance at lock" and prior == latest:
            continue
        if prior == latest:
            name = "Guidance at lock and latest"
        st.text(f"{name} · {row.interval} · Published {row.published} · Recorded {row.saved_at}", width="stretch")
        st.text(row.wording, width="stretch")
        st.link_button(f"{name} · Check transcript or release", row.source, key=_scope(token, row))
        if not row.withdrawn:
            bands.append((name, Decimal(row.low), Decimal(row.high)))
        else:
            st.caption("Withdrawn guidance provides no current range.")
    return bands


def render_quarter(st, root, year, gaps, plan, now, token):
    try:
        estimates, _ = forecasts.expectations(root)
        outlooks, _ = guidance.saved_guidance(root)
    except (ValueError, OSError, RecursionError):
        st.caption("Could not verify the private forecast and guidance histories.")
        return
    try:
        start, end, entry, versions = _next(year, estimates, outlooks, now)
    except ValueError as exc:
        st.caption(str(exc))
        return
    st.markdown(f"**{plan.ticker} · Revenue from {start} to {end}**")
    st.caption("The ranges are owner records. Compare them with today's valuation test. A later transcription "
               "cannot establish what was known at the time. The calculated requirement is separate from guidance.")
    if _iso_date(end) <= now.date():
        st.caption("The quarter has ended. This replay does not supply the reported result.")
    bands = _bands(st, entry, versions, token)
    if not bands:
        return
    with localcontext() as ctx:
        ctx.prec = 60
        later = Decimal(0)
        if end != year.end.isoformat():
            st.caption(f"Keep the period after {end} through {year.end} separate from the next quarter.")
            raw = st.number_input("Sales after that quarter through fiscal year end (USD)", min_value=0.,
                                  value=None, key=_scope(token, entry, versions, gaps))
            if raw is None:
                st.caption("Enter the later sales assumption to isolate the next quarter’s requirement.")
                return
            try:
                later, = _numbers(raw)
            except ValueError as exc:
                st.caption(str(exc))
                return
        else:
            st.caption("This period ends at the assumed fiscal year end. No fourth-quarter actual is inferred.")
        rows = []
        for target, gap in gaps:
            required = max(Decimal(0), gap - later) if gap is not None else None
            for name, low, high in bands:
                rows.append((target, _plan_bound(required, "$"), name, _coverage(low, high, required),
                             _blind_spot(entry, low, high, required)))
        fields = ("Target", "Next quarter needs", "Source", "Enough sales?", "Can miss without review?")
        st.html(view._wrap(view._table("Quarterly ranges against remaining sales", fields, rows)))
        st.caption("All, part or none of each range can meet the requirement. Equality meets it. The last column "
                   "asks whether a miss inside the source range could escape your locked revenue rule, including "
                   "a tie at its threshold. A dash indicates no rule or no feasible sales target.")
        return bands, later
