"""Translate an owner's sales expectation into volume and average dollars per unit."""
from decimal import Decimal, localcontext

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_history import _matches_period, _scope
from src.holdings_earnings_hurdle import _plan_bound
from src.holdings_expectations import expectations
from src.holdings_guidance import _REVENUE
from src.holdings_measure_guidance import _source
from src.holdings_portfolio_valuation import _numbers
from src.holdings_scenarios import scenario_rate


def _adjacent(row, current, now):
    return ((row.ticker, row.sec_cik) == current.identity and _utc_timestamp(row.saved_at) <= now
            and row.end > now.date().isoformat() and _matches_period(current, row, False))


def _targets(current, entries, guides, now):
    # Select the latest version before testing eligibility. Never fall back past a withdrawal.
    locks = [e for e in entries if e.basis in _REVENUE and _adjacent(e, current, now)]
    latest = {(g.metric, g.end): g for g in guides if _adjacent(g, current, now)}
    return locks, latest


def _interval(guide, current):
    if not guide or guide.withdrawn or guide.series != current.series:
        return None
    factor = 1_000_000 if guide.unit in ("USD millions", "Units in millions") else 1
    low, high = Decimal(guide.low) * factor, Decimal(guide.high) * factor
    return (low, high) if low > 0 else None


def _requirements(base, target, other, volume, rate, bounds):
    """Solve each side independently. Keep repeating average prices out of comparisons."""
    needed = target - other
    activity = base.quantity * (100 + volume) / 100
    adjusted = base.dollars * (100 + rate) / 100
    gap = adjusted * (100 + volume) / 100 - needed
    if needed <= 0:
        return gap, Decimal(0), Decimal(0), "Other sales cover target"
    reach = "Unknown"
    if bounds:
        minimum = needed * base.quantity
        reach = ("All" if bounds[0] * adjusted >= minimum else
                 "Part" if bounds[1] * adjusted >= minimum else "None")
    return gap, needed * base.quantity / adjusted, needed / activity, reach


def _table(st, base, targets, other, volume, rate, bounds):
    rows = []
    for name, target in targets:
        gap, units, average, reach = _requirements(base, target, other, volume, rate, bounds)
        rows.append((name, view.exact_usd(target), view.exact_usd(gap, signed=True),
                     _plan_bound(units), _plan_bound(average, "$"), reach))
    st.html(view._wrap(view._table("Sales requirements at my assumptions",
                                  ("Target", "Sales", "Scenario minus target", "Units needed at my USD/unit",
                                   "USD/unit needed at my volume", "Activity guidance reaching target"), rows)))
    st.caption("Each requirement holds the other assumption fixed. Fractional units illustrate the threshold. "
               "The last column tests the entire recorded activity range at your assumed dollars per unit. "
               "All, part or none refers to reaching at least the target. Unknown means no usable range.")


def _choose(st, token, money, activity, locks, latest):
    choices = {"My own sales target": None}
    for entry in locks:
        if Decimal(entry.usd) > 0:
            choices[f"Locked {_REVENUE[entry.basis]} · {entry.end}"] = entry
    for guide in latest.values():
        if _interval(guide, money):
            choices[f"{money.metric} guidance · {guide.end}"] = guide
    choice = st.selectbox("Sales target to test", list(choices), index=int(len(choices) > 1), key=token+"-target")
    row = choices[choice]
    token = _scope(token, choice)
    other, bounds = Decimal(0), None
    if row is None:
        manual = st.number_input("Sales for this activity · USD millions", min_value=0.0, value=None,
                                 format="%.6f", key=token+"-manual")
        if not manual:
            return
        return (("My assumption", _numbers(manual)[0] * 1_000_000),), other, bounds, token

    guide = latest.get((activity.metric, row.end))
    if guide and guide.start == row.start:
        _source(st, guide, f"Activity guidance · {guide.interval}", token+"-activity")
        bounds = _interval(guide, activity)
        if not bounds:
            st.caption("Activity guidance was withdrawn, has a different basis or lacks positive bounds.")
    if hasattr(row, "basis"):
        st.text(f"{row.ticker} · {row.start} to {row.end} · {row.basis} · Locked {row.saved_at}\n"
                f"{view.exact_usd(Decimal(row.usd))} · {row.reason}", width="stretch")
        if not st.checkbox("I checked the sales definition and can separate all other sales without overlap",
                           key=token+"-scope"):
            return
        remainder = st.number_input("All other sales this quarter · USD millions", min_value=0.0, value=None,
                                    help="Enter zero only if the activity covers the whole estimate.",
                                    format="%.6f", key=token+"-other")
        if remainder is None:
            return
        other = _numbers(remainder)[0] * 1_000_000
        targets = [("Locked", Decimal(row.usd))]
        if row.low_usd and Decimal(row.low_usd) > 0:
            targets = [("Low", Decimal(row.low_usd)), *targets, ("High", Decimal(row.high_usd))]
    else:
        _source(st, row, f"Sales guidance · {row.interval}", token+"-sales")
        low, high = _interval(row, money)
        targets = [("Guidance", low)] if low == high else [("Low", low), ("High", high)]
    return targets, other, bounds, token


def render_targets(st, root, bridge, sources, guides, now, scope):
    if not st.checkbox("Test a future sales target with this activity", key=scope+"-forward"):
        return
    money, activity = sorted(sources[:2], key=lambda r: r.metric != bridge.money)
    try:
        entries, _ = expectations(root)
    except (OSError, ValueError, RecursionError):
        st.warning("Cannot verify saved estimates. They are excluded from this test.")
        entries = ()
    locks, latest = _targets(money, entries, guides, now)
    token = _scope(scope, locks, latest)
    st.caption(f"Starting from {money.end}. Use {money.metric} only if it represents sales earned on "
               f"{activity.metric}. Saved targets must cover the adjacent quarter before it ends. "
               "Manual targets assume a comparable quarter. This exercise stays separate from your estimates.")
    try:
        with localcontext() as ctx:
            ctx.prec = 80
            picked = _choose(st, token, money, activity, locks, latest)
            if not picked:
                return
            targets, other, bounds, token = picked
            left, right = st.columns(2)
            volume, rate = _numbers(
                left.number_input("Activity change (%)", -99.99, 10000.0, 0.0, key=token+"-qty"),
                right.number_input("Average dollars per unit change (%)", -99.99, 10000.0, 0.0, key=token+"-avg"))
            base = bridge.periods[-1]
            sales = base.dollars * (100 + volume) * (100 + rate) / 10000
            count = (base.quantity * (100 + volume) / 100).normalize()
            average = base.per_unit * (100 + rate) / 100
            st.text(f"{bridge.activity} · {count:,f} units · about ${average:,.7g} per unit\n"
                    f"Activity sales · {view.exact_usd(sales)} · Including other sales · {view.exact_usd(sales + other)}\n"
                    f"Activity sales change · {scenario_rate(100 * (sales - base.dollars) / base.dollars)}",
                    width="stretch")
            _table(st, base, targets, other, volume, rate, bounds)
    except ValueError:
        st.warning("Use finite sales and growth assumptions within the supported limits.")
