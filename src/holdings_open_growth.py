"""Check whether similar open forecasts require different departures from prior growth."""
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from itertools import combinations

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_business_history import _scope
from src.holdings_estimate_benchmark import _pp
from src.holdings_expectations import ReportedQuarter, comparable_year_ago
from src.holdings_forecast_offsets import _money
from src.holdings_fundamentals import quarter_sources
from src.holdings_open_benchmark import Call
from src.holdings_shared_theses import ask_about_results

TITLE = "What if each company repeated its earlier sales growth?"


@dataclass(frozen=True)
class Growth:
    call: Call
    earlier: ReportedQuarter

    @property
    def dates(self):
        e = self.call.entry
        return (e.start, e.end, e.basis, self.earlier.period.duration, self.call.case.previous.period.duration)

    def amounts(self):
        entry, case = self.call.entry, self.call.case
        a = Fraction(self.earlier.figures[entry.basis])
        b = Fraction(case.previous.figures[entry.basis])
        repeat = b * b / a
        gap = abs(repeat - case.mix) - abs(repeat - Fraction(entry.usd))
        closer = "My estimate" if gap > 0 else "Model mix" if gap < 0 else "Tied"
        return (100 * (b-a) / a, 100 * (Fraction(entry.usd)-repeat) / b, 100 * (case.mix-repeat) / b,
                repeat, closer)


def pairs(groups, calls):
    """Never infer a connection from the union of two distinct links."""
    for i, group in enumerate(groups, 1):
        stamp = _utc_timestamp(group.saved_at)
        members = [link.identity for link in group.links if link.identity in calls
                   and stamp < _utc_timestamp(calls[link.identity].entry.saved_at)]
        for left, right in combinations(members, 2):
            a, b = calls[left], calls[right]
            if a.direction == b.direction != "Equal" and a.entry.basis == b.entry.basis:
                yield i, left, right


def growth(key, call, history, context):
    saves = history.get(key)
    if not saves or key in context["incomplete"] or call.case.previous.identity != key:
        return
    source = quarter_sources({key: saves[0]}, {key: saves})[key]
    previous = call.case.previous
    inventory = context["inventories"][key]
    earlier = comparable_year_ago(context["issuers"][key], previous.period, source, inventory, context["now"])
    if not earlier:
        return
    q = earlier.period
    filing = original_period_filing(inventory, q.end)
    fact = q.facts.get("revenue")
    basis = call.entry.basis
    if (not filing or filing["form"] != "10-Q" or filing["accession"] != q.accession
            or filing["source_url"] != q.source_url or _utc_timestamp(filing["accepted_at"]) != earlier.accepted_at
            or earlier.identity != key or not earlier.accepted_at < previous.accepted_at < _utc_timestamp(call.entry.saved_at)
            or not fact or fact.definition != previous.period.facts["revenue"].definition or fact.value <= 0
            or earlier.figures.get(basis) != Decimal(str(fact.value))):
        return
    return Growth(call, earlier)


def render(st, groups, calls, history, context, token):
    choices = tuple(pairs(groups, calls))
    if not choices or not st.checkbox("Do these linked forecasts require a change in sales growth?",
                                      key=_scope(token, groups, "growth")):
        return
    number, left, right = st.selectbox("Compare two forecasts on the same side of their models", choices,
                                       format_func=lambda p: f"#{p[0]} · {p[1][0]} and {p[2][0]}",
                                       key=_scope(token, groups, "pair"))
    group = groups[number-1]
    a, b = (growth(k, calls[k], history, context) for k in (left, right))
    if not a or not b or a.dates != b.dates:
        st.caption("Need two consecutive year-over-year observations on original 10-Qs with matching fiscal windows "
                   "and sales definitions. Check the saved filings for both companies.")
        return
    scope = _scope(token, group, a, b)
    observations, labels, rows = {}, {}, []
    for label, reading in (("First", a), ("Second", b)):
        call = reading.call
        name = call.entry.ticker
        rate, change, model_change, repeat, closer = reading.amounts()
        rows.append((name, view.pct(Decimal(rate.numerator)/rate.denominator), _pp(change), _pp(model_change),
                     _money(repeat), closer))
        for report in (reading.earlier, call.case.previous):
            q = report.period
            code = "ABCD"[len(observations)]
            sales = view.exact_usd(report.figures[call.entry.basis])
            labels[code] = f"{name} for the quarter ended {q.end}"
            text = f"{label} company reported sales of {sales} for {q.start} to {q.end}."
            observations[code] = report.accepted_at.date(), text, q.source_url
    headers = ("Stock", "Prior YoY", "Change my estimate needs", "Change model needs", "Repeat sales", "Closer if repeated")
    st.html(view._wrap(view._table(TITLE, headers, rows)))
    st.caption("Each change is in growth percentage points. The replay applies the last year-over-year growth rate "
               "for this fiscal quarter once more. It tests the two estimates without predicting the next result.")
    if {r[-1] for r in rows} == {"My estimate", "Model mix"}:
        st.caption("Both estimates lean the same way, but repeating growth favors your estimate in only one company.")
    st.text(f"Reviewed assumption · {group.event}", width="stretch")
    with st.expander("Trace both companies to the four original quarterly reports"):
        for code, (day, text, url) in observations.items():
            st.text(f"{code} · Accepted {day} UTC · {text}", width="stretch")
            st.link_button(f"{code} · {labels[code]}", url, key=scope+code)
    if not st.checkbox("Challenge the shared explanation on this Mac", key=scope+"-challenge"):
        return
    st.caption(f"First company · {left[0]}. Second company · {right[0]}. Only the editable explanations below "
               "and the four dated sales statements go to the on-device model when you ask. It can select one "
               "statement and a question or abstain. The arithmetic and locked forecasts stay unchanged.")
    ask_about_results(st, scope, observations, labels, "Explanation behind both forecasts",
                      "Ask this Mac about the earlier growth", "hp-open-growth-question", drafts=(group.event, ""))
