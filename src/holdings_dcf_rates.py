"""Matched shifts in financing assumptions across saved models, independent of stock price moves."""
from dataclasses import dataclass
from decimal import Decimal
from math import isfinite

from src import holdings_review as view
from src.holdings_analytics import analyze_holdings, checked_session_prices
from src.holdings_business_history import _scope
from src.holdings_concentration import stock_exposure, stock_values
from src.holdings_dcf_progress import verified_dcf
from src.holdings_scenarios import _hold, scenario_weight
from src.valuation import discount_projected_fcfs


@dataclass(frozen=True)
class Stress:
    wacc: float
    growth: float
    original: float
    ending: float
    explicit: float
    terminal_rate: float
    terminal_growth: float
    terminal_share: float

    @property
    def drop(self):
        # Match the decimal endpoints used by the common-equity bridge at a strict flag boundary.
        start, end = Decimal(str(self.original)), Decimal(str(self.ending))
        return float(100 * (start-end) / start)


def stress(case, rise, cut):
    """Reprice identical projected FCFF. Do not re-normalize sales as WACC changes."""
    if any(type(x) is not int or x < 0 for x in (rise, cut)):
        raise ValueError("Use nonnegative whole basis points.")
    flows = case.model["projected_fcfs"]
    if not flows or not all(f > 0 and isfinite(f) for f in flows):
        raise ValueError("A percentage decline requires positive projected cash flows throughout.")
    wacc = float(Decimal(str(case.inputs["wacc"])) + Decimal(rise)/10000)
    growth = float(Decimal(str(case.inputs["terminal_growth"])) - Decimal(cut)/10000)
    if wacc > .20 or growth < -.02:
        raise ValueError("The stress would exceed 20% WACC or fall below −2% terminal growth.")
    start = case.model["enterprise_value"]
    old_terminal = case.model["discounted_terminal_value"]
    discounted, _, fixed = discount_projected_fcfs(flows, wacc=wacc, terminal_growth=case.inputs["terminal_growth"])
    _, _, terminal = discount_projected_fcfs(flows, wacc=wacc, terminal_growth=growth)
    end = sum(discounted) + terminal
    if not all(isfinite(v) and v > 0 for v in (start, end, fixed, old_terminal, terminal)):
        raise ValueError("Cannot reconcile the model’s enterprise value.")
    explicit = sum(discounted) - sum(case.model["discounted_fcfs"])
    return Stress(wacc, growth, start, end, explicit, fixed-old_terminal, terminal-fixed, old_terminal/start*100)


def first_crossing(case, cut, decline):
    """Each positive flow and its terminal value fall as WACC rises at fixed terminal growth."""
    if not 0 < decline < 100:
        raise ValueError("Use a positive decline below 100%.")
    lo = 0
    hi = int((Decimal(".20") - Decimal(str(case.inputs["wacc"]))) * 10000)
    if stress(case, hi, cut).drop < decline:
        return None
    while lo < hi:
        mid = (lo + hi) // 2
        if stress(case, mid, cut).drop >= decline:
            hi = mid
        else:
            lo = mid + 1
    return lo


def _exposure(st, profile, checks, now, results, decline):
    result = analyze_holdings(profile.positions, checks, today=now.date(), positions_as_of=profile.as_of)
    issue = _hold(result)
    if not issue:
        for p in profile.positions:
            _, issue = checked_session_prices(p, checks.get(p.identity), profile.as_of, now)
            if issue:
                break
    if issue:
        st.caption("Stock weights unavailable. " + issue)
        return
    values = stock_values(result["positions"])
    flagged = {name for name, s in results.items() if s.drop >= decline}
    rows = []
    for label, names in ((f"EV down at least {decline:g}%", flagged), ("Smaller decline", results.keys()-flagged),
                         ("Unmeasured", values.keys()-results.keys())):
        _, weight = stock_exposure(values, names)
        rows.append((label, ", ".join(sorted(names)) or "None", scenario_weight(weight)))
    st.html(view._wrap(view._table("Stock weights by model sensitivity", ("Scenario", "Holdings", "Weight"), rows)))
    st.caption(f"All confirmed stock positions at {result['as_of']} closes form the denominator. These weights "
               "identify exposure to a model assumption. They cannot estimate a portfolio loss or a stock price.")
    return result


def _detail(st, name, case, scenario):
    st.caption(f"{name} · Model saved {case.saved} · {len(case.model['projected_fcfs'])} annual cash flows. "
               f"WACC {case.inputs['wacc']:.2%} → {scenario.wacc:.2%}. "
               f"Terminal growth {case.inputs['terminal_growth']:.2%} → {scenario.growth:.2%}.")
    steps = [("Discount forecast cash flows at new WACC", scenario.explicit),
             ("Reprice terminal value at new WACC", scenario.terminal_rate),
             ("Apply new terminal growth", scenario.terminal_growth)]
    value = scenario.original
    rows = [("Saved model", "—", view.money(value))]
    for label, effect in steps:
        value += effect
        rows.append((label, view.money(effect, signed=True), view.money(value)))
    st.html(view._wrap(view._table(f"Rate effects for {name}", ("Change", "Effect", "Model EV"), rows)))
    st.caption("The order assigns the interaction to the terminal growth step. WACC affects both the terminal "
               "calculation and its discounting. Each model uses its own original valuation date.")
    st.link_button(f"{name} · 10-K for {case.filing['period_end']}", case.filing["source_url"])


