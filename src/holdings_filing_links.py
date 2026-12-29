"""Recheck only the shared assumption behind a dated follow-up, on the forecast's fiscal interval."""
from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_concentration import stock_exposure, stock_values
from src.holdings_drivers import reviewed_business_groups
from src.holdings_filing_valuation import filing_close
from src.holdings_hypothesis_ui import _show_coverage, _test_coverage
from src.holdings_post_earnings import _checked_inventory
from src.holdings_scenarios import _scenario_key, scenario_weight
from src.holdings_thesis_filings import linked_filed_test


def _weights(st, row, ticker, values, day):
    linked = {link.ticker for link in row.links}
    groups = (("Reviewed company", {ticker}), ("Other linked stocks", linked - {ticker}),
              ("Outside this link", set(values) - linked))
    rows = [(label, ", ".join(sorted(names)) or "—", scenario_weight(stock_exposure(values, names)[1]))
            for label, names in groups]
    st.html(view._wrap(view._table("Holdings linked to this filing question",
                                  ("Group", "Holdings", "Stock weight"), rows)))
    st.caption(f"{day} close · Together the linked companies represent "
               f"{scenario_weight(stock_exposure(values, linked)[1])} of all stock value. "
               "The weight measures the size of those holdings. Their sensitivity to the event is unknown.")


def render_filing_links(st, item, first, quarter, *, profile, result, root, summaries, issuers, snapshots,
                        inventories, checks, coverage, incomplete, now):
    row = item.hypothesis
    keys = row.group[2]
    held = {p.identity for p in profile.positions}
    if (quarter.identity != item.review.identity or quarter.identity not in keys or not held.issuperset(keys)
            or not profile.confirmed or profile.unmatched):
        return None
    prefix = "hp-follow-links-" + item.reference
    if not st.checkbox("Review holdings linked to this question", key=prefix):
        return None
    close = filing_close(profile, result, quarter.accepted_at, now)
    interval = quarter.period.start, quarter.period.end
    available = {k: summaries[k] for k in keys if k in summaries and k not in incomplete and coverage.get(k) == "Checked"}
    tests = {}
    for key in available:
        issuer = issuers[key]
        inventory = _checked_inventory(issuer, inventories.get(key), checks.get(key, {}), coverage[key], now)
        anchor = original_period_filing(inventory, interval[1]) if inventory else None
        if not anchor or anchor["form"] != "10-Q":
            continue
        test = linked_filed_test(issuer, row, snapshots.get(key), inventory, now, interval=interval)
        if test:
            tests[key] = test
            if close and _utc_timestamp(anchor["accepted_at"]) >= close:
                close = None
    prices = _scenario_key(result, True, profile.revision) if close else None
    inputs = first, quarter, tests, prices
    approved = reviewed_business_groups(
        st, root, profile, available, keys, now, prefix=prefix, exact=row, inputs=inputs,
        explanation="Compare each company's own test for the same fiscal dates. "
                    + ("Include portfolio weights at the checked close." if close else "Weights unavailable."))
    if not approved:
        if approved == ():
            st.caption("The original business links could not be confirmed against current disclosures. "
                       "Review the latest assumption in Financials.")
        return None
    values = stock_values(result["positions"]) if close else None
    if values:
        _weights(st, row, quarter.identity[0], values, result["as_of"])
    _show_coverage(st, [(row.question, *_test_coverage(row.links, tests, values))], weighted=bool(values))
    st.caption(f"{interval[0]} to {interval[1]} · {len(tests)} of {len(keys)} tests have matching original 10-Qs. "
               "A company with different fiscal dates or insufficient evidence stays unscored.")
    for (ticker, cik), test in tests.items():
        st.text(f"{ticker} · {test.intervals}\n{test.result}", width="stretch")
        for end, url in test.sources:
            if (ticker, cik) == quarter.identity and end == quarter.period.end:
                continue  # The verified filing is already linked next to the forecast.
            st.link_button(f"{ticker} · Linked 10-Q · {end}", url, key=f"{prefix}-{cik}-{end}")
    return approved, inputs
