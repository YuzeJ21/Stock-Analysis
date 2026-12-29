"""Follow a locked quarter through later direct filings at each quarter's own year-ago margin."""
from dataclasses import dataclass
from fractions import Fraction

from src import holdings_review as view
from src.company_operating_metrics import _same_year_interval
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_estimate_benchmark import _pp
from src.holdings_expectations import ReportedQuarter
from src.holdings_filing_impact import _percent
from src.holdings_forecast_offsets import _money
from src.reported_earnings import _adjacent_quarters

OPEN = "Did later quarters offset the operating margin change?"
TITLE = "Profit changes since the locked quarter"
STOP = "Stopped at the first missing, disputed or incompatible operating comparison."


@dataclass(frozen=True)
class Change:
    prior: ReportedQuarter
    current: ReportedQuarter
    base: Fraction
    sales: Fraction
    earlier: Fraction
    income: Fraction

    @property
    def sales_effect(self):
        return (self.sales-self.base)*self.earlier/self.base

    @property
    def margin_effect(self):
        return self.income-self.earlier-self.sales_effect


def series(score):
    key, basis = score.report.identity, score.entry.basis
    opening = (score.prior, score.report)
    if (key != (score.entry.ticker, score.entry.sec_cik) or not score.report.matches(score.entry)
            or not score.prior.accepted_at < _utc_timestamp(score.saved) < _utc_timestamp(score.entry.saved_at)
            < score.report.accepted_at):
        return
    previous = None
    for a, b in (opening, *score.following):
        if (not _same_year_interval(a.period, b.period) or a.accepted_at >= _utc_timestamp(score.saved)
                or previous and any(not _adjacent_quarters(x.period, y.period) or x.accepted_at >= y.accepted_at
                                    for x, y in zip(previous, (a, b), strict=True))):
            return
        facts = []
        for q in (a, b):
            sales = q.period.facts.get("revenue")
            income = q.period.facts.get("operating_income")
            if (q.identity != key or q.period.form != "10-Q" or q.period.currency != "USD"
                    or not sales or sales.definition != ("us-gaap", basis) or sales.value <= 0
                    or basis in q.conflicts or q.figures.get(basis) != Fraction(str(sales.value))
                    or not income or income.definition != ("us-gaap", "OperatingIncomeLoss")):
                return
            facts.append((Fraction(str(sales.value)), Fraction(str(income.value))))
        (base, earlier), (actual, profit) = facts
        if not previous and (base != score.previous or actual != score.actual):
            return
        yield Change(a, b, base, actual, earlier, profit)
        previous = a, b


def verdict(first, last, total):
    if not first:
        return "The opening quarter matched its prior operating margin."
    if first < 0:
        if total >= 0:
            return "Later margin effects offset the original shortfall."
        if last >= 0:
            return "The latest margin matched or beat its prior year. A cumulative shortfall remains."
        return "The latest margin remains below its prior year. The cumulative effect is negative."
    if total <= 0:
        return "Later margin effects erased the original gain."
    if last <= 0:
        return "The latest margin is flat or down year over year. A cumulative gain remains."
    return "The latest margin remains above its prior year. The cumulative effect is positive."


def render(st, score, token):
    if not score.following or not st.checkbox(OPEN, key=token+"-profit-follow"):
        return
    changes = tuple(series(score))
    if len(changes) < 2:
        st.caption(STOP)
        return
    rows, total = [], Fraction()
    for item in changes:
        total += item.margin_effect
        rows.append((item.current.period.end, _percent(item.sales/item.base-1),
                     _pp(100*item.margin_effect/item.sales), _money(item.sales_effect, True),
                     _money(item.margin_effect, True), _money(item.income-item.earlier, True), _money(total, True)))
    fields = ("End", "Sales YoY", "Margin Δ", "Sales effect", "Margin effect", "Profit Δ", "Running margin effect")
    st.html(view._wrap(view._table(TITLE, fields, rows)))
    st.text(f"{score.entry.ticker} · Through {changes[-1].current.period.end} · "+
            verdict(changes[0].margin_effect, changes[-1].margin_effect, total), width="stretch")
    if len(changes) < 1+len(score.following):
        st.caption(STOP)
    st.caption("Each row compares with the same quarter one year earlier. The sales effect uses that earlier "
               "margin. The margin effect uses reported sales. Only the dollar margin effects accumulate. "
               "This historical check uses direct 10-Qs in the same model year and never estimates a fourth "
               "quarter or changes the locked score.")
    with st.expander("Check the operating figures quarter by quarter"):
        for item in changes:
            for report, amount, income in ((item.prior, item.base, item.earlier),
                                           (item.current, item.sales, item.income)):
                end = report.period.end
                st.text(f"{end} · Sales {_money(amount)} · Operating profit {_money(income)} · "
                        f"Margin {_percent(income/amount)}", width="stretch")
                st.link_button("Check operating result · "+end, report.period.source_url, key=token+"-follow-"+end)
