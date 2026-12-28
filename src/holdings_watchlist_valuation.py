"""Explain changes in one unheld company's annual P/E from existing private saves."""
from decimal import Decimal, localcontext
from hashlib import sha256

from src import holdings_review as view
from src.company_sec_online_preview import REVENUE_LABELS, _iso_date, _utc_timestamp
from src.holdings_analytics import checked_session_prices
from src.holdings_portfolio_valuation import _eligible, _multiple
from src.holdings_post_earnings import _checked_inventory
from src.holdings_scenarios import scenario_dollars, scenario_rate
from src.holdings_sessions import close_time
from src.holdings_valuation_bridge import (
    _consistent_references, _dated, _ordinary_share, _retained, fixed_price_eps, monitor_price_conflict,
    same_eps_split_history,
)
from src.holdings_valuation_monitor import (
    _evidence, _filing_change, _monitor_data, _per_share, _quarter_change, _render_fixed_price, _render_quarters,
    render_price_effects,
)
from src.online_filing_context import same_filing_metadata
from src.verified_workbench_evidence import _private_evidence_available


def _observations(company, research, check, now):
    inventory = _checked_inventory(company, research.inventory, check, "Checked", now)
    if not inventory or not _private_evidence_available():
        return (), "Refresh the filing check in Monitor."
    saves = research.saves
    checked_at = _utc_timestamp(inventory["observed_at"])
    for save in saves[:10]:
        saved = _utc_timestamp(save.get("saved_at"))
        observed = _utc_timestamp(save.get("observed_at"))
        if not observed or not saved or not observed <= saved <= now or observed > checked_at:
            return (), "Check the dates of the saved research and refresh the filing check."
    # The candidate has no share count or position date. Check its quote on its own closing date.
    _, reason = checked_session_prices(company, check, check.get("close_date"), now)
    if reason:
        return (), "Refresh this company's closing price and split history in Monitor."
    subject, reason = _eligible(company, saves, check, inventory, now.date(), False)
    if not subject:
        return (), reason
    row, points = _monitor_data(company, saves, today=now.date(), inventory=inventory)
    return (points, "") if points else ((), row["Review"])


def _same_earnings_history(st, company, points, closes):
    """Inspect each copy before counting distinct dates on one annual earnings basis."""
    latest, annual, _ = points[0]
    values = {}
    for subject, filing, context in _evidence(points):
        if not same_filing_metadata(filing, annual):
            continue
        day = subject["price_date"]
        if issue := monitor_price_conflict(subject, closes):
            st.caption(f"{company.ticker} · {issue}")
            return True
        try:
            valid = (subject["eps"] == latest["eps"] and subject["period_start"] == latest["period_start"]
                     and _retained(context["filing_inventory"], annual) and _ordinary_share(context, subject)
                     and _dated(context, subject, annual) and _consistent_references(context, subject, annual)
                     and same_eps_split_history(subject, latest))
        except (KeyError, TypeError, AttributeError, ValueError, OverflowError):
            valid = False
        if not valid:
            st.caption(f"{company.ticker} · Check the filing, split history and quote references for {day} "
                       "before comparing closes on the same annual EPS.")
            return True
        values[day] = Decimal(str(subject["price"]))
    if len(values) < 2:
        return False

    price = values[latest["price_date"]]
    eps = Decimal(str(latest["eps"]))
    rows = []
    with localcontext() as ctx:
        ctx.prec = 128
        for day, earlier in sorted(values.items(), reverse=True):
            measures = ("—", "—", "—") if day == latest["price_date"] else (
                scenario_rate((price - earlier) * 100 / earlier),
                scenario_rate((price - earlier) / eps, "×"), _per_share(eps * price / earlier))
            rows.append((day, view.exact_usd(earlier), view.exact_usd(eps), f"{earlier / eps:.2f}×", *measures))
    lower = sum(p < price for p in values.values())
    higher = sum(p > price for p in values.values())
    equal = len(values) - 1 - lower - higher
    columns = ("Close date", "Price", "Annual EPS", "P/E", "Price to latest", "P/E to latest", "EPS for same P/E")
    links = (view._link(latest["filing_ref"], f"10-K · {latest['period_end']}"),
             view._link(latest["price_source_ref"], f"{company.ticker} prices"))
    st.html(view._wrap(view._table("Watchlist P/E on unchanged annual EPS", columns, rows)
                       + "<small>" + " · ".join(links) + "</small>"))
    st.caption(f"{company.ticker} · Earlier P/E versus the latest saved close · {lower} lower, {equal} equal, "
               f"{higher} higher. Each earlier date counts once across up to ten saves. Only price changes. "
               "The last column divides the latest price by each earlier unrounded multiple. "
               "These selected dates cannot establish a typical valuation.")
    return True


