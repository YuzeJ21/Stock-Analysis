"""Compare an explicitly selected unheld business with each incumbent in one review."""
from decimal import Decimal, localcontext
from itertools import combinations

from src import holdings_candidate_screen as screen, holdings_research_priority as memory, holdings_review as view
from src.company_sec_online_preview import _iso_date
from src.holdings_analytics import analyze_holdings
from src.holdings_business_history import _scope
from src.holdings_candidate_growth import _period, _relative
from src.holdings_candidate_limits import _LINKS
from src.holdings_concentration import stock_values
from src.holdings_drivers import reviewed_business_groups
from src.holdings_earnings_hurdle import hurdle_inputs, required_earnings
from src.holdings_portfolio_valuation import _numbers
from src.holdings_research_priority_ui import checked_valuation
from src.holdings_scenarios import _hold, _scenario_key, scenario_rate, scenario_weight
from src.holdings_split_bounds import split_bounds


def _growth(st, candidate, records, watchlist, checks, profile, now, token):
    if not st.checkbox("Check the earnings growth burden across holdings", key=token+"-growth"):
        return {}
    subjects = {}
    for key, row in records.items():
        subject, issue = checked_valuation(watchlist[key][0], row, checks.get(key, {}), now,
                                           held_since=profile.as_of if key != candidate else None)
        if not subject:
            st.caption(f"{key[0]} · Growth unknown. {issue}")
            if key == candidate:
                return {}
        elif key != candidate and _period(subject) != _period(subjects[candidate]):
            st.caption(f"{key[0]} · Closing date or annual EPS period differs.")
        else:
            subjects[key] = subject
    if len(subjects) < 2:
        return {}
    close, start, base = _period(subjects[candidate])
    st.caption(f"Assume the same exit multiples and price path. Checked close {close} · Annual diluted EPS "
               f"for {start} to {base}. Candidate minus holding in percentage points of annual EPS growth.")
    scope = _scope(token, subjects)
    inputs = hurdle_inputs(st, scope)
    if None in inputs:
        return {}
    used, summary, details = {}, {}, []
    for key, subject in subjects.items():
        try:
            end, _, cases = required_earnings(subject["price"], subject["eps"], _iso_date(base),
                                               _iso_date(close), *inputs, as_of=now.date())
        except ValueError as exc:
            st.caption(f"{key[0]} · {exc}")
            if key == candidate:
                return {}
            continue
        used[key] = cases
        if key == candidate:
            continue
        rows = list(_relative(subjects[candidate], subject, used[candidate], cases))
        summary[key] = " / ".join(row[3] for row in rows)
        for row, reference in zip(rows, cases, strict=True):
            details.append((key[0], row[0], row[2], scenario_rate(reference[2]), row[3], row[4]))
    if details:
        fields = ("Holding", "Exit P/E", f"{candidate[0]} growth", "Holding growth", "Gap", "P/E at equal growth")
        st.html(view._wrap(view._table("Earnings needed under common exit assumptions", fields, details)))
        st.caption(f"Exit {end}. The last column solves for {candidate[0]}'s exit P/E at each holding’s required "
                   "growth. A positive gap means the candidate requires faster earnings growth.")
        with st.expander("Inspect annual earnings sources"):
            for key in used:
                st.link_button(f"{key[0]} · EPS for {base}", subjects[key]["filing_ref"], key=_scope(scope, key))
    return summary


def exposure(values, holding, weight, groups, links, cap):
    """Fix the same percentage of the entire stock portfolio for every reference."""
    return _allocation(values, {holding: weight}, groups, links, cap)


def _allocation(values, portions, groups, links, cap):
    with localcontext() as ctx:
        ctx.prec = 128
        total = sum(values.values())
        amounts = {k: v * total / 100 for k, v in portions.items()}
        amount = sum(amounts.values())
        if any(v > values[k] or v < 0 for k, v in amounts.items()):
            return "Insufficient weight", ()
        rows = []
        for group, proposed in zip(groups, links, strict=True):
            present = sum(values[name] for name in set(group))
            remaining = present - sum(v for k, v in amounts.items() if k in group)
            low = remaining + (amount if proposed is True else 0)
            high = remaining + (amount if proposed is not False else 0)
            status = ("Over limit" if low * 100 > cap * total else "Depends on link"
                      if high * 100 > cap * total else "Within limit")
            rows.append((present * 100 / total, low * 100 / total, high * 100 / total, status))
        states = {row[-1] for row in rows}
        overall = next(label for label in ("Over limit", "Depends on link", "Within limit") if label in states)
        return overall, rows


