"""Separate operating cash and spending in a watchlist company's incremental cash advantage."""
from dataclasses import dataclass
from fractions import Fraction

from src import holdings_review as view
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_estimate_benchmark import _pp
from src.holdings_forecast_offsets import _money
from src.holdings_interim_growth import compare as matched
from src.holdings_scenarios import scenario_weight

OPEN = "Does the watchlist company keep more cash per additional sales dollar?"
TITLE = "Cash conversion advantage over current holdings"
WEIGHTS = "Where does the advantage come from?"
SPENDING = "Needs the spending advantage"
OPERATIONS = "Operating cash alone covers the lead"
OTHER = "No lead"
UNKNOWN = "Unmeasured"


@dataclass(frozen=True)
class Gap:
    operations: Fraction
    spending: Fraction
    sales: Fraction

    @property
    def total(self):
        return self.operations+self.spending

    @property
    def cushion(self):
        return self.total*self.sales

    @property
    def status(self):
        if self.total <= 0:
            return OTHER
        return SPENDING if self.operations <= 0 else OPERATIONS


def difference(candidate, holding):
    if min(candidate.sales, holding.sales) <= 0:
        return
    def component(case, field):
        return (getattr(case.current, field) - getattr(case.prior, field))/case.sales
    return Gap(component(candidate, "operations")-component(holding, "operations"),
               component(holding, "spending")-component(candidate, "spending"), candidate.sales)


def signature(data, reports):
    cash = tuple((item.period.duration, item.period.facts["cash_from_operations"].definition,
                  item.period.facts["capital_expenditures"].definition) for item in data)
    sales = tuple((q.period.duration, q.period.facts["revenue"].definition) for q in reports)
    return cash, sales


def render(st, key, issuer, checked, candidate, held, context, values, day, token):
    scope = _scope(token, "conversion", key, candidate, held)
    if not st.checkbox(OPEN, key=scope+"-show"):
        return
    _, source, inventory = checked
    research = dict(context, issuers={key: issuer}, snapshots={key: source}, inventories={key: inventory})
    tested = matched(key, *candidate, research)
    if not tested or tested[0].sales <= 0:
        st.caption("This comparison needs rising sales and consecutive direct 10-Qs matching both cash windows "
                   "for the watchlist company. The spending comparison is independent.")
        return
    benchmark, receipts = tested
    expected = signature(candidate, receipts)
    groups = {state: [] for state in (SPENDING, OPERATIONS, OTHER, UNKNOWN)}
    rows, pairs = [], {}
    for identity, pair in held.items():
        name = identity[0]
        result = matched(identity, *pair, context)
        if not result:
            issue = "Need complete windows"
        elif signature(pair, result[1]) != expected:
            issue = "Dates or definitions differ"
        elif result[0].sales <= 0:
            issue = "Sales did not rise"
        else:
            gap = difference(benchmark, result[0])
            pairs[name] = result
            groups[gap.status].append(name)
            rows.append((name, result[0].ratio(result[0].cash), benchmark.ratio(benchmark.cash),
                         _pp(gap.operations*100), _pp(gap.spending*100), _pp(gap.total*100), _money(gap.cushion, True)))
            continue
        groups[UNKNOWN].append(name)
        rows.append((name, *("—",)*5, issue))
    headers = ("Holding", "Held", key[0], "Operating cash gap", "Spending effect", "Net gap", "Cash vs parity")
    st.html(view._wrap(view._table(TITLE, headers, rows)))
    st.caption("Each rate divides the change in operating cash less PP&E by sales growth in dollars. "
               "The net gap is the watchlist rate minus the holding’s rate. A smaller spending increase per extra "
               "sales dollar contributes positively. Cash vs parity applies the gap to the watchlist company’s "
               "sales increase. A positive amount is the extra spending that would erase its lead at fixed cash flow.")
    if not pairs:
        return
    groups_table = [(state, ", ".join(names) or "—", scenario_weight(stock_exposure(values, names)[1]) if values else "—")
                    for state, names in groups.items()]
    st.html(view._wrap(view._table(WEIGHTS, ("Result", "Holdings", "Stock weight"), groups_table)))
    st.caption((f"Whole stock portfolio at the {day} close. " if values else "No common close for weights. ")+
               "A lead that depends on spending disappears if both companies have the same incremental spending "
               "rate. Lower spending alone cannot establish stronger operations or future returns.")
    name = st.selectbox("Trace the cash conversion gap against", tuple(pairs), key=_scope(scope, tuple(pairs)))
    with st.expander("Compare the two sales increases and their sources"):
        for ticker, (case, reports) in ((key[0], tested), (name, pairs[name])):
            a, b = case.prior, case.current
            st.text(f"{ticker} · Sales change {_money(case.sales, True)} · "
                    f"Operating cash change {_money(b.operations-a.operations, True)} · "
                    f"Spending change {_money(b.spending-a.spending, True)} · Cash left change {_money(case.cash, True)}",
                    width="stretch")
            for q in reports:
                p = q.period
                st.link_button(f"{ticker} · {p.start} to {p.end} · Sales {_money(str(p.facts['revenue'].value))}",
                               p.source_url, key=_scope(scope, ticker, p.end))
