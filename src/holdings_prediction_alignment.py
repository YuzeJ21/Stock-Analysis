"""Compare owner-authored forecast amounts with a separately dated investigation."""
from decimal import Decimal

from src import holdings_expectations as estimates, holdings_first_estimates as initial
from src import holdings_portfolio_tests as journal, holdings_review as view
from src.company_sec_online_preview import _utc_timestamp


def _same(link, pair, entry):
    return (not link.test.startswith("Operating margin ") and
            (*link.identity, link.start, link.end, pair.basis) ==
            (entry.ticker, entry.sec_cik, entry.start, entry.end, entry.basis))


def _matching(plans, entry):
    for ref, plan in plans.items():
        if not isinstance(plan, journal.RangeInvestigation):
            continue
        for link, pair in zip(plan.links, plan.predictions, strict=True):
            if _same(link, pair, entry):
                yield ref, plan, pair


def _receipt(profile, levels, fixed, firsts, entry, margins):
    return (profile.revision, tuple(levels), tuple(journal.reference(row) for row in fixed.values()),
            tuple(journal.reference(f) for f in firsts if initial._same(f, entry)), margins)


def still_matches(fd, profile, entry, now, receipt, locks):
    from src.holdings_forecast_feasibility import context
    from src import holdings_margin_distinction as profit
    plans, _, _ = journal.read_tests(fd, profile, now)
    firsts, _ = initial._read(fd, now)
    levels, _, fixed = context(plans, tuple(_matching(plans, entry)), entry, locks, now)
    margins = profit.receipt(profit.cases(plans, locks, now, entry), entry)
    return _receipt(profile, levels, fixed, firsts, entry, margins) == receipt


def _point(pair, row):
    value = Decimal(row.usd)
    return pair.fit(value, value)


def _range(pair, row):
    if not row.low_usd:
        return "No interval"
    return pair.fit(Decimal(row.low_usd), Decimal(row.high_usd))


def _stamp(row, plan):
    before = _utc_timestamp(row.saved_at) <= _utc_timestamp(plan.saved_at)
    return row.saved_at + (" · Retrospective" if before else "")


def _bands(st, plan, pair):
    a, b, c, d = pair.values
    st.text(f"Prediction ranges saved {plan.saved_at} · {_label(pair)}\n"
            f"Original · {plan.event} · {a:,f} to {b:,f}\nAlternative · {plan.question} · {c:,f} to {d:,f}",
            width="stretch")


def _label(pair):
    return f"{estimates._BASES[pair.basis]} in USD"


def preview(st, root, profile, draft, firsts, cutoff, locks):
    if not profile or not profile.confirmed or profile.unmatched:
        return ()
    try:
        plans, _, _ = journal.load_tests(root, profile, cutoff)
    except (OSError, ValueError, RecursionError):
        st.caption("Private investigation ranges unavailable. The forecast stays independent.")
        return ()
    from src import holdings_margin_distinction as profit
    cases = tuple(profit.cases(plans, locks, cutoff, draft))
    profit.render(st, cases, draft)
    margins = profit.receipt(cases, draft)
    matches = tuple(_matching(plans, draft))
    if not matches:
        return _receipt(profile, {}, {}, firsts, draft, margins) if margins else ()
    first = next((f for f in firsts if initial._same(f, draft)), None)
    st.markdown("**Does this draft fit my explanations?**")
    st.caption(f"{draft.ticker} · {draft.start} to {draft.end} · Match the exact issuer, quarter and definition. "
               "Both for the forecast interval means each explanation overlaps some part of your range, possibly "
               "at different amounts. Retrospective means the earlier estimate predates or coincides with the ranges.")
    for _, plan, pair in matches:
        _bands(st, plan, pair)
        if first:
            st.text(f"First estimate · {_stamp(first, plan)} · USD {Decimal(first.usd):,f} · {_point(pair, first)}",
                    width="stretch")
        amount = Decimal(draft.usd)
        rows = []
        a, b, c, d = pair.values
        for name, low, high in (("Original", a, b), ("Alternative", c, d)):
            delta = min(max(amount, low), high) - amount
            rows.append((name, "Inside" if not delta else "Above" if delta < 0 else "Below",
                         view.exact_usd(delta, signed=True) if delta else "—"))
        st.text(f"Draft · USD {amount:,f} · {_point(pair, draft)}\nForecast interval · {_range(pair, draft)}")
        st.html(view._wrap(view._table("Distance to my explanation ranges",
                                      ("Explanation", "Draft vs range", "Nearest edge minus draft"), rows)))
        if _point(pair, draft) == "Neither":
            st.caption("What changed since you set these predictions? Consider whether another explanation is missing.")
    st.caption("These are your assumptions. The distances describe disagreement and never adjust your estimate.")
    from src.holdings_prediction_rules import render as render_rules
    render_rules(st, draft, matches)
    from src import holdings_forecast_feasibility as joint
    levels, target, fixed = joint.context(plans, matches, draft, locks, cutoff)
    joint.preview(st, draft, levels, target, fixed, plans)
    if target and draft.end > str(cutoff.date()):
        from src.holdings_joint_rule_review import render as compare_rules
        compare_rules(st, levels, plans, {**fixed, target: draft}, [r for r, _, _ in matches],
                      "draft", draft=target)
    return _receipt(profile, levels, fixed, firsts, draft, margins)