def _splits(st, candidate, values, weight, members, links, cap, names, token, business, growth, context):
    if len(values) < 2 or not st.checkbox("Could two holdings together meet the same limits?", key=token+"-splits"):
        return
    scope = _scope(token, weight, values, links)
    pairs, rows = {}, []
    for first, second in combinations(values, 2):
        result = split_bounds(values, first, second, weight, members, links, cap, names)
        pair = f"{first} + {second}"
        pairs[pair] = first, second, result
        def use(bound):
            if not bound.feasible:
                return "None"
            return "Both possible" if bound.uses_both else "One only"
        rows.append((pair, business.get(first, "Unknown"), business.get(second, "Unknown"),
                     use(result.possible), use(result.certain), result.outcome))
    fields = ("Pair", "Test vs first", "Test vs second", "Unknowns unlinked", "Unknowns linked", f"Limit {cap}%")
    st.html(view._wrap(view._table(f"Two holdings for {candidate} at {weight.normalize():f}%", fields, rows)))
    st.caption("Each pair supplies the same fixed percentage of all stocks. Both possible means at least one "
               "split uses some weight from each holding. One only means the entire weight must come from one. "
               "The business tests stay separate even when a split meets every exposure limit.")
    choice = st.selectbox("Inspect a pair against all limits", list(pairs), index=None, key=scope+"-pair")
    if choice not in pairs:
        return
    first, second, result = pairs[choice]
    if growth:
        for stock in (first, second):
            st.text(f"{candidate} vs {stock} · Required earnings growth gap at low / high exit P/E · "
                    + growth.get(stock, "Unknown"))
    cases = [("As entered", result.possible)] if None not in links else [
        ("Unknowns unlinked", result.possible), ("Unknowns linked", result.certain)]
    fields = ("Links", f"From {first}", f"From {second}", "What sets the bounds")
    rows = [(name, span.first_label, span.second_label, span.reason) for name, span in cases]
    st.html(view._wrap(view._table("Common ranges across dependencies", fields, rows)))
    if not result.possible.feasible:
        return
    from src.holdings_split_history import render_ranges, render_split
    history = render_ranges(st, context, values, first, second, result, members, links, cap, names,
                            _scope(scope, choice, cap))
    st.caption(f"From {second} is the remainder after {first}. All bounds include the endpoints. "
               "Approximate bounds are for display. Enter a split to test it at full precision.")
    amount = st.number_input(f"From {first} (% of all stock value)", min_value=0., max_value=float(weight),
                             value=None, key=_scope(scope, choice))
    if amount is None:
        return
    x = _numbers(amount)[0]
    if not 0 <= x <= weight:
        return
    with localcontext() as ctx:
        ctx.prec = 128
        y = weight - x
        status, figures = _allocation(values, {first: x, second: y}, members, links, cap)
        if not figures:
            st.caption("This split needs more than one of the holdings can supply.")
            return
        rows = [(name, *(scenario_weight(v) for v in (present, low, high)), outcome)
                for name, (present, low, high, outcome) in zip(names, figures, strict=True)]
        st.text(f"From {first} {x.normalize():f}% · From {second} {y.normalize():f}% · "
                f"Hypothetical {candidate} {weight.normalize():f}% · {status}")
    fields = ("Dependency", "Now", "Low", "High", f"Limit {cap}%")
    st.html(view._wrap(view._table("My split against each limit", fields, rows)))
    if history:
        render_split(st, history, x, cap, names)
    from src.holdings_candidate_rates import Pair
    return Pair(first, second, x, result, values, context[-1], tuple(zip(names, members, links, strict=True)))


