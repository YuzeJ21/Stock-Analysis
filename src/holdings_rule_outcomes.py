"""Compare a verified linked result to the precise rule locked for that issuer and quarter."""
from dataclasses import dataclass
from decimal import Decimal

from src import holdings_expectations as forecasts, holdings_portfolio_tests as journal, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _scope
from src.holdings_open_forecasts import _example


@dataclass(frozen=True)
class Result:
    entry: forecasts.Expectation
    challenge: bool
    trigger: bool | None
    possible: str
    observed: str
    location: str


def evaluate(link, observation, entries):
    if not observation:
        return None, "No verified comparison"
    test = observation.test
    if test.subject == "operating margin":
        return None, "No matching margin rule"
    basis = "NetIncomeLoss" if test.subject == "net income" else test.revenue_basis
    matching = [r for r in entries if (r.ticker, r.sec_cik, r.start, r.end, r.basis)
                == (*link.identity, link.start, link.end, basis)]
    if len(matching) != 1:
        return None, "No matching lock"
    entry = matching[0]
    if _utc_timestamp(test.prior_accepted_at) >= _utc_timestamp(entry.saved_at):
        return None, "Baseline unavailable at forecast lock"
    possible, _ = _example(entry, test.before, test.expected_up)
    challenge = test.direction == "Same direction"
    triggered = entry.test_result(test.after)
    if challenge:
        result = {True: "Caught", False: "Missed by rule", None: "Challenge without rule"}[triggered]
    else:
        result = "Review without challenge" if triggered else "No challenge"
    location = entry.range_result(test.after) or ("At point" if test.after == Decimal(entry.usd) else "Off point")
    return Result(entry, challenge, triggered, possible, result, location), ""


def _sources(st, link, observation, result, token):
    row, test = result.entry, observation.test
    st.text(f"{link.ticker} · {row.basis} · Locked {row.saved_at} · Estimate {view.exact_usd(Decimal(row.usd))}"
            f"\n{row.range_label or 'No range'} · {row.test_label() or 'No review rule'}"
            f"\n{link.test} · {view.exact_usd(test.before)} to {view.exact_usd(test.after)}", width="stretch")
    for end, url in test.sources:
        st.link_button(f"{link.ticker} · Rule check · 10-Q ended {end}", url,
                       key=_scope(token, link.identity, end))


def render_outcomes(st, root, plan, readings, prefix, context):
    try:
        entries, _ = forecasts.expectations(root)
    except (ValueError, OSError, RecursionError):
        st.caption("Cannot verify locked estimates. The original business tests remain available.")
        return
    rows, matched, missed = [], [], []
    for link in plan.links:
        observation, _ = readings[link.ticker]
        result, issue = evaluate(link, observation, entries)
        if not result:
            rows.append((link.ticker, link.end, "—", "—", "—", issue))
            continue
        if result.challenge and result.trigger is False:
            missed.append(link.ticker)
        matched.append((link, observation, result))
        rows.append((link.ticker, link.end, result.possible, view.exact_usd(observation.test.after),
                     result.location, result.observed))
    fields = ("Holding", "End", "Possible at lock", "Reported", "Against forecast", "What happened?")
    st.html(view._wrap(view._table("Forecast review rules after the event", fields, rows)))
    st.caption(f"{len(matched)} of {len(rows)} tests matched locked forecasts. The earlier possibility is "
               "reconstructed from the two locks and currently checked filings. A miss requires an actual "
               "challenge and an existing rule that did not trigger. A review can serve another purpose.")
    if missed:
        st.text(f"Challenge missed by a rule · {', '.join(missed)}\n"
                "Would a different threshold have caught it without changing the business question?", width="stretch")
    if matched:
        from src.holdings_shared_confidence import render as show_confidence
        verified = [(link, obs, result) for link, obs, result in matched
                    if not (prior := readings[link.ticker][1]) or prior.evidence == obs.evidence]
        show_confidence(st, plan, [r.entry for _, _, r in verified], prefix,
                        reported=[obs.test.after for _, obs, _ in verified])
        with st.expander("Inspect the locked rules and reported amounts"):
            for link, observation, result in matched:
                _sources(st, link, observation, result, prefix+"-actual")
        from src.holdings_paired_misses import render as compare_misses
        return compare_misses(st, plan, verified, context, prefix)


def recall_outcome(st, plan, link, lesson, entries, basis, context, token):
    observation = journal.observe(plan, link, **context)
    if not observation or observation.evidence != lesson.evidence:
        st.caption("The reviewed result changed or is unavailable. The rule outcome is withheld.")
        return
    result, _ = evaluate(link, observation, entries)
    if not result or result.entry.basis != basis:
        return
    st.text(f"Earlier review rule · {result.observed} · {result.location}", width="stretch")
    _sources(st, link, observation, result, token+"-actual")
    if result.challenge and result.trigger is not True:
        st.caption("Which reported amount should prompt review this time? Check the new threshold before locking.")
