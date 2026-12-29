"""Compare the earnings burden of watchlist candidates under common assumptions."""
from decimal import Decimal, localcontext

from src import holdings_review as view
from src.company_sec_online_preview import _iso_date
from src.holdings_business_history import _scope
from src.holdings_earnings_hurdle import hurdle_inputs, required_earnings
from src.holdings_portfolio_valuation import _multiple, _numbers
from src.holdings_research_priority_ui import checked_valuation
from src.holdings_scenarios import scenario_dollars, scenario_rate


def _period(subject):
    return subject["price_date"], subject["period_start"], subject["period_end"]


def _relative(candidate, holding, cases, reference):
    """Solve the candidate's exit multiple at the holding's growth, independently for each case."""
    price, earnings, base_price, base_eps = _numbers(candidate["price"], candidate["eps"],
                                                     holding["price"], holding["eps"])
    with localcontext() as ctx:
        ctx.prec = 60
        ratio = price * base_eps / (base_price * earnings)
        for (_, target, growth), (multiple, _, other) in zip(cases, reference, strict=True):
            needed = multiple * ratio
            # Equivalent unrounded opening multiples imply the same growth, even with different share prices.
            difference = growth - other if ratio != 1 else Decimal(0)
            yield (_multiple(multiple), scenario_dollars(target), scenario_rate(growth),
                   scenario_rate(difference, unit=" pp"),
                   _multiple(needed) if needed <= 1_000_000 else "Above model range")


def _versus_ceiling(subject, cases, years, ceiling):
    """Solve for the exit P/E at the owner's maximum assumed annual earnings growth."""
    if ceiling is None:
        return "—"
    eps, growth = _numbers(subject["eps"], ceiling)
    if growth <= -100:
        raise ValueError("Use an earnings growth limit above −100%.")
    with localcontext() as ctx:
        ctx.prec = 60
        possible = eps * (1 + growth / 100) ** years
        if not 0 < possible <= Decimal("1e20"):
            raise ValueError("The earnings growth limit is outside the supported range.")
        multiple, required, _ = cases[0]
        needed = required * multiple / possible
        if needed > 1_000_000:
            return "Above model range"
        within = sum(value <= possible for _, value, _ in cases)
        return f"{within} of 2 · {_multiple(needed)} needed"


def compare(st, watchlist, holding, incumbent, selected, outcomes, profile, checks, now, token):
    reference, issue = checked_valuation(watchlist[holding][0], incumbent, checks.get(holding, {}), now,
                                         held_since=profile.as_of)
    if not reference:
        st.caption(f"{holding[0]} · {issue} The business comparison remains separate.")
        return
    subjects, missing = {holding: reference}, {}
    for key, record in selected.items():
        subject, issue = checked_valuation(watchlist[key][0], record, checks.get(key, {}), now)
        if not subject:
            missing[key] = issue
        elif _period(reference) != _period(subject):
            missing[key] = "The closing date or annual EPS period differs."
        else:
            subjects[key] = subject
    close, start, base = _period(reference)
    st.caption(f"Common close · {close} · Diluted EPS for {start} to {base}. "
               "Apply the same exit assumptions to all eligible companies. These inputs stay in this session.")
    for key, gap in missing.items():
        st.caption(f"{key[0]} · Growth requirement unknown. {gap}")
    if len(subjects) == 1:
        return
    scope = _scope(token, subjects)
    inputs = hurdle_inputs(st, scope)
    ceiling = st.number_input("Highest annual EPS growth I want to assume (%, optional)", value=None, key=scope+"-cap")
    if None in inputs:
        return
    summary, details, used = [], [], {}
    for key, subject in subjects.items():
        try:
            end, _, cases = required_earnings(subject["price"], subject["eps"], _iso_date(base),
                                               _iso_date(close), *inputs, as_of=now.date())
            limit = _versus_ceiling(subject, cases, inputs[0], ceiling)
        except ValueError as exc:
            st.caption(f"{key[0]} · {exc}")
            if key == holding:
                return
            continue
        used[key] = cases
        summary.append((key[0], outcomes.get(key, "Reference"), scenario_dollars(subject["price"]),
                        scenario_dollars(subject["eps"]), *(scenario_rate(c[2]) for c in cases), limit))
        if key != holding:
            details.extend((key[0], *row) for row in _relative(subject, reference, cases, used[holding]))
    if not details:
        return
    fields = ("Company", "Business test", "Close", "Filed EPS", f"Growth at {_multiple(inputs[2])}",
              f"Growth at {_multiple(inputs[3])}", "Within growth limit")
    st.html(view._wrap(view._table("Business results and required annual EPS growth", fields, summary)))
    st.caption(f"{len(used)-1} of {len(selected)} candidates compared for exit {end}. The limit column counts "
               "the exit cases requiring no more than your growth limit and shows the P/E needed at that limit. "
               "A dash means no limit was entered. No growth forecast is inferred from a business result.")
    fields = ("Candidate", "Exit P/E", "EPS needed", "Annual growth", f"Growth gap vs {holding[0]}",
              "P/E at equal growth")
    st.html(view._wrap(view._table("What the valuation difference requires", fields, details)))
    st.caption(f"A positive gap requires faster EPS growth than {holding[0]}. The final column solves for the "
               f"candidate’s exit multiple if its earnings grew at {holding[0]}’s required rate. With common dates "
               "and price assumptions, the difference comes from the starting price relative to filed earnings.")
    with st.container(horizontal=True):
        for key in used:
            st.link_button(f"{key[0]} · Filed EPS for {base}", subjects[key]["filing_ref"], key=_scope(scope, key))
