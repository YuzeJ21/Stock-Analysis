"""Compare the operating margin needed for quarter and year-to-date profit parity at the forecast cutoff."""
from dataclasses import dataclass
from fractions import Fraction

from src import holdings_review as view
from src.company_operating_metrics import _same_year_interval
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_filing_impact import _percent
from src.holdings_forecast_offsets import _money
from src.reported_earnings import _adjacent_quarters

TITLE = "What operating margin would match last year’s profit?"
ISSUE = "Check the earlier sales and operating results available before this forecast. No partial year-to-date test."


@dataclass(frozen=True)
class Hurdle:
    past: Fraction
    previous_sales: Fraction
    change: Fraction
    since: str

    @property
    def required(self):
        return self.past-self.change

    def row(self, label, sales):
        repeat = sales*self.past/self.previous_sales
        return (label, _money(sales), _percent(self.past/sales) if sales > 0 else "—",
                _percent(self.required/sales) if sales > 0 else "—", _money(repeat-self.required, True))


def _income(report, entry):
    p = report.period
    sales, op = p.facts.get("revenue"), p.facts.get("operating_income")
    if (report.identity != (entry.ticker, entry.sec_cik) or p.currency != "USD" or p.form != "10-Q"
            or report.accepted_at >= _utc_timestamp(entry.saved_at)
            or not sales or sales.definition != ("us-gaap", entry.basis) or sales.value <= 0
            or entry.basis in report.conflicts or report.figures.get(entry.basis) != Fraction(str(sales.value))
            or not op or op.definition != ("us-gaap", "OperatingIncomeLoss")):
        return
    return Fraction(str(op.value))


def calculate(entry, previous, preceding):
    past = _income(previous, entry)
    if past is None or not _same_year_interval(previous.period, entry):
        return
    change, since = Fraction(), ""
    next_old, next_current = previous.period, entry
    for a, b in reversed(preceding):
        if (not _adjacent_quarters(a.period, next_old) or not _adjacent_quarters(b.period, next_current)
                or not _same_year_interval(a.period, b.period)):
            return
        next_old, next_current = a.period, b.period
    for a, b in preceding:
        old, current = _income(a, entry), _income(b, entry)
        if old is None or current is None:
            return
        change += current-old
        if change >= 0:
            since = ""
        elif not since:
            since = b.period.end
    return Hurdle(past, Fraction(previous.figures[entry.basis]), change, since)


def _show(st, entry, previous, pairs, mix, token, *, locked, actual=None):
    if not pairs:
        return
    hurdle = calculate(entry, previous, pairs)
    if not hurdle:
        st.caption(ISSUE)
        return
    with st.expander("Check the operating profit needed for this year to date", expanded=bool(hurdle.since)):
        rows = [hurdle.row("My lock" if locked else "My draft", Fraction(entry.usd)), hurdle.row("DCF mix", mix)]
        if entry.low_usd:
            rows += [hurdle.row("My low", Fraction(entry.low_usd)), hurdle.row("My high", Fraction(entry.high_usd))]
        if actual is not None:
            rows.append(hurdle.row("Filed sales", Fraction(actual.actual)))
        fields = ("Sales case", "Sales", "Quarter parity", "Year-to-date parity", "YTD gap at prior margin")
        st.html(view._wrap(view._table(TITLE, fields, rows)))
        st.text(f"Operating profit change through {pairs[-1][1].period.end} · {_money(hurdle.change, True)}\n"
                f"Profit needed this quarter to match last year to date · {_money(hurdle.required)}", width="stretch")
        if hurdle.since:
            st.caption(f"The year-to-date shortfall began in the quarter ended {hurdle.since}. "
                       "What could restore profit even if sales reach your estimate?")
        st.caption("The last column repeats the same quarter’s prior operating margin at each sales amount. "
                   "The two margin requirements match operating profit dollars for the quarter alone and "
                   "for the year through that quarter. Negative requirements can mean matching an earlier "
                   "loss. This check does not use the DCF cash margin.")
        if actual is not None:
            item = actual.report.period.facts.get("operating_income")
            if item and item.definition == ("us-gaap", "OperatingIncomeLoss"):
                profit = Fraction(str(item.value))
                st.text("Filed operating profit · "+_money(profit)+" · Quarter change "+_money(profit-hurdle.past, True)
                        +" · Year-to-date change "+_money(profit-hurdle.required, True), width="stretch")
            else:
                st.caption("The current operating result is unavailable. The original requirement remains visible.")
        for pair in pairs:
            for q in pair:
                p = q.period
                st.link_button(f"Profit · {p.end} · {_money(str(p.facts['operating_income'].value))}",
                               p.source_url, key=token+"-profit-ytd-"+p.end)
        st.link_button("Prior quarter benchmark · "+previous.period.end, previous.period.source_url,
                       key=token+"-profit-base")


def preview(st, entry, case, token, *, locked=False):
    pairs = tuple(zip(case.comparatives, case.filed, strict=True))
    _show(st, entry, case.previous, pairs, case.mix, token, locked=locked)


def reported(st, score, token):
    _show(st, score.entry, score.prior, score.preceding, score.original, token, locked=True, actual=score)
