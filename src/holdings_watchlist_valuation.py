"""Explain changes in one unheld company's annual P/E from existing private saves."""
from decimal import Decimal

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_analytics import checked_session_prices
from src.holdings_portfolio_valuation import _eligible
from src.holdings_post_earnings import _checked_inventory
from src.holdings_valuation_bridge import fixed_price_eps
from src.holdings_valuation_monitor import (
    _filing_change, _monitor_data, _quarter_change, _render_fixed_price, _render_quarters,
)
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


def _price_agrees(st, company, comparison, closes):
    """A retained Monitor close can contradict a saved price, never supply a missing one."""
    prior = comparison[0]
    date = prior["price_date"]
    if date in closes and closes[date] != prior["price"]:
        st.caption(f"{company.ticker} · Monitor and the saved close disagree on {date}. Verify both prices.")
        return False
    return True


def render_candidate_valuation(st, company, research, check, now):
    points, reason = _observations(company, research, check, now)
    if not points:
        st.caption(f"{company.ticker} · {reason}")
        return
    closes = dict(check["closes"])
    quarter = _quarter_change(points, research.inventory, "Checked")
    if quarter and _price_agrees(st, company, quarter, closes):
        _render_quarters(st, {company.ticker: quarter}, company_label="Company")
    pair, reason = _filing_change(points, research.inventory, "Checked")
    if reason:
        st.caption(f"{company.ticker} · {reason}")
        return
    if not pair:
        if quarter:
            return
        fixed = fixed_price_eps(points, research.inventory)
        if fixed:
            _render_fixed_price(st, {company.ticker: (points[0][0], fixed)}, company_label="Company")
        else:
            st.caption("A change needs eligible saves before and after a new 10-K or comparable annual "
                       "diluted EPS in the same report. Include industry comparisons when saving research.")
        return

    if not _price_agrees(st, company, pair, closes):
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