def render_rates(st, issuers, profile, history, checks, inventories, coverage, incomplete, now, *, root=None,
                 summaries=None):
    keys = {(i.ticker, i.sec_cik): i for i in issuers}
    if not profile.confirmed or profile.unmatched or set(keys) != {p.identity for p in profile.positions}:
        st.caption("Confirm the current holdings before comparing model sensitivity.")
        return
    context = dict(issuers=keys, checks=checks, inventories=inventories, coverage=coverage, incomplete=incomplete, now=now)
    cases, gaps = {}, {}
    for key in keys:
        case, reason = verified_dcf(key, history.get(key, ()), context, st.session_state, profile.revision)
        if case:
            try:
                stress(case, 0, 0)
            except ValueError as exc:
                reason = str(exc)
        if reason:
            gaps[key[0]] = reason
            st.caption(f"{key[0]} · {reason}")
        else:
            cases[key[0]] = case
    if not cases:
        return
    token = _scope("common-rates", profile.revision, [(k, v.saved, v.filing, v.inputs) for k, v in cases.items()])
    st.caption("Use one hypothetical shock across the latest verified models on each current 10-K. "
               "100 basis points (bp) equal one percentage point. Enter zero for either unchanged input. "
               "Forecast cash flows stay fixed, including the originally applied growth path.")
    a, b, c = st.columns(3)
    rise = a.number_input("Increase in WACC (bp)", 0, 1500, value=None, step=1, key=token+"-rise")
    cut = b.number_input("Cut to terminal growth (bp)", 0, 700, value=None, step=1, key=token+"-cut")
    decline = c.number_input("Flag EV declines of at least (%)", .01, 99.99, value=None, key=token+"-threshold")
    from src.holdings_rate_frontier import render as find_boundary
    find_boundary(st, cases, profile, checks, now, decline, token)
    if None in (rise, cut, decline):
        return
    rows, results = [], {}
    for name, case in cases.items():
        try:
            s = stress(case, rise, cut)
            crossing = first_crossing(case, cut, decline)
        except ValueError as exc:
            gaps[name] = str(exc)
            st.caption(f"{name} · {exc}")
            continue
        results[name] = s
        rows.append((name, case.saved[:10], view.pct(s.terminal_share, signed=False), view.money(s.original),
                     view.money(s.ending), view.pct(-s.drop), "Yes" if s.drop >= decline else "No",
                     f"+{crossing} bp" if crossing is not None else "Beyond range"))
    if not rows:
        return
    cols = ("Holding", "Saved UTC", "Terminal share", "Saved EV", "Stressed EV", "Change", "Flagged", "First WACC rise")
    st.html(view._wrap(view._table("Common rate stress on saved DCFs", cols, rows)))
    st.caption("Terminal share is the share of original enterprise value from the terminal period. "
               "First WACC rise is the smallest whole-bp increase reaching the decline after your terminal growth cut. "
               "Zero means the cut alone suffices. Beyond range means no crossing through 20% WACC. "
               "Flags use unrounded values. All amounts are USD.")
    basket = _exposure(st, profile, checks, now, results, decline)
    from src.holdings_equity_stress import render as render_equity
    equity = render_equity(st, cases, results, basket, decline, token, root=root, profile=profile, context=context,
                           versions=history, rates=(rise, cut))
    if basket and gaps:
        from src.holdings_exposure_resolution import render_resolution
        flagged = {name for name, item in results.items() if item.drop >= decline}
        render_resolution(st, stock_values(basket["positions"]), flagged, gaps,
                          _scope(token, basket["as_of"], rise, cut, decline))
    if st.checkbox("Has the same shock become more consequential since an earlier save?", key=token+"-prior"):
        from src.holdings_rate_revisions import render_revisions
        render_revisions(st, profile, context, history, cases, results, basket, rise, cut, decline, token, root)
    if basket and root and st.checkbox("Which rate sensitivities were visible before the shortfalls?",
                                       key=token+"-replay"):
        from src.holdings_rate_replay import render as render_replay
        render_replay(st, profile, root, context, history, results, basket, rise, cut, decline, token)
    if (basket and root and summaries and st.checkbox("Which business links overlap this rate sensitivity?",
                                                     key=token+"-links")):
        from src.holdings_rate_overlap import render_overlap
        render_overlap(st, root, profile, checks, now, summaries, results, decline, basket, token, equity=equity)
    name = st.selectbox("Trace a model’s change in value", list(results), key=token+"-model")
    if name in results:
        _detail(st, name, cases[name], results[name])
        from src.holdings_dcf_recovery import render_recovery
        attribute = st.checkbox("Which assumptions drive the most portfolio exposure?", key=token+"-attribute")
        restore = st.checkbox("Could stronger cash margins offset weaker sales and higher rates?", key=token+"-restore")
        if not (attribute or restore):
            return
        loss = st.number_input("Sales below the saved path (%)", 0., 99.99, value=None, key=token+"-loss")
        if attribute and loss is not None:
            from src.holdings_dcf_attribution import render
            render(st, cases, results, basket, name, rise, cut, loss, decline)
        if not restore:
            return
        recovery = render_recovery(st, cases, results, basket, name, token, loss)
        if root and recovery and st.checkbox("Check recovery against filed sales and the next quarter",
                                             key=_scope(token, name, "recovery-filings")):
            from src.holdings_recovery_requirements import render_requirements
            key = next(k for k in keys if k[0] == name)
            render_requirements(st, root, keys[key], history[key], checks[key], coverage[key], now, cases[name],
                                results[name], *recovery, token)
