"""Translate operating margin assumptions into dollar scenarios without scoring a margin with sales."""
from fractions import Fraction

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_expectations import _direct_quarter
from src.holdings_forecast_offsets import _money
from src.holdings_prediction_alignment import _stamp
from src.holdings_thesis_filings import measure_pair

TITLE = "Operating profit implied by sales and margin assumptions"
BRIDGE = "Operating profit versus each margin midpoint at locked sales"


def matching(link, pair, entries, now):
    rows = [r for r in entries if (r.ticker, r.sec_cik, r.start, r.end, r.basis)
            == (*link.identity, link.start, link.end, pair.basis) and _utc_timestamp(r.saved_at) <= now]
    if len(rows) == 1 and Fraction(rows[0].usd) > 0:
        return rows[0]


def limits(sales, margins):
    sales = tuple(map(Fraction, sales))
    if min(sales) <= 0:
        raise ValueError("Positive sales required for a margin comparison.")
    values = [s*Fraction(m)/100 for s in sales for m in margins]
    return min(values), max(values)


def _interval(sales, margins):
    low, high = limits(sales, margins)
    return f"{_money(low)} to {_money(high)}"


def effects(locked, sales, income, margins):
    midpoint = sum(map(Fraction, margins))/200
    expected = locked*midpoint
    sales_effect = (sales-locked)*midpoint
    return expected, sales_effect, income-sales*midpoint, income-expected


def _filed(link, pair, result, context):
    if not result or result.test.subject != "operating margin" or result.test.revenue_basis != pair.basis:
        return
    key = link.identity
    if key in context["incomplete"] or key not in context["snapshots"]:
        return
    report, _ = _direct_quarter(context["issuers"][key], context["snapshots"][key],
                                context["inventories"].get(key), context["now"], link.end)
    if (not report or report.identity != key or report.period.start != link.start
            or (report.period.end, report.period.source_url) != result.test.sources[-1]
            or report.period.end != link.end or report.period.form != "10-Q" or report.period.currency != "USD"
            or pair.basis in report.conflicts or "operating_income" in report.conflicts
            or measure_pair("operating margin", report, report) != (pair.basis, result.test.after, result.test.after)):
        return
    return report, Fraction(report.figures[pair.basis]), Fraction(str(report.period.facts["operating_income"].value))


def render(st, plan, readings, locks, firsts, context, prefix):
    rows, movements = [], []
    for link, pair in zip(plan.links, plan.predictions, strict=True):
        if not link.test.startswith("Operating margin "):
            continue
        name = link.ticker
        lock = matching(link, pair, locks, context["now"])
        if not lock:
            st.caption(f"{name} · Need one positive sales lock on the same quarter and revenue definition "
                       "to translate the margin predictions into operating profit.")
            continue
        first = matching(link, pair, firsts, context["now"])
        original, alternative = pair.values[:2], pair.values[2:]
        st.text(f"{name} · {link.start} to {link.end} · {pair.basis} · Margin ranges saved {plan.saved_at}\n"
                f"Sales locked {_stamp(lock, plan)}", width="stretch")
        if first and _utc_timestamp(first.saved_at) < _utc_timestamp(lock.saved_at):
            st.text(f"{name} · First estimate {_stamp(first, plan)}", width="stretch")
            rows.append((name, "First sales estimate", _money(first.usd),
                         _interval((first.usd,), original), _interval((first.usd,), alternative)))
        rows.append((name, "Sales lock", _money(lock.usd), _interval((lock.usd,), original),
                     _interval((lock.usd,), alternative)))
        if lock.low_usd:
            low, high = Fraction(lock.low_usd), Fraction(lock.high_usd)
            if low > 0:
                rows.append((name, "Sales range", f"{_money(low)} to {_money(high)}",
                             _interval((low, high), original), _interval((low, high), alternative)))
            else:
                st.caption(f"{name} · Full interval withheld because the sales range includes nonpositive values.")
        result = readings[name][0]
        filed = _filed(link, pair, result, context)
        if not filed:
            st.caption(f"{name} · Reported profit comparison awaits a verified 10-Q on the same sales definition.")
            continue
        report, sales, income = filed
        rows.append((name, "Reported sales", _money(sales), _interval((sales,), original), _interval((sales,), alternative)))
        st.text(f"{name} · Reported operating profit {_money(income)} · Accepted {report.accepted_at.isoformat()}",
                width="stretch")
        st.link_button(f"{name} · Verify operating profit · {link.end}", report.period.source_url,
                       key=prefix+"-profit-"+link.sec_cik)
        for label, band in (("Original", original), ("Alternative", alternative)):
            expected, sales_effect, margin_effect, total = effects(Fraction(lock.usd), sales, income, band)
            movements.append((name, label, _money(expected), _money(sales_effect, True),
                              _money(margin_effect, True), _money(total, True)))
    if rows:
        columns = ("Company", "Sales input", "Sales", "Original profit range", "Alternative profit range")
        st.html(view._wrap(view._table(TITLE, columns, rows)))
        st.caption("Each range multiplies sales by the saved margins. The sales interval uses all four endpoint "
                   "combinations, including losses. Retrospective means the ranges were saved with or after the "
                   "estimate. Sales by themselves cannot establish a margin or explain its cause.")
    if movements:
        columns = ("Company", "Case", "At lock", "Sales effect", "Margin effect", "Total gap")
        st.html(view._wrap(view._table(BRIDGE, columns, movements)))
        st.caption("Use the midpoint of each margin range as a fixed reference. Apply the sales difference at "
                   "that margin, then the margin difference at reported sales. The two effects add to reported "
                   "operating profit minus the reference before rounding. Only the actual margin tests the range.")
