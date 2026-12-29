"""Match direct income statements to the exact dates of each cumulative cash observation."""
from fractions import Fraction

from src import holdings_incremental_cash as growth, holdings_review as view
from src.company_operating_metrics import _same_year_interval
from src.company_sec_online_preview import _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_expectations import _direct_quarter
from src.holdings_forecast_offsets import _money
from src.reported_earnings import _adjacent_quarters

OPEN = "Match quarterly sales to these cumulative cash periods"
TRACE = "Direct quarters used in the cash comparison"


def _cover(key, cash, context):
    inventory = context["inventories"][key]
    start, end = cash.period.start, cash.period.end
    if any(r["form"] in ("10-Q", "10-Q/A") and (not r["period_end"] or start <= r["period_end"] <= end)
           for r in inventory.get("metadata_gaps", ())):
        return
    dates = sorted(r["period_end"] for r in inventory["periods"]["quarterly"] if start <= r["period_end"] <= end)
    if len(dates) not in (2, 3) or dates[-1] != end or len(set(dates)) != len(dates):
        return
    reports = []
    for day in dates:
        receipt = original_period_filing(inventory, day)
        report, _ = _direct_quarter(context["issuers"][key], context["snapshots"][key],
                                    inventory, context["now"], day)
        if not receipt or not report:
            return
        q = report.period
        fact = q.facts.get("revenue")
        if (report.identity != key or receipt["form"] != "10-Q" or receipt["accession"] != q.accession
                or receipt["source_url"] != q.source_url or _utc_timestamp(receipt["accepted_at"]) != report.accepted_at
                or not fact or fact.definition[1] == "SalesRevenueGoodsNet" or fact.value < 0
                or report.figures.get(fact.definition[1]) != Fraction(str(fact.value))):
            return
        if reports:
            if (not _adjacent_quarters(reports[-1].period, q) or reports[-1].accepted_at >= report.accepted_at):
                return
        elif q.start != start:
            return
        reports.append(report)
    if q.accession == cash.period.accession and q.source_url == cash.period.source_url:
        return tuple(reports)


def _total(reports, field):
    return sum((Fraction(str(q.period.facts[field].value)) for q in reports), Fraction())


def compare(key, new, old, context):
    if not new or not old or key in context["incomplete"] or not _same_year_interval(old.period, new.period):
        return
    a, b = (_cover(key, item, context) for item in (old, new))
    if (not a or not b or len(a) != len(b) or a[-1].accepted_at >= b[0].accepted_at
            or any(not _same_year_interval(x.period, y.period) for x, y in zip(a, b, strict=True))):
        return
    all_reports = a+b
    if len({q.period.facts["revenue"].definition for q in all_reports}) != 1:
        return
    income = [q.period.facts.get("operating_income") for q in all_reports]
    comparable = all(income) and len({f.definition for f in income}) == 1

    def amounts(cash, reports):
        return growth.Figures(_total(reports, "revenue"), _total(reports, "operating_income") if comparable else None,
                              Fraction(cash.operations), Fraction(cash.spending))

    first, second = amounts(old, a), amounts(new, b)
    if min(first.sales, second.sales) > 0:
        return growth.Growth(first, second), all_reports


def render(st, profile, context, results, selected, token):
    if not st.checkbox(OPEN, key=token+"-conversion"):
        return
    cases, traces = {}, {}
    for key, (new, old) in results.items():
        comparison = compare(key, new, old, context)
        if comparison:
            item, traces[key] = comparison
            cases[key] = new.period.end, item
    st.caption("Sales and operating profit are calculated sums of consecutive direct 10-Qs. Cash and PP&E come "
               "from the cumulative figures above. Both years must have matching dates and definitions. A missing "
               "quarter, disputed sale or partial period leaves that holding unmeasured.")
    growth.render(st, profile, context, cases, selected)
    if selected not in traces:
        return
    reports = traces[selected]
    with st.expander("Check each quarter against the cumulative cash dates"):
        rows = []
        for q in reports:
            p = q.period
            sales, profit = p.facts["revenue"], p.facts.get("operating_income")
            rows.append((selected[0], p.start, p.end, _money(str(sales.value)),
                         _money(str(profit.value)) if profit else "—", q.accepted_at.date().isoformat()))
            st.link_button("Direct results · "+p.end, p.source_url, key=token+"-income-"+p.end)
        st.html(view._wrap(view._table(TRACE, ("Stock", "From", "To", "Sales", "Operating profit", "Accepted UTC"),
                                      rows)))