def _risk(st, root, candidate, profile, checks, now, choices, summaries, cap, token, business, growth, issuer):
    if not cap or not st.checkbox("Test the same portfolio weight against shared dependencies", key=token+"-risk"):
        return {}, None
    if not choices or not summaries:
        st.caption("Review shared business assumptions and their current disclosures first.")
        return {}, None
    result = analyze_holdings(profile.positions, checks, today=now.date(), positions_as_of=profile.as_of)
    if issue := _hold(result):
        st.caption("Exposure unavailable. " + issue)
        return {}, None
    scope = _scenario_key(result, True, (token, tuple(choices)))
    ids = tuple(p.identity for p in profile.positions)
    groups = reviewed_business_groups(
        st, root, profile, summaries, ids, now, prefix=scope, inputs=(scope, cap),
        explanation="Choose the dependencies to check. Each candidate link is a separate assumption.")
    if not groups or any(group not in choices for group in groups):
        return {}, None
    version = _scope(scope, groups)
    weight = st.number_input(f"Hypothetical {candidate[0]} weight (% of all stock value)", value=None, min_value=0.,
                             max_value=100., key=version+"-weight")
    if not weight:
        return {}, None
    names = [f"{i}. {g.event}" for i, g in enumerate(groups, 1)]
    members = [{link.ticker for link in group.links} for group in groups]
    links = [_LINKS[st.selectbox(f"{candidate[0]} · {label}", tuple(_LINKS), key=_scope(version, i))]
             for i, label in enumerate(names)]
    values = stock_values(result["positions"])
    rows, states = [], {}
    for key in ids:
        states[key], cases = exposure(values, key[0], _numbers(weight)[0], members, links, Decimal(cap))
        for name, (current, low, high, status) in zip(names, cases):
            rows.append((key[0], name, *(scenario_weight(v) for v in (current, low, high)), status))
    if rows:
        fields = ("Reference", "Dependency", "Now", "Low", "High", f"Limit {cap}%")
        st.html(view._wrap(view._table("Same weight across alternative references", fields, rows)))
    st.caption(f"{result['as_of']} close. Each row removes the full hypothetical weight from just one holding. "
               "A smaller position cannot supply it. Unknown links show both extremes. Every chosen dependency "
               "must meet the limit independently. No shares, prices for the candidate or trades are assumed.")
    pair = _splits(st, candidate[0], values, _numbers(weight)[0], members, links, Decimal(cap), names, version,
                   business, growth, (profile, issuer, checks, now, result["as_of"]))
    return states, pair


def render(st, root, profile, watchlist, selected, checks, now, prefix, choices, summaries, criteria):
    scope = _scope(prefix, tuple(selected), "references")
    key = st.selectbox("Research candidate across holdings", list(selected), format_func=lambda k: k[0], key=scope)
    records = {key: selected[key]}
    for position in profile.positions:
        holding = position.identity
        if memory.eligible((key, holding), profile, watchlist):
            records[holding] = watchlist[holding][2]()
    sources, rows = {}, {}
    for position in profile.positions:
        holding = position.identity
        if holding not in records:
            continue
        _, cells = screen.comparison(key, selected[key], holding, records[holding], criteria, sources)
        rows[holding] = cells
    token = _scope(scope, key, criteria.minimums, criteria.cap, sources)
    growth = _growth(st, key, records, watchlist, checks, profile, now, token)
    risk, pair = _risk(st, root, key, profile, checks, now, choices, summaries, criteria.cap, token,
                       {k[0]: r[0] for k, r in rows.items()}, {k[0]: v for k, v in growth.items()}, watchlist[key][0])
    summary = []
    for position in profile.positions:
        holding = position.identity
        status, *cells = rows.get(holding, ("Unknown", *(["—"] * len(criteria.compare(None))), "Unavailable"))
        summary.append((holding[0], status, *cells[:-1], growth.get(holding, "—"), risk.get(holding, "—"), cells[-1]))
    fields = ("Holding", "Business test", *criteria.compare(None), "Growth gap · low / high P/E", "Shared limit", "Review")
    st.html(view._wrap(view._table(f"{key[0]} against each holding", fields, summary)))
    passed = [name for name, status, *_ in summary if status == "Meets criteria"]
    failed = [name for name, status, *_ in summary if status == "Below minimum"]
    st.text(f"Meets my business criteria vs {len(passed)} of {len(summary)} holdings · Below minimum vs "
            f"{len(failed)} · Unknown vs {len(summary)-len(passed)-len(failed)}", width="stretch")
    if passed and failed:
        st.caption("The conclusion changes with the reference. Check the individual filing gaps before deciding "
                   "which comparison to pursue.")
    st.caption("Business gaps are candidate minus holding in percentage points on matching filings. "
               "Growth and exposure are separate tests. A dash means the check is off or unavailable.")
    screen.show_sources(st, sources, token)
    from src.holdings_candidate_operations import render as operations
    operations(st, profile, watchlist, key, records, checks, now, token)
    from src.holdings_candidate_rates import render as compare_rates
    compare_rates(st, profile, watchlist, key, records, checks, now, token, pair=pair)
    from src.holdings_candidate_history import render as render_history
    render_history(st, records, [(key, other) for other in rows], criteria, now, token,
                   root=root, basket=(profile, checks))
    if rows:
        reference = st.selectbox("Investigate this comparison", list(rows), index=None,
                                 format_func=lambda k: k[0], key=token+"-reference")
        if reference:
            pair = _scope("research-priority", prefix, key)
            st.button(f"Investigate {key[0]} vs {reference[0]}", key=_scope(token, reference),
                      on_click=st.session_state.update, args=({prefix: key, pair: reference},))
