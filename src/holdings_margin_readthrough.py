"""Use the earlier filing's year-over-year margin movement as a scenario for its peer."""
from dataclasses import dataclass
from fractions import Fraction

from src import holdings_expectations as forecasts, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_estimate_benchmark import _amount, _pp
from src.holdings_forecast_offsets import _money
from src.holdings_margin_outcomes import _filed, matching
from src.holdings_staggered_results import waiting_inventory
from src.holdings_thesis_filings import measure_pair

OPEN = "What if the second company had the same change in operating margin?"
TITLE = "Second company at the first company’s margin change"
REPLAY = "Which margin scenario came closer to filed operating profit?"
HOLD = "Check the order of filings, both year-ago margins and the second company’s sales lock."


@dataclass(frozen=True)
class Case:
    first: int
    opening: tuple
    later: tuple | None
    priors: tuple
    lock: forecasts.Expectation
    base: Fraction
    change: Fraction


def _prior(link, pair, period, context, recorded):
    key = link.identity
    inventory = context["inventories"][key]
    prior = forecasts.comparable_year_ago(context["issuers"][key], period, context["snapshots"].get(key),
                                          inventory, context["now"])
    anchor = original_period_filing(inventory, prior.period.end) if prior else None
    if (not anchor or anchor["form"] != "10-Q" or anchor["accession"] != prior.period.accession
            or _utc_timestamp(anchor["accepted_at"]) != prior.accepted_at or prior.accepted_at >= recorded
            or prior.identity != key or prior.period.currency != "USD" or pair.basis in prior.conflicts
            or "operating_income" in prior.conflicts):
        return
    values = measure_pair("operating margin", prior, prior)
    if not values or values[0] != pair.basis:
        return
    return prior, Fraction(str(prior.period.facts["operating_income"].value))/Fraction(prior.figures[pair.basis])


def compare(plan, results, entries, context):
    if (len(plan.links) != 2 or not all(link.test in ("Operating margin falls YoY.", "Operating margin rises YoY.")
                                       for link in plan.links) or plan.predictions[0].basis != plan.predictions[1].basis):
        return
    reported = [_filed(link, pair, result, context)
                for link, pair, result in zip(plan.links, plan.predictions, results, strict=True)]
    if not any(reported):
        return
    i = min((k for k in (0, 1) if reported[k]), key=lambda k: reported[k][0].accepted_at)
    j = 1-i
    early = reported[i][0]
    second = plan.links[j]
    lock = matching(second, plan.predictions[j], entries, context["now"])
    recorded = _utc_timestamp(plan.saved_at)
    if not lock or max(recorded, _utc_timestamp(lock.saved_at)) >= early.accepted_at:
        return
    if results[j]:
        if not reported[j] or reported[j][0].accepted_at <= early.accepted_at:
            return
    else:
        waiting = waiting_inventory(second, context)
        if not waiting or _utc_timestamp(waiting["observed_at"]) <= early.accepted_at:
            return
    first_base = _prior(plan.links[i], plan.predictions[i], early.period, context, recorded)
    second_base = _prior(second, plan.predictions[j], lock, context, min(recorded, _utc_timestamp(lock.saved_at)))
    if not first_base or not second_base or first_base[0].period.duration != second_base[0].period.duration:
        return
    change = reported[i][2]/reported[i][1]-first_base[1]
    return Case(i, reported[i], reported[j], (first_base[0], second_base[0]), lock, second_base[1], change)


def render(st, root, plan, results, context, prefix):
    from src.holdings_paired_explanations import joint
    if (not all(link.test.startswith("Operating margin ") and link.test.endswith(" YoY.") for link in plan.links)
            or not st.checkbox(OPEN, key=prefix+"-equal-margin")):
        return
    try:
        entries, _ = forecasts.expectations(root)
    except (OSError, ValueError, RecursionError):
        st.caption("The private sales forecasts could not be verified.")
        return
    case = compare(plan, results, entries, context)
    if not case:
        st.caption(HOLD)
        return
    i, j = case.first, 1-case.first
    first, second = plan.links[i], plan.links[j]
    pair, lock = plan.predictions[j], case.lock
    first_fit = plan.predictions[i].assess(first, results[i].test)[1]
    st.text(f"{first.ticker} · First report accepted {case.opening[0].accepted_at.isoformat()} · "
            f"Margin change {_pp(100*case.change)} · {first_fit}\n"
            f"{second.ticker} · Sales locked {lock.saved_at} · {_money(lock.usd)} · {lock.basis}",
            width="stretch")
    rows, replay = [], []
    for label, margin in (("Flat YoY", case.base), ("Same change", case.base+case.change)):
        fit = pair.fit(100*margin, 100*margin)
        challenge = margin > case.base if "rises" in second.test else margin < case.base
        projected = Fraction(lock.usd)*margin
        rows.append((label, view.pct(_amount(100*margin), signed=False), _money(projected),
                     "Yes" if challenge else "No", fit, joint((first_fit, fit))))
        if case.later:
            _, sales, income = case.later
            replay.append((label, _money((sales-Fraction(lock.usd))*margin, True), _money(income-sales*margin, True),
                           _money(income-projected, True), _money(abs(income-projected))))
    fields = ("Scenario", "Margin", "Profit at lock", "Challenge?", "Second fit", "Across both")
    st.html(view._wrap(view._table(TITLE, fields, rows)))
    st.caption("Each scenario starts from the second company’s own year-ago margin. The same change applies "
               "the first company’s percentage-point movement. This cannot establish a shared cause. "
               "Range and challenge tests use unrounded margins.")
    if case.later:
        report, sales, income = case.later
        st.text(f"{second.ticker} · Later filing accepted {report.accepted_at.isoformat()} · "
                f"Sales {_money(sales)} · Operating profit {_money(income)} · "
                f"Margin change {_pp(100*(income/sales-case.base))}", width="stretch")
        fields = ("Replay", "Sales effect", "Margin effect", "Total gap", "Absolute gap")
        st.html(view._wrap(view._table(REPLAY, fields, replay)))
        st.caption("Replay uses the earlier filing and the sales lock. Sales effect holds each scenario margin "
                   "fixed. Margin effect uses reported sales. These scenarios were never recorded as forecasts.")
    else:
        amount = context["inventories"][second.identity]["observed_at"]
        st.caption(f"{second.ticker} · No filing found as of {amount}. These are hypothetical outcomes.")
    challenge = "rises" in second.test and case.change > 0 or "falls" in second.test and case.change < 0
    if challenge:
        status = {None: "No sales rule", False: "Sales rule quiet", True: "Sales rule triggered"}
        outcome = lock.test_result(case.later[1] if case.later else Fraction(lock.usd))
        basis = "reported" if case.later else "locked"
        st.text(f"Same change would challenge {second.ticker}. {status[outcome]} at {basis} sales. "
                "A sales rule alone cannot test the margin.", width="stretch")
    with st.expander("Verify the order and both original margin baselines"):
        sources = (*case.priors, case.opening[0]) + ((case.later[0],) if case.later else ())
        for report in sources:
            name = report.identity[0]
            st.link_button(f"{name} · 10-Q · {report.period.end} · Accepted {report.accepted_at.isoformat()}",
                           report.period.source_url, key=prefix+"-margin-"+name+report.period.end)