def _quarter_sales_check(st, statement, annual, progress):
    """Compare two historical YoY rates without extrapolating the latest quarter into a full year."""
    if not statement:
        return
    quarter, accepted = statement
    if quarter.form != "10-Q" or quarter.start <= annual["period_end"]:
        return
    if accepted >= close_time(_iso_date(annual["price_date"])):
        st.caption("The latest 10-Q was unavailable before the valuation close. Check it separately in Financials.")
        return
    basis = progress.definition
    label = None
    if basis and basis[0] == "us-gaap":
        label = "Revenue" if basis[1] == "Revenues" else REVENUE_LABELS.get(basis[1])
    if (not quarter.comparison_window or quarter.currency != "USD" or quarter.revenue_yoy_pct is None
            or not label or label != quarter.revenue_label
            or not annual["period_start"] <= quarter.prior_start <= quarter.prior_end <= annual["period_end"]):
        st.caption("Check the quarter’s sales definition and year-ago dates before comparing with annual growth.")
        return
    if max(abs(quarter.revenue_yoy_pct), abs(progress.annual_growth_pct)) > Decimal("1e20"):
        st.caption("The sales growth comparison is outside the supported range.")
        return
    recent = Decimal(f"{quarter.revenue_yoy_pct:.2f}") or Decimal(0)
    baseline = round(progress.annual_growth_pct, 2) or Decimal(0)
    fields = ("Sales basis", "Fiscal year end", "Annual YoY", "Quarter end", "Quarter YoY", "Quarter − annual")
    row = (label, annual["period_end"], view.pct(baseline), quarter.end, view.pct(recent),
           view.pct(recent - baseline, unit=" pp"))
    sources = (view._link(quarter.prior_source, f"Quarter ended {quarter.prior_end}"),
               view._link(quarter.source_url, f"Quarter ended {quarter.end}"))
    st.html(view._wrap(view._table("Latest quarterly sales versus the annual pace", fields, [row])
                       + "<small>" + " · ".join(sources) + "</small>"))
    st.caption("The gap compares the displayed year-over-year rates. The quarter is not annualized "
               "and does not change the EPS scenario.")


def _candidate_sales_pace(st, company, pair, progress, years, end, cases):
    from src.holdings_earnings_hurdle import _sales_pace_eps, eps_gap_display, show_sales_pace_basis

    old, latest, _ = pair
    result = _sales_pace_eps(progress, old["eps"], latest["eps"], years)
    if not result:
        st.caption("The sales scenario is outside the supported range.")
        return
    matched, difference, projected = result
    show_sales_pace_basis(st, company.ticker, old, latest, progress, matched, difference, end, company_label="Company")
    columns = ("Exit P/E", "Scenario EPS", "Required EPS", "EPS gap", "Required growth − sales growth")
    with localcontext() as ctx:
        ctx.prec = 60
        rows = [(_multiple(m), scenario_dollars(projected), scenario_dollars(target),
                 eps_gap_display(projected - target, path=False)[1],
                 scenario_rate(growth - progress.annual_growth_pct, " pp")) for m, target, growth in cases]
    st.html(view._wrap(view._table("Candidate EPS at the last sales growth rate", columns, rows)))
    st.caption("A negative EPS gap means this sales pace alone would fall short. Check what would have to "
               "change in earnings margin or diluted shares. This calculation ignores any separate operating plan.")


