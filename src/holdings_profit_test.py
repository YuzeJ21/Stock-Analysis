"""Test a sales beat against operating income without treating a DCF cash margin as operating margin."""
from dataclasses import dataclass
from fractions import Fraction

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_estimate_benchmark import _amount, _pp
from src.holdings_filing_impact import _percent
from src.holdings_forecast_offsets import _money
from src.holdings_scenarios import scenario_weight

TITLE = "Did operating profit support the sales result?"
EXPOSURE = "Which holdings had conflicting sales and profit signals?"
DETAIL = "Operating profit at last year’s margin"
ASK = "Challenge my explanation with the two operating results"
BUTTON = "Ask this Mac about operating performance"
WEAK = "Sales above both · Profit below both"
STRONG = "Sales below both · Profit above both"
STATES = (WEAK, STRONG, "Other measured", "Unmeasured")


@dataclass(frozen=True)
class Profit:
    previous: Fraction
    sales: Fraction
    before: Fraction
    actual: Fraction
    mine: Fraction
    model: Fraction

    @property
    def prior_margin(self):
        return self.before/self.previous

    @property
    def margin_effect(self):
        return self.actual - self.sales*self.prior_margin

    def gap(self, reference):
        return self.actual - reference*self.prior_margin

    def bridge(self, reference):
        expected = reference*self.prior_margin
        sales_effect = (self.sales-reference)*self.prior_margin
        return expected, sales_effect, self.margin_effect, self.actual-expected, expected/self.sales

    @property
    def signal(self):
        gaps = self.gap(self.mine), self.gap(self.model)
        if self.sales > max(self.mine, self.model) and max(gaps) < 0:
            return WEAK
        if self.sales < min(self.mine, self.model) and min(gaps) > 0:
            return STRONG
        return "Other measured"


def measure(score):
    amounts = []
    for report, sales in ((score.prior, score.previous), (score.report, score.actual)):
        facts = report.period.facts
        income, revenue = facts.get("operating_income"), facts.get("revenue")
        if (report.identity != (score.entry.ticker, score.entry.sec_cik) or report.period.currency != "USD"
                or not income or income.definition != ("us-gaap", "OperatingIncomeLoss")
                or not revenue or revenue.definition != ("us-gaap", score.entry.basis)
                or sales <= 0 or Fraction(str(revenue.value)) != sales):
            return
        amounts.append(Fraction(str(income.value)))
    return Profit(Fraction(score.previous), Fraction(score.actual), *amounts, Fraction(score.entry.usd), score.original)


def overview(st, filed, sets, values):
    cases, rows = {}, []
    for key, item in filed.items():
        case = measure(item.result)
        if case:
            cases[key] = case
            rows.append((key[0], _money(case.actual), _money(case.actual-case.before, True),
                         _pp(100*case.margin_effect/case.sales), _money(case.gap(case.mine), True),
                         _money(case.gap(case.model), True)))
        else:
            rows.append((key[0], *("—",)*5))
    if not cases:
        st.caption("Check for sales above zero and a comparable operating income or loss on both original 10-Qs.")
        return cases
    fields = ("Stock", "Operating profit", "YoY change", "Margin change", "Gap vs my sales", "Gap vs DCF sales")
    st.html(view._wrap(view._table(TITLE, fields, rows)))
    st.caption("Both profit benchmarks multiply the sales forecast by the operating margin from the same quarter "
               "last year. They are hypothetical. The DCF cash flow margin stays separate. A negative starting "
               "margin means higher sales imply a larger loss at unchanged margin.")

    def describe(names):
        if not names:
            return "—"
        return ", ".join(sorted(names))+(" · "+scenario_weight(stock_exposure(values, names)[1]) if values else "")

    exposure = []
    for scope, members in sets.items():
        groups = {state: [] for state in STATES}
        for key, stamp in members.items():
            available = key in cases and (not stamp or stamp < _utc_timestamp(filed[key].entry.saved_at))
            groups[cases[key].signal if available else "Unmeasured"].append(key[0])
        exposure.append((scope, *(describe(groups[state]) for state in STATES)))
    st.html(view._wrap(view._table(EXPOSURE, ("Scope", *STATES), exposure)))
    st.caption("Both comparisons must be strict. Mixed results and ties stay in Other measured. Weights use "
               "all stocks. Missing or disputed operating inputs leave the verified sales result available.")
    return cases


def detail(st, score, case, token):
    if case is None:
        st.caption("No comparable operating profit pair for this holding. Check both original quarterly filings.")
        return
    entry = score.entry
    with st.expander("Reconcile sales and operating profit", expanded=case.signal in (WEAK, STRONG)):
        rows = []
        for label, reference in (("My sales", case.mine), ("DCF mix", case.model), ("Prior year", case.previous)):
            profit, sales, margin, gap, required = case.bridge(reference)
            rows.append((label, _money(profit), _money(sales, True), _money(margin, True),
                         _money(gap, True), _percent(required)))
        fields = ("Reference", "Profit benchmark", "Sales effect", "Margin effect", "Net gap", "Margin to match")
        st.html(view._wrap(view._table(DETAIL, fields, rows)))
        st.caption("The sales effect holds last year’s margin fixed. The margin effect uses reported sales. "
                   "Together they explain the difference from each benchmark before rounding. Margin to match "
                   "is the margin needed at reported sales to reach that benchmark.")
        observations, labels = {}, {}
        for code, q, amount, profit in (("A", score.prior, case.previous, case.before),
                                        ("B", score.report, case.sales, case.actual)):
            end = q.period.end
            text = (f"For the quarter ended {end}, reported revenue was {view.exact_usd(_amount(amount))} "
                    f"and operating income was {view.exact_usd(_amount(profit))}.")
            observations[code] = (q.accepted_at.date(), text, q.period.source_url)
            labels[code] = "the quarter ended "+end
            st.text(f"{code} · {text} Operating margin {_percent(profit/amount)}.", width="stretch")
            st.link_button("Operating results · "+end, q.period.source_url, key=token+"-profit-"+code)
        if not st.checkbox(ASK, key=token+"-profit-ask"):
            return
        st.caption("When you ask, only the two editable explanations and dated sales and operating income "
                   "statements go to the on-device model. It may select a question or abstain. It cannot change "
                   "the calculations or your locked explanations.")
        from src.holdings_shared_theses import ask_about_results
        ask_about_results(st, _scope(token, score, case), observations, labels, "Explanation for the operating result",
                          BUTTON, "hp-profit-question", drafts=(entry.reason, entry.alternative))