def review(st, root, plan, readings, prefix, plans, context):
    now = context["now"]
    if not st.checkbox("Which explanation did my forecasts fit?", key=prefix+"-fit"):
        return
    try:
        locks, _ = estimates.expectations(root)
        firsts, _ = initial.first_estimates(root)
    except (OSError, ValueError, RecursionError):
        st.caption("Cannot verify the forecast history. The filing comparison is still available.")
        return
    from src.holdings_margin_outcomes import render as profit_scenarios
    from src import holdings_margin_distinction as distinction
    profit_scenarios(st, plan, readings, locks, firsts, context, prefix)
    distinction.render(st, distinction.cases({journal.reference(plan): plan}, locks, now))
    rows = []
    for link, pair in zip(plan.links, plan.predictions, strict=True):
        result = readings[link.ticker][0]
        actual, verdict = pair.assess(link, result.test if result else None)
        if link.test.startswith("Operating margin "):
            continue
        first = next((r for r in firsts if _same(link, pair, r)), None)
        lock = next((r for r in locks if _same(link, pair, r)), None)
        if first and lock and _utc_timestamp(first.saved_at) >= _utc_timestamp(lock.saved_at):
            first = None
        st.text(f"{link.ticker} · {_label(pair)} · {link.start} to {link.end}")
        for label, item in (("First", first), ("Lock", lock)):
            if item:
                st.text(f"{label} · {_stamp(item, plan)} · USD {Decimal(item.usd):,f}", width="stretch")
        rows.append((link.ticker, _point(pair, first) if first else "—", _point(pair, lock) if lock else "—",
                     _range(pair, lock) if lock else "—", actual, verdict))
        if lock:
            from src.holdings_prediction_rules import render as render_rules
            render_rules(st, lock, ((journal.reference(plan), plan, pair),), result=result)
        if result and not verdict.startswith("Unknown"):
            end, url = result.test.sources[-1]
            st.link_button(f"{link.ticker} · Filed result · {end}", url, key=prefix+"-fit-"+link.sec_cik)
    if rows:
        fields = ("Holding", "First estimate", "Locked point", "Interval overlaps", "Filed", "Filed fit")
        st.html(view._wrap(view._table("Forecasts and filings against the same explanations", fields, rows)))
        st.caption("Only like-for-like amounts appear. Retrospective comparisons apply ranges set at or after "
                   "the estimate. Overlap can occur at different values. A change in fit cannot explain a revision "
                   "or establish why the business changed.")
    from src.holdings_joint_rule_review import saved
    saved(st, plan, plans, locks, now, prefix)
