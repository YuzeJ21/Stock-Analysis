"""What must still happen after a proposed sales quarter, even on a first forecast."""
from dataclasses import dataclass
from fractions import Fraction
from math import ceil

from src import holdings_review as view
from src.holdings_draft_benchmark import closer
from src.holdings_filing_impact import _percent
from src.holdings_forecast_offsets import _money
from src.holdings_guidance_edge import Band, winning

TITLE = "What would my draft require for the rest of the year?"


@dataclass(frozen=True)
class Plan:
    target: Fraction
    growth: Fraction
    filed: Fraction
    remaining_base: Fraction

    @property
    def hurdle(self):
        """Quarterly sales needed to avoid faster growth than the annual model after this quarter."""
        return self.target - self.filed - (1+self.growth)*self.remaining_base

    def quiet_miss(self, draft):
        if self.remaining_base <= 0 or not draft.review_when:
            return None
        return Band(0, ceil(self.hurdle*100)-1).quiet(draft)

    def requirement(self, amount):
        left = self.target-self.filed-amount
        if left < 0:
            return "Above target by "+_money(-left), "—"
        return _money(left), _percent(left/self.remaining_base-1) if self.remaining_base > 0 else "—"


def plan(case, basis):
    def total(quarters):
        return sum((Fraction(q.figures[basis]) for q in quarters), Fraction())

    target = Fraction(case.target)
    return Plan(target, target/case.annual_base-1, total(case.filed),
                case.annual_base - total((*case.comparatives, case.previous)))


def render(st, draft, case, guidance, token):
    path = plan(case, draft.basis)
    point = Fraction(draft.usd)
    cases = [("My draft", point), ("DCF mix", case.mix),
             ("Repeat last year", Fraction(case.previous.figures[draft.basis]))]
    if draft.low_usd:
        cases += [("My low", Fraction(draft.low_usd)), ("My high", Fraction(draft.high_usd))]
    if guidance:
        cases.append(("Guidance low" if Fraction(guidance.low) != Fraction(guidance.high) else "Guidance",
                      Fraction(guidance.low)))
        if Fraction(guidance.low) != Fraction(guidance.high):
            cases.append(("Guidance high", Fraction(guidance.high)))
    rows = []
    for label, amount in cases:
        rule = {True: "Review", False: "Quiet", None: "No rule"}[draft.test_result(amount)]
        temporary, lasting = "—", "—"
        if case.first_share and path.target+amount-case.mix > 0:
            effect = (amount-case.mix)/path.target
            temporary, lasting = _percent(effect*case.first_share), _percent(effect)
        rows.append((label, _money(amount), *path.requirement(amount), rule, temporary, lasting))
    columns = ("Case", "Sales", "Still needed", "Remaining YoY", "Rule", "Year one only · EV", "Lasting · EV")
    st.html(view._wrap(view._table(TITLE, columns, rows)))
    st.caption(f"DCF saved {case.saved} · Annual sales target {_money(path.target)} ({_percent(path.growth)}) · "
               f"Already filed {_money(path.filed)}. Remaining growth uses the same part of last year after "
               "this quarter. Sales above the target cannot be offset by negative remaining sales.")
    if path.remaining_base > 0:
        threshold = Fraction(max(0, ceil(path.hurdle*100)), 100)
        st.text("Minimum quarterly sales to avoid faster remaining growth than the annual plan · "+_money(threshold),
                width="stretch")
        gap = path.quiet_miss(draft)
        if gap:
            st.text("Sales requiring faster growth without triggering your rule · "+gap.description, width="stretch")
        else:
            st.caption("No proposed review rule. The minimum uses whole cents.")
    else:
        st.caption("No positive prior sales base remains after this quarter. Only dollar requirements are available.")
    if guidance:
        band = winning(point, case.mix, guidance.low, guidance.high)
        st.text("Sales where the draft beats the DCF and every guidance value · "+band.description, width="stretch")
    elif not case.prior:
        st.text("Sales where the draft beats the DCF · "+closer(point, case.mix), width="stretch")
    st.caption("Thresholds use whole cents. The valuation columns separately replace the model mix with each "
               "sales case and hold other sales in year one fixed. The lasting case carries the same proportional "
               "change into later cash flows and terminal value. Both hold margins and discount rates constant.")
    if not case.first_share:
        st.caption("Check positive modeled cash flows before comparing enterprise values.")
    with st.expander("Trace the remaining sales requirement"):
        st.text("Sales after the comparable quarter last year · "+_money(path.remaining_base), width="stretch")
        st.link_button("Sales base · 10-K ending "+case.filing["period_end"], case.filing["source_url"],
                       key=token+"-plan-base")
        for q in (*case.comparatives, case.previous, *case.filed):
            st.link_button("Sales · 10-Q ending "+q.period.end, q.period.source_url, key=token+"-plan-"+q.period.end)
