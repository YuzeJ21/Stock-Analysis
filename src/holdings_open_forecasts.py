"""Find open shared business tests that could pass through locked dollar review rules."""
from decimal import Decimal

from src import holdings_expectations as forecasts, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holding_disclosures import original_period_filing
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure
from src.holdings_dashboard import FILING_MAX_AGE
from src.holdings_post_earnings import _checked_inventory
from src.holdings_portfolio_tests import matches_prediction
from src.holdings_scenarios import scenario_weight
from src.holdings_thesis_filings import _SALES


def _example(entry, baseline, rising):
    """The most extreme unflagged endpoint witnesses any possible miss, including threshold equality."""
    low = Decimal(entry.low_usd or entry.usd)
    high = Decimal(entry.high_usd or entry.usd)

    def meets():
        return low <= high and (high > baseline if rising else low < baseline)

    if not meets():
        return ("Outside range" if entry.low_usd else "Point outside"), None
    if entry.review_when == "Above":
        high = min(high, Decimal(entry.review_usd))
    elif entry.review_when == "Below":
        low = max(low, Decimal(entry.review_usd))
    if not meets():
        return "Rule catches test", None
    return ("Rule can miss" if entry.review_when else "No review rule"), high if rising else low


def _match(plan, link, entries, context, *, include_closed=False):
    key, now = link.identity, context["now"]
    if not include_closed and link.end <= now.date().isoformat():
        return None, "Quarter closed"
    if link.test.startswith("Operating margin"):
        return None, "No matching margin rule"
    revenue = link.test.startswith("Revenue")
    matches = [e for e in entries if (e.ticker, e.sec_cik) == key and e.start == link.start and e.end == link.end
               and (e.basis in _SALES if revenue else e.basis == "NetIncomeLoss") and _utc_timestamp(e.saved_at) <= now]
    if len(matches) != 1:
        return None, "No matching lock"
    entry = matches[0]
    if not matches_prediction(plan, key, entry.basis):
        return None, "Prediction uses a different sales definition"
    issuer = context["issuers"].get(key)
    if not issuer or key in context["incomplete"]:
        return None, "Check filing history"
    checked = _checked_inventory(issuer, context["inventories"].get(key), context["checks"].get(key, {}),
                                 context["coverage"].get(key), now)
    if not checked or now - _utc_timestamp(checked["observed_at"]) > FILING_MAX_AGE:
        return None, "Refresh filing check"
    saved = context["snapshots"].get(key)
    if link.test.endswith("YoY."):
        prior = forecasts.prior_year_estimate_basis(issuer, [entry], saved, checked, now)
    else:
        prior = forecasts.prior_quarter_estimate_basis(issuer, entry, saved, checked, now)
    anchor = original_period_filing(checked, prior.period.end) if prior else None
    if (not anchor or anchor["form"] != "10-Q" or anchor["accession"] != prior.period.accession
            or _utc_timestamp(anchor["accepted_at"]) != prior.accepted_at
            or prior.accepted_at >= _utc_timestamp(plan.saved_at) or entry.basis not in prior.figures):
        return None, "Need a 10-Q before both locks"
    return (entry, prior), ""


def render_shared_forecasts(st, root, profile, upcoming, context, values):
    token = _scope("open-tests", profile.revision, tuple(upcoming))
    if not st.checkbox("Could my forecast rules miss a shared risk?", key=token):
        return
    try:
        entries, _ = forecasts.expectations(root)
    except (ValueError, OSError, RecursionError):
        st.caption("Cannot verify locked estimates. Open the original tests in Business review.")
        return
    ref = st.selectbox("Shared event before quarter end", list(reversed(upcoming)), key=token+"-event",
                       format_func=lambda k: f"{upcoming[k].event} · Saved {upcoming[k].saved_at[:10]}")
    plan = upcoming[ref]
    st.text(f"{plan.question}\nSaved {plan.saved_at} · Review {plan.review_by} ET", width="stretch")
    rows, examples, missing, sources = [], set(), set(), []
    for link in plan.links:
        evidence, issue = _match(plan, link, entries, context)
        first = link.ticker, link.end, link.test
        if not evidence:
            rows.append((*first, "—", "—", "—", issue, "—"))
            if link.end > context["now"].date().isoformat():
                missing.add(link.ticker)
            continue
        entry, prior = evidence
        baseline = prior.figures[entry.basis]
        status, example = _example(entry, baseline, " rises " in link.test)
        if example is not None:
            examples.add(link.ticker)
        terms = f"{entry.review_when} {view.exact_usd(Decimal(entry.review_usd))}" if entry.review_when else "Off"
        rows.append((*first, view.exact_usd(baseline), entry.range_label or view.exact_usd(Decimal(entry.usd)),
                     terms, status, view.exact_usd(example) if example is not None else "—"))
        sources.append((link, entry, prior))
    fields = ("Holding", "Quarter end", "Direction to test", "10-Q basis", "Range or point", "Review if",
              "Within my forecast", "Unflagged example")
    st.html(view._wrap(view._table("Shared risks before quarter end", fields, rows)))

    def exposure(names):
        weight = f" · {scenario_weight(stock_exposure(values, names)[1])} of all stocks" if values else ""
        return (", ".join(sorted(names)) or "None") + weight

    st.text(f"Test possible without review · {exposure(examples)}\nOpen but unverified · {exposure(missing)}",
            width="stretch")
    st.caption("Each example is one possible amount within your own range or the point if no range was saved. "
               "It meets the original direction and leaves the review rule off. Equality at the rule does not "
               "trigger review. These examples do not predict joint outcomes or establish a common cause.")
    if sources:
        from src.holdings_shared_confidence import render as show_confidence
        show_confidence(st, plan, [entry for _, entry, _ in sources], _scope(token, ref))
        with st.expander("Check the earlier filings and my reasoning"):
            for link, entry, prior in sources:
                st.text(f"{link.ticker} · {link.role} · {entry.basis} · Locked {entry.saved_at}\n"
                        f"{entry.start} to {entry.end} · {view.exact_usd(Decimal(entry.usd))}", width="stretch")
                if entry.reason:
                    st.text(f"My assumption · {entry.reason}", width="stretch")
                if entry.alternative:
                    st.text(f"Alternative · {entry.alternative}", width="stretch")
                st.link_button(f"{link.ticker} · 10-Q ended {prior.period.end} · Accepted {prior.accepted_at.date()}",
                               prior.period.source_url, key=_scope(token, ref, link.identity))
    st.button("Open this portfolio test", key=_scope(token, ref), on_click=st.session_state.update,
              args=({"hp-section": "Business review", "hp-portfolio-focus": (profile.revision, ref, None)},))