def _candidate_hurdle(st, company, research, points, check, now, *, pair=None, fixed=None):
    from src.holdings_earnings_hurdle import (
        _operating_test, _show_repeated_sales, checked_sales_change, hurdle_inputs, show_annual_change,
        show_required_earnings,
    )

    scope = (company.ticker, company.sec_cik, research.inventory["packet_digest"],
             tuple(s["snapshot_sha256"] for s in research.saves[:10]))
    prefix = "hp-candidate-hurdle-" + sha256(repr(scope).encode()).hexdigest()[:24]
    if not st.checkbox(f"What must {company.ticker} earn?", key=prefix):
        return
    subject, _, latest = points[0]
    price = view.exact_usd(Decimal(str(subject["price"])))
    eps = view.exact_usd(Decimal(str(subject["eps"])))
    st.markdown(f"[USD close {price} on {subject['price_date']}]({subject['price_source_ref']}) · "
                f"[Annual diluted EPS {eps} for {subject['period_end']}]({subject['filing_ref']})")
    st.caption("Enter your assumptions for two exit multiples. This test excludes dividends and stays in this "
               "view. It creates no position or saved valuation.")
    previous = None
    if pair:
        previous = pair[0]["period_end"], pair[0]["eps"]
    elif fixed:
        previous = fixed.prior_end, fixed.prior_eps
    inputs = hurdle_inputs(st, prefix)
    projection = show_required_earnings(st, subject, inputs, now, previous=previous)
    if not projection:
        return
    end, cases = projection
    years, *assumptions = inputs
    pace = pair and st.checkbox("Test EPS at the last sales growth rate", key=f"{prefix}-{end}-pace")
    progress = None
    if pace:
        progress = checked_sales_change(st, points, pair, research.saves, research.inventory, now)
        if progress:
            _quarter_sales_check(st, research.statement, subject, progress)
            _candidate_sales_pace(st, company, pair, progress, years, end, cases)
    operating = _operating_test(st, cases, end, f"{prefix}-{end}", context=latest["context"], years=years,
                                saves=research.saves, inventory=research.inventory, now=now)
    if pair:
        if operating:
            if not pace:
                progress = checked_sales_change(st, points, pair, research.saves, research.inventory, now)
            if progress:
                _show_repeated_sales(st, progress, pair[0], pair[1], end, years, cases, operating)
        show_annual_change(st, pair, end, years, assumptions, cases, check)


def render_candidate_valuation(st, company, research, check, now):
    points, reason = _observations(company, research, check, now)
    if not points:
        st.caption(f"{company.ticker} · {reason}")
        return
    closes = dict(check["closes"])
    history = _same_earnings_history(st, company, points, closes)
    quarter = _quarter_change(points, research.inventory, "Checked")
    if quarter and not monitor_price_conflict(quarter[0], closes):
        _render_quarters(st, {company.ticker: quarter}, company_label="Company")
    pair, reason = _filing_change(points, research.inventory, "Checked", check=check, prices=closes)
    if reason:
        st.caption(f"{company.ticker} · {reason}")
        return
    if not pair:
        fixed = fixed_price_eps(_evidence(points), research.inventory)
        if fixed and not quarter:
            _render_fixed_price(st, {company.ticker: (points[0][0], fixed)}, company_label="Company")
        elif not history and not quarter:
            st.caption("A change needs eligible saves before and after a new 10-K or comparable annual "
                       "diluted EPS in the same report. Include industry comparisons when saving research.")
        _candidate_hurdle(st, company, research, points, check, now, fixed=fixed)
        return

    left, right, change = pair
    columns = ("Close date", "Close", "Fiscal year end", "Diluted EPS", "Annual P/E")
    rows, links = [], []
    for subject in (left, right):
        rows.append((subject["price_date"], view.exact_usd(Decimal(str(subject["price"]))),
                     subject["period_end"], view.exact_usd(Decimal(str(subject["eps"]))),
                     f"{subject['multiple']:.2f}×"))
        links.append(view._link(subject["filing_ref"], f"10-K filed {subject['filed']}"))
    links.append(view._link(right["price_source_ref"], f"{company.ticker} prices"))
    headers = ("Company", "EPS growth", "Price effect", "EPS effect", "Net change")
    effects = [view.pct(v, unit="×") for v in (change.price_effect, change.earnings_effect, change.total)]
    summary = (company.ticker, view.pct(change.eps_growth * 100), *effects)
    st.html(view._wrap(view._table("Watchlist annual P/E", columns, rows)
                       + view._table("P/E changes across annual filings", headers, [summary])
                       + "<small>" + " · ".join(links) + "</small>"))
    st.caption("Start with the closest verified saved close before the new 10-K. Apply the latest saved price "
               "to the earlier annual EPS, then update EPS. Other news may also have affected the price. "
               "This review uses up to ten saves and excludes quarterly earnings.")
    render_price_effects(st, {(company.ticker, company.sec_cik): pair},
                         key="hp-watchlist-price-" + company.sec_cik, company_label="Company")
    _candidate_hurdle(st, company, research, points, check, now, pair=pair)
