"""Review private quarter readings separately from SEC-tagged operating facts."""
from dataclasses import asdict
from datetime import date
from decimal import Decimal, localcontext
from hashlib import sha256
from typing import NamedTuple

from src import holdings_review as view
from src.company_sec_online_preview import _utc_timestamp
from src.holdings_business_store import (
    BusinessReading, MeasureGuidance, TIMINGS, UNITS, _validate, _validate_guidance, load_readings,
    save_measure_guidance, save_reading,
)
from src.holdings_measure_guidance import (
    comparisons, guidance_history, render_comparisons, render_execution_pattern, render_track_record,
    similar_quarter_length,
)
from src.holdings_scenarios import scenario_rate


def _scope(*items):
    return "hp-business-" + sha256(repr(items).encode()).hexdigest()[:24]


def _matches_period(earlier, later, annual):
    a, b, c, d = map(date.fromisoformat, (earlier.start, earlier.end, later.start, later.end))
    if not similar_quarter_length(earlier, c, d):
        return False
    if annual:
        return 350 <= (d - b).days <= 380 and 350 <= (c - a).days <= 380
    return (c - b).days == 1


def _baseline(current, candidates, annual):
    matches = [r for r in candidates if r.identity == current.identity and r.metric == current.metric
               and _matches_period(r, current, annual)]
    if not matches:
        return None, "Missing baseline"
    if len(matches) > 1:
        return None, "Ambiguous dates"
    previous, = matches
    return previous, "Basis changed" if previous.series != current.series else ""


def _change(current, candidates, *, annual):
    previous, issue = _baseline(current, candidates, annual)
    if issue:
        return "—" if issue == "Missing baseline" else issue
    return _difference(current, previous)


def _difference(current, previous):
    base = Decimal(previous.amount)
    delta = Decimal(current.amount) - base
    difference = format(delta.normalize(), "+f").replace("-", "−") if delta else "0"
    if current.unit == "Percent":
        return difference + " pp"
    if base <= 0 or not delta:
        return difference
    return f"{difference} ({scenario_rate(delta * 100 / base)})"


def _paired_baselines(current, series, annual):
    if len(current) < 2:
        return (), "Missing measure"
    if current[0].start != current[1].start:
        return (), "Different periods"
    matches = [_baseline(r, series.get(r.metric, {}).values(), annual) for r in current]
    previous = tuple(row for row, _ in matches if row)
    issue = next((hold for _, hold in matches if hold), "")
    if not issue and (previous[0].start, previous[0].end) != (previous[1].start, previous[1].end):
        issue = "Different baselines"
    return previous, issue


def _paired_changes(rows, identity, first, second, *, annual):
    """Align both windows before interpreting direction. Preserve gaps in either measure."""
    series = {first: {}, second: {}}
    for row in rows:
        if row.identity == identity and row.metric in series:
            series[row.metric][row.end] = row
    pairs = []
    for end in sorted(series[first].keys() | series[second].keys(), reverse=True)[:4]:
        current = [series[name].get(end) for name in (first, second)]
        available = [r for r in current if r]
        values = [f"{r.amount} {r.unit}" if r else "—" for r in current]
        previous, issue = _paired_baselines(available, series, annual)
        directions, changes = [], []
        if not issue:
            for row, prior in zip(available, previous, strict=True):
                delta = Decimal(row.amount) - Decimal(prior.amount)
                directions.append("up" if delta > 0 else "down" if delta < 0 else "flat")
                changes.append(_difference(row, prior))
        direction = issue or " / ".join(directions).capitalize()
        left, right = ("—", "—") if issue else changes
        pairs.append(((end, values[0], left, values[1], right, direction), (*available, *previous)))
    return pairs


def _dollars(row):
    return Decimal(row.amount) * (1_000_000 if row.unit == "USD millions" else 1)


class _BalanceChange(NamedTuple):
    opening: Decimal
    closing: Decimal
    change: Decimal
    flow: Decimal
    other: Decimal


def _balance_change(opening, closing, flow):
    """Reconcile one quarter's flow with adjacent balances. The residual has no assigned cause."""
    if (any(r.identity != closing.identity or r.unit not in ("USD", "USD millions")
            for r in (opening, closing, flow))
            or closing.timing != "Quarter end" or opening.series != closing.series
            or flow.timing != "During quarter" or flow.metric == closing.metric
            or (flow.start, flow.end) != (closing.start, closing.end)
            or not _matches_period(opening, closing, annual=False)):
        return None
    with localcontext() as ctx:
        ctx.prec = 80
        start, end, net = map(_dollars, (opening, closing, flow))
        return _BalanceChange(start, end, end - start, net, end - start - net)


def _earlier_balances(opening, flow, sources):
    """Use the preceding close as the next endpoint. Never skip across a gap in either series."""
    for _ in range(3):
        first, problem = _baseline(opening, sources, annual=False)
        prior, issue = _baseline(flow, sources, annual=False)
        if problem or issue or not (change := _balance_change(first, opening, prior)):
            break
        yield first, prior, change
        opening, flow = first, prior


def _balance_trend(st, result, opening, closing, flow, earlier, scope):
    with st.expander("Review earlier balances and net flows"):
        for n, (first, prior, _) in enumerate(earlier, 1):
            for row, label in ((first, "Earlier opening"), (prior, "Earlier flow")):
                st.text(f"{row.metric} · {row.start} to {row.end}")
                _show_source(st, row, f"{label} {n}")
    if not st.checkbox("Include earlier balances and flows for the same business",
                       key=_scope("balance-history", scope, opening, closing, flow, earlier)):
        return
    periods = [(opening, flow, result), *earlier]
    with localcontext() as ctx:
        ctx.prec = 80
        change = result.closing - earlier[-1][2].opening
        net = sum(item.flow for _, _, item in periods)
        rows = [(first.end, prior.end, item.change, item.flow, item.other)
                for first, prior, item in reversed(periods)]
        rows.append((f"{len(periods)} quarters", "Total", change, net, change - net))
        table = [(start, end, *(view.exact_usd(v, signed=True) for v in amounts)) for start, end, *amounts in rows]
    fields = ("Opening date", "Closing date", "Change", "Net flow", "Unexplained change")
    st.html(view._wrap(view._table("Consecutive balance changes", fields, table)))
    run = 0
    for _, _, item in periods:
        if item.change > 0 > item.flow and result.change > 0:
            pattern = "rose despite net outflows"
        elif item.change < 0 < item.flow and result.change < 0:
            pattern = "fell despite net inflows"
        else:
            break
        run += 1
    if run >= 2:
        st.caption(f"The balance {pattern} for {run} consecutive quarters through {closing.end}. "
                   "Which other changes recur in the issuer’s reconciliation?")
    st.caption("Up to four consecutive quarters using the latest saved readings. The total compares the first "
               "opening with the last close. Unexplained changes do not measure investment returns.")


def _opening_corrections(st, result, replays):
    table = []
    reversals = []
    versions = [(f"{figure.label} · {figure.entry.saved_at}", old) for figure, _, old in replays]
    labels = [label for label, _ in versions]
    for label, reading in [*versions, ("Corrected opening", result)]:
        table.append((label, view.exact_usd(reading.opening), view.exact_usd(reading.change, signed=True),
                      view.exact_usd(reading.other, signed=True)))
        if reading.other * result.other < 0:
            reversals.append(label)
    columns = ("Opening available at", "Opening USD", "Balance change", "Unexplained change")
    st.html(view._wrap(view._table("Opening balance corrections since forecast", columns, table)))
    if reversals:
        st.caption("The unexplained change reversed sign with the correction · " + " · ".join(reversals))
    st.caption("Closing balance and net flow stay fixed. Earlier balances were available before each forecast. "
               "This cannot establish which amount you used.")
    index = 0
    if len(labels) > 1:
        index = st.selectbox("Inspect opening balance before forecast", range(len(labels)),
                             format_func=labels.__getitem__, key=_scope("opening-sources", replays))
    _show_source(st, replays[index][1], "Pre-lock opening balance")


def _show_balance_change(st, sources, end, scope, *, show_opening=False, corrections=()):
    current = [r for r in sources if r.end == end and r.unit in ("USD", "USD millions")]
    if len(current) != 2 or {r.timing for r in current} != {"Quarter end", "During quarter"}:
        return
    closing, flow = sorted(current, key=lambda r: r.timing != "Quarter end")
    opening, issue = _baseline(closing, sources, annual=False)
    if issue or not (result := _balance_change(opening, closing, flow)):
        st.caption(f"{issue or 'Check dates'} · Balance changes need an unchanged quarter-end measure at the previous close "
                   "and a flow covering the exact current quarter.")
        return
    if show_opening:
        st.text(f"{opening.metric} · {opening.start} to {opening.end}")
        _show_source(st, opening, "Opening balance")
    replays = []
    for figure, row, interval, prior, corrected in corrections:
        if interval == "QoQ" and row == closing and corrected == opening:
            if previous := _balance_change(prior, closing, flow):
                replays.append((figure, prior, previous))
    st.text(f"Quarter-end balance · {closing.metric}\nQuarterly net flow · {flow.metric}", width="stretch")
    if not st.checkbox("I confirmed this net flow contributes to the balance change for the same business",
                       key=_scope("balance-flow", scope, opening, closing, flow, replays)):
        return
    fields = ("Opening date", "Opening USD", "Closing date", "Closing USD", "Change", "Net flow", "Unexplained change")
    row = (opening.end, view.exact_usd(result.opening), closing.end, view.exact_usd(result.closing),
           *(view.exact_usd(v, signed=True) for v in (result.change, result.flow, result.other)))
    st.html(view._wrap(view._table("Balance change and net flow", fields, [row])))
    if result.change > 0 > result.flow:
        st.caption("The balance rose despite net outflows. Which other changes offset the outflows?")
    elif result.change < 0 < result.flow:
        st.caption("The balance fell despite net inflows. Which other changes outweighed the inflows?")
    st.caption("Unexplained change is closing balance minus opening balance minus net flow. "
               "The remainder can include market moves, transfers, currency effects or rounding. "
               "Check the issuer’s reconciliation before assigning a cause.")
    if replays:
        _opening_corrections(st, result, replays)
    if earlier := tuple(_earlier_balances(opening, flow, sources)):
        _balance_trend(st, result, opening, closing, flow, earlier, scope)


class _MarginPeriod(NamedTuple):
    end: str
    sales: Decimal
    profit: Decimal
    margin: Decimal


def _margin_bridge(sources, revenue, *, annual):
    """Apply the earlier profit margin to the sales change for two owner-designated flows."""
    from src.holdings_expectations import _income_effects

    if len(sources) != 4 or len({r.identity for r in sources}) != 1:
        return None
    if any(r.unit not in ("USD", "USD millions") or r.timing != "During quarter" for r in sources):
        return None
    sales = sorted((r for r in sources if r.metric == revenue), key=lambda r: r.end)
    income = sorted((r for r in sources if r.metric != revenue), key=lambda r: r.end)
    if any(len(pair) != 2 or pair[0].series != pair[1].series or not _matches_period(*pair, annual)
           for pair in (sales, income)):
        return None

    with localcontext() as ctx:
        ctx.prec = 80
        periods = []
        for left, right in zip(sales, income, strict=True):
            total, profit = _dollars(left), _dollars(right)
            if total <= 0 or (left.start, left.end) != (right.start, right.end):
                return None
            periods.append(_MarginPeriod(left.end, total, profit, profit * 100 / total))
        before, after = periods
        places = max(2, -(after.profit - before.profit).normalize().as_tuple().exponent)
        effects = _income_effects(before.sales, before.profit, after.sales, after.profit, places=places)
        return before, after, *effects


def _adjacent_pairs(current, previous):
    """Require continuity in both the target quarters and the two comparison quarters."""
    return (len(current) == len(previous) == 4
            and all(prior.identity == later.identity and prior.series == later.series
                    and _matches_period(prior, later, annual=False)
                    for prior, later in zip(previous, current, strict=True)))


def _earlier_margins(current, history, revenue, *, annual):
    for earlier in history:
        if not _adjacent_pairs(current, earlier):
            break
        bridge = _margin_bridge(earlier, revenue, annual=annual)
        if not bridge:
            break
        yield earlier, bridge
        current = earlier


def _margin_trend(st, sources, result, previous, scope):
    with st.expander("Review sources for earlier profit margins"):
        seen = set(sources)
        for records, _ in previous:
            for row in records:
                if row not in seen:
                    seen.add(row)
                    st.text(f"{row.metric} · {row.start} to {row.end}")
                    _show_source(st, row, f"Earlier margin source {len(seen) - len(sources)}")
    if not st.checkbox("Include earlier quarters with the same business scope", key=_scope(scope, result, previous)):
        return
    series = [result, *(item for _, item in previous)]
    run = 0
    for before, after, *_ in series:
        if after.sales <= before.sales or after.margin >= before.margin:
            break
        run += 1
    rows = [(before.end, after.end, scenario_rate(before.margin), scenario_rate(after.margin),
             scenario_rate(after.margin - before.margin, " pp"), view.exact_usd(growth, signed=True),
             view.exact_usd(margin, signed=True)) for before, after, growth, margin in reversed(series)]
    columns = ("Baseline end", "Quarter end", "Earlier margin", "Later margin", "Change", "Revenue effect", "Margin effect")
    st.html(view._wrap(view._table("Consecutive quarterly margin changes", columns, rows)))
    if run >= 2:
        st.caption(f"Revenue rose while margin fell in {run} consecutive comparisons ending {result[1].end}. "
                   "Check whether costs or the sales mix changed over the same periods.")
    st.caption("These comparisons can share a quarter. Read each change separately. "
               "A missing period or definition change breaks the sequence.")


def _show_margin_bridge(st, sources, scope, annual, *, revenue=None, replays=(), history=()):
    if len(sources) != 4 or any(r.unit not in ("USD", "USD millions") or r.timing != "During quarter"
                                for r in sources):
        return
    names = list(dict.fromkeys(r.metric for r in sources))
    if len(names) != 2:
        return
    scope = _scope("profit-margin", scope, annual, sources, replays)
    if revenue is None:
        revenue = st.selectbox("Revenue measure for margin", names, index=None, key=scope + "-revenue",
                               placeholder="Choose revenue only if the other measure is profit")
    if not revenue:
        return
    profit = next(name for name in names if name != revenue)
    result = _margin_bridge(sources, revenue, annual=annual)
    if not result:
        st.caption("Margins need positive sales in both periods, matching dates and unchanged definitions.")
        return
    st.text(f"Profit · {profit}\nRevenue · {revenue}", width="stretch")
    if not st.checkbox("I confirmed revenue and profit cover the same business in both quarters",
                       key=_scope(scope, revenue)):
        return
    before, after, growth, margin = result
    columns = ("Quarter end", revenue + " · USD", profit + " · USD", "Profit margin")
    rows = [(r.end, view.exact_usd(r.sales), view.exact_usd(r.profit), scenario_rate(r.margin))
            for r in (before, after)]
    st.html(view._wrap(view._table("Quarterly profit margins", columns, rows)))
    with localcontext() as ctx:
        ctx.prec = 80
        delta = after.margin - before.margin
        lead = ("Sales and profit rose while margin fell" if delta < 0 and after.sales > before.sales
                and after.profit > before.profit else "Margin change")
        st.caption(f"{lead} · {scenario_rate(delta, ' pp')}")
        st.text(f"Revenue effect · {view.exact_usd(growth, signed=True)}\n"
                f"Margin effect · {view.exact_usd(margin, signed=True)}\n"
                f"Profit change · {view.exact_usd(after.profit - before.profit, signed=True)}", width="stretch")
        if replays:
            _margin_corrections(st, result, replays)
        if earlier := tuple(_earlier_margins(sources, history, revenue, annual=annual)):
            _margin_trend(st, sources, result, earlier, _scope(scope, revenue))
    st.caption("The revenue effect uses the earlier margin. The remaining profit change includes rounding. "
               "These calculations use your private readings. Pricing, costs and mix need separate evidence.")


class _UnitPeriod(NamedTuple):
    end: str
    quantity: Decimal
    dollars: Decimal
    per_unit: Decimal


class _UnitBridge(NamedTuple):
    money: str
    activity: str
    periods: list[_UnitPeriod]
    volume_effect: Decimal
    unit_effect: Decimal
    change: Decimal


def _unit_bridge(sources, *, annual):
    """Separate volume and average dollars per unit on one aligned pair of quarterly flows."""
    if len(sources) != 4 or len({row.identity for row in sources}) != 1:
        return None
    if any(row.timing != "During quarter" for row in sources):
        return None
    money = [r for r in sources if r.unit in ("USD", "USD millions")]
    units = [r for r in sources if r.unit in ("Count", "Units in millions")]
    if len(money) != 2 or len(units) != 2 or money[0].metric == units[0].metric:
        return None
    if any(new.series != old.series or not _matches_period(old, new, annual) for new, old in (money, units)):
        return None
    with localcontext() as ctx:
        ctx.prec = 80
        rows = []
        for amount, activity in zip(reversed(money), reversed(units), strict=True):
            if (amount.start, amount.end) != (activity.start, activity.end):
                return None
            dollars = Decimal(amount.amount) * (1_000_000 if amount.unit == "USD millions" else 1)
            count = Decimal(activity.amount) * (1_000_000 if activity.unit == "Units in millions" else 1)
            if count <= 0:
                return None
            rows.append(_UnitPeriod(amount.end, count, dollars, dollars / count))
        before, after = rows
        change = after.dollars - before.dollars
        # Preserve finer-than-cent changes and assign any rounding residual to the second step.
        digits = max(2, -change.normalize().as_tuple().exponent)
        volume = round((after.quantity - before.quantity) * before.dollars / before.quantity, digits)
        return _UnitBridge(money[0].metric, units[0].metric, rows, volume, change - volume, change)


def _preceding_unit_bridge(current, previous, *, annual):
    """Both target quarters and their baselines must be consecutive on the same business definitions."""
    if not _adjacent_pairs(current, previous):
        return None
    return _unit_bridge(previous, annual=annual)


def _show_unit_bridge(st, sources, scope, annual, previous, *, replays=()):
    result = _unit_bridge(sources, annual=annual)
    if not result:
        return
    prior = _preceding_unit_bridge(sources, previous, annual=annual)
    if prior:
        with st.expander("Review earlier dollars and activity counts"):
            for n, row in enumerate(previous, 1):
                if row not in sources:
                    st.text(f"{row.metric} · {row.start} to {row.end}")
                    _show_source(st, row, f"Earlier per-unit source {n}")
    st.caption("Use dollars per unit only when the dollar amount covers the activity you counted. "
               "Check the two definitions and source excerpts above.")
    if not st.checkbox("Compare these measures as dollars per unit",
                       key=_scope(scope, annual, sources, previous, replays)):
        return
    with localcontext() as ctx:
        ctx.prec = 80
        _unit_tables(st, result, prior, replays)
    return result


def _flat_dollars(bridge):
    """Hold the later dollars per unit fixed and solve for the earlier dollar total."""
    before, after = bridge.periods
    if min(before.dollars, after.dollars) <= 0:
        return None
    with localcontext() as ctx:
        ctx.prec = 80
        numerator = before.dollars * after.quantity
        denominator = after.dollars * before.quantity
        required = numerator / after.dollars
        growth = 100 * (numerator - denominator) / denominator
        actual = 100 * (after.quantity - before.quantity) / before.quantity
        # Preserve the sign even when the two growth rates round to the same number.
        gap = 100 * after.quantity * (after.dollars - before.dollars) / denominator
        units = "<0.01" if required < Decimal("0.01") else f"{required:,.2f}"
        return units, scenario_rate(growth), scenario_rate(actual), scenario_rate(gap, " pp")


def _activity_comparisons(st, result, prior, replays):
    if not (current := _flat_dollars(result)):
        return
    rows = []

    def add(label, bridge, figures):
        start, end = bridge.periods
        rows.append((label, f"{start.end} → {end.end}", *figures))

    if prior and (previous := _flat_dollars(prior)):
        add("Earlier comparison", prior, previous)
    for figure, _, bridge in replays:
        if historical := _flat_dollars(bridge):
            add(f"Before {figure.label} lock · {figure.entry.saved_at}", bridge, historical)
    add("Latest readings", result, current)
    fields = ("Basis", "Quarter ends", "Units for flat dollars", "Required change", "Actual change", "Gap")
    st.html(view._wrap("<details><summary>How much activity would have kept total dollars flat?</summary>"
                       + view._table("Activity needed to match earlier dollars", fields, rows)
                       + "<small>Divide earlier dollars by the later average dollars per unit. Both changes use "
                       "the earlier activity count. The gap is actual minus required, before rounding. "
                       "Only positive dollar totals qualify. Fractional units illustrate the historical comparison. "
                       "The calculation assumes the same mix and makes no forecast.</small></details>"))


def _unit_tables(st, result, prior, replays):
    money, units, rows, volume, rate, change = result
    rates = {p.per_unit for bridge in (result, prior) if bridge for p in bridge.periods}
    rates.update(bridge.periods[0].per_unit for _, _, bridge in replays)
    rates.add(Decimal(0))
    for digits in (6, 10, 14):
        if len({round(v, digits) for v in rates}) == len(rates):
            break
    else:
        st.caption("Rounding hides a difference in dollars per unit. Directions use the unrounded amounts.")

    def price(value):
        if value and not round(value, digits):
            return ("−" if value < 0 else "") + f"${abs(value):.6g}"
        return view.exact_usd(round(value, digits))

    fields = ("Quarter end", units + " · units", money + " · USD", "USD per unit")
    table = [(end, f"{count.normalize():,f}", view.exact_usd(total), price(avg))
             for end, count, total, avg in rows]
    st.html(view._wrap(view._table("Volume and dollars per unit", fields, table)))
    st.text(f"Volume effect · {view.exact_usd(volume, signed=True)}\n"
            f"Dollars per unit effect · {view.exact_usd(rate, signed=True)}\n"
            f"Total change · {view.exact_usd(change, signed=True)}", width="stretch")
    st.caption("First change volume at the earlier dollars per unit. The remainder reflects the change in "
               "dollars per unit at current volume, including rounding. Mix and scope can affect this average. "
               "It cannot establish a change in selling prices.")
    _activity_comparisons(st, result, prior, replays)
    if replays:
        _show_unit_replays(st, result, replays, price)
    if not prior:
        return
    comparisons = []
    for bridge in (prior, result):
        start, end = bridge.periods
        effects = bridge.volume_effect, bridge.unit_effect, bridge.change
        comparisons.append((start.end, end.end, price(start.per_unit), price(end.per_unit),
                            *(view.exact_usd(v, signed=True) for v in effects)))
    fields = ("Base end", "Quarter end", "Earlier USD/unit", "Later USD/unit", "Volume effect",
              "USD/unit effect", "Total change")
    st.html(view._wrap(view._table("Consecutive per-unit comparisons", fields, comparisons)))
    if all(b.change > 0 and b.periods[1].per_unit < b.periods[0].per_unit for b in (prior, result)):
        st.caption("Total dollars rose while dollars per unit fell in both comparisons. "
                   "Which activity or mix changes could explain the lower average?")
    st.caption("The two comparisons can share a quarter. Read each change separately.")


def _compare(st, company, key, metric, names, scope, *, root, guides, now):
    if len(names) < 2:
        return
    second = st.selectbox("Compare with another measure", [m for m in names if m != metric], index=None,
                          placeholder="Choose a second measure", key=scope + "-compare")
    if not second:
        return
    scale = st.radio("Compare changes against", ("Prior quarter", "Same quarter last year"),
                     key=scope + "-interval", horizontal=True)
    pairs = _paired_changes(company, key, metric, second, annual=scale == "Same quarter last year")
    columns = ("Quarter end", metric, "Change", second, "Change", "Direction in column order")
    st.html(view._wrap(view._table("Paired operating changes", columns, [fields for fields, _ in pairs])))
    st.caption("Up to four recent quarter ends. Each measure uses its own unit. Both comparisons need the "
               "same fiscal windows. Check whether changes in volume, pricing or mix could explain a divergence.")
    with st.expander("Check the sources behind both changes"):
        index = st.selectbox("Inspect pair ending", range(len(pairs)), format_func=lambda n: pairs[n][0][0],
                             key=_scope(scope, second, scale))
        for n, row in enumerate(pairs[index][1], 1):
            st.text(f"{row.metric} · {row.start} to {row.end}")
            _show_source(st, row, f"Comparison source {n}")
    history = [sources for _, sources in pairs[index + 1:]]
    annual = scale == "Same quarter last year"
    if not annual:
        end = pairs[index][0][0]
        readings = {(r.metric, r.end): r for r in company if r.metric in (metric, second) and r.end <= end}
        _show_balance_change(st, readings.values(), end, scope)
    _show_margin_bridge(st, pairs[index][1], scope, annual, history=history)
    sources = pairs[index][1]
    bridge = _show_unit_bridge(st, sources, scope, annual, history[0] if history else ())
    if bridge and index == 0 and bridge.periods[-1].dollars > 0:
        from src.holdings_unit_targets import render_targets
        render_targets(st, root, bridge, sources, guides, now, _scope(scope, sources, annual))


def _show_source(st, row, version):
    st.text(f"{version} · {row.amount} {row.unit} · {row.timing}\n{row.definition}\n{row.excerpt}",
            width="stretch")
    st.caption(f"Published {row.published} · Saved {row.saved_at}")
    st.link_button(f"Open {row.ticker} source dated {row.published} · {version}", row.source,
                   key=_scope("source", row, version))


def _history(st, active, scope):
    versions = {}
    for row in active:
        versions.setdefault(row.end, []).append(row)
    current = [versions[end][-1] for end in sorted(versions, reverse=True)]
    table = [(f"{r.start} to {r.end}", r.amount, r.unit, r.timing, _change(r, current, annual=False),
              _change(r, current, annual=True), r.published, len(versions[r.end])) for r in current]
    st.html(view._wrap(view._table("Operating measure history",
            ("Period", "Value", "Unit", "Timing", "QoQ", "YoY", "Published", "Versions"), table)))
    st.caption("Changes use the latest version of each comparable quarter. Percent measures show percentage "
               "points (pp). Growth rates require a positive baseline. A dash means no matching period.")
    selected = st.selectbox("Review quarter ending", [r.end for r in current], key=scope + "-quarter")
    records = versions[selected]
    for n, record in reversed(list(enumerate(records, 1))):
        _show_source(st, record, f"Version {n} of {len(records)}")
    return records[-1]


def _as_of(rows, key, end, cutoff, *, strict=False):
    """Choose versions after applying the time boundary to the ordered correction history."""
    series = {}
    for row in rows:
        if row.identity != key or row.end > end:
            continue
        saved = _utc_timestamp(row.saved_at)
        if saved < cutoff or (not strict and saved == cutoff):
            series.setdefault(row.metric, {})[row.end] = row
    return series


def _corrections(rows, key, period, figures, current, latest):
    for figure in figures:
        entry = figure.entry
        if (entry.ticker, entry.sec_cik) != key or (entry.start, entry.end) != (period.start, period.end):
            continue
        lock = _utc_timestamp(entry.saved_at)
        original = _as_of(rows, key, period.end, lock, strict=True)
        tied = {(r.metric, r.end) for r in rows if r.identity == key and _utc_timestamp(r.saved_at) == lock}
        for row in current:
            for annual, interval in ((False, "QoQ"), (True, "YoY")):
                before, _ = _baseline(row, original.get(row.metric, {}).values(), annual)
                after, _ = _baseline(row, latest[row.metric].values(), annual)
                # A tied timestamp cannot establish which information was available first.
                if (not before or not after or (before.start, before.end) != (after.start, after.end)
                        or (row.metric, before.end) in tied
                        or not _utc_timestamp(before.saved_at) < lock < _utc_timestamp(after.saved_at)
                        or (before.series == after.series and Decimal(before.amount) == Decimal(after.amount))):
                    continue
                yield figure, row, interval, before, after


def _render_corrections(st, changes):
    if not changes:
        return

    def direction(row, base):
        delta = Decimal(row.amount) - Decimal(base.amount)
        return "up" if delta > 0 else "down" if delta < 0 else "flat"

    table, labels = [], []
    for figure, row, interval, before, after in changes:
        deltas = [_difference(row, base) if base.series == row.series else "Basis changed"
                  for base in (before, after)]
        trend = "—" if "Basis changed" in deltas else (
            f"{direction(row, before).capitalize()} → {direction(row, after)}")
        label = f"{figure.label} · {figure.locked}"
        labels.append(f"{label} · {row.metric} · {interval}")
        table.append((label, row.metric, f"{row.amount} {row.unit}", f"{interval} · {before.end}",
                      *deltas, trend))
    with st.expander("How corrections changed the comparison"):
        st.caption("The current quarter stays fixed. Compare it with your earlier transcription available "
                   "before each forecast and then with the corrected version. This cannot tell us which "
                   "figures you used or why the result differed from your estimate.")
        st.html(view._wrap(view._table("Corrections since forecast",
                ("Estimate locked", "Measure", "Current", "Baseline", "Change vs pre-lock", "Change vs corrected",
                 "Direction"), table)))
        index = st.selectbox("Inspect the two baseline versions", range(len(changes)), format_func=labels.__getitem__,
                             key=_scope("corrections", changes))
        figure, row, interval, before, after = changes[index]
        st.text(f"{row.metric} · {before.start} to {before.end} · {figure.label} locked {figure.entry.saved_at}")
        _show_source(st, before, "Before lock")
        _show_source(st, after, "Corrected baseline")


def _earlier_pairs(rows, figures, sources, annual):
    """Keep the selected outcome fixed and reconstruct both earlier inputs at each verified lock."""
    current, corrected = sources[:2], sources[2:]
    period = current[0]
    if not figures:
        return
    latest = max(_utc_timestamp(r.saved_at) for r in corrected)
    metrics = {r.metric for r in corrected}
    # A save at the lock instant is ambiguous even if a later correction superseded it.
    saves = {_utc_timestamp(r.saved_at) for r in rows if r.identity == period.identity
             and r.end == corrected[0].end and r.metric in metrics}
    for figure in figures:
        entry = figure.entry
        if ((entry.ticker, entry.sec_cik) != period.identity
                or (entry.start, entry.end) != (period.start, period.end)):
            continue
        lock = _utc_timestamp(entry.saved_at)
        if lock in saves or latest <= lock:
            continue
        original = _as_of(rows, period.identity, period.end, lock, strict=True)
        previous, issue = _paired_baselines(current, original, annual)
        if issue or previous[0].end != corrected[0].end or previous[0].start != corrected[0].start:
            continue
        if all(Decimal(old.amount) == Decimal(new.amount) for old, new in zip(previous, corrected, strict=True)):
            continue
        yield figure, previous


def _unit_replays(rows, figures, sources, annual):
    for figure, previous in _earlier_pairs(rows, figures, sources, annual):
        before = _unit_bridge(sources[:2] + previous, annual=annual)
        if before:
            yield figure, previous, before


def _show_unit_replays(st, result, replays, price):
    st.markdown("**Did a baseline correction change the trend?**")
    st.caption("The current quarter stays fixed. Earlier values come from your private records saved before "
               "each forecast. This comparison cannot tell which inputs you used or explain a forecast miss.")
    labels = [f"{figure.label} · {figure.entry.saved_at}" for figure, _, _ in replays]
    bridges = [bridge for _, _, bridge in replays]
    table = []
    for label, bridge in zip([*labels, "Corrected baseline"], [*bridges, result], strict=True):
        earlier, later = bridge.periods
        trend = "Up" if later.per_unit > earlier.per_unit else "Down" if later.per_unit < earlier.per_unit else "Flat"
        table.append((label, price(earlier.per_unit), price(later.per_unit), trend,
                      view.exact_usd(bridge.volume_effect, signed=True), view.exact_usd(bridge.unit_effect, signed=True)))
    fields = ("Baseline available at", "Earlier USD/unit", "Current USD/unit", "Direction", "Volume effect",
              "USD/unit effect")
    st.html(view._wrap(view._table("Dollars per unit since forecast", fields, table)))
    index = 0
    if len(labels) > 1:
        index = st.selectbox("Inspect sources before forecast", range(len(labels)), format_func=labels.__getitem__,
                             key=_scope("unit-sources", replays))
    for n, row in enumerate(replays[index][1], 1):
        st.text(f"{row.metric} · {row.start} to {row.end}")
        _show_source(st, row, f"Pre-lock measure {n}")


def _margin_corrections(st, result, replays):
    labels = [f"{figure.label} · {figure.entry.saved_at}" for figure, _, _ in replays]
    corrected = result[1].margin - result[0].margin
    rows, reversals = [], []
    for label, (before, after, sales, margin) in zip(
            [*labels, "Corrected baseline"], [*(bridge for _, _, bridge in replays), result], strict=True):
        delta = after.margin - before.margin
        if delta * corrected < 0:
            reversals.append(label)
        rows.append((label, scenario_rate(before.margin), scenario_rate(after.margin), scenario_rate(delta, " pp"),
                     view.exact_usd(sales, signed=True), view.exact_usd(margin, signed=True)))
    columns = ("Baseline available at", "Earlier margin", "Current margin", "Change", "Revenue effect", "Margin effect")
    st.html(view._wrap(view._table("Profit margins since forecast", columns, rows)))
    if reversals:
        st.caption("The margin direction reverses with the corrected baseline · " + " · ".join(reversals))
    st.caption("The current quarter stays fixed. Earlier readings come from records saved strictly before each "
               "forecast. They cannot establish which figures you relied on.")
    index = 0
    if len(labels) > 1:
        index = st.selectbox("Inspect margin sources before forecast", range(len(labels)), format_func=labels.__getitem__,
                             key=_scope("margin-sources", replays))
    for n, row in enumerate(replays[index][1], 1):
        st.text(f"{row.metric} · {row.start} to {row.end}")
        _show_source(st, row, f"Pre-lock margin source {n}")


def _quarter_balance(st, series, sources, scope, changes):
    usd = {r.metric: r for r in sources if r.unit in ("USD", "USD millions")}
    balances = [name for name, row in usd.items() if row.timing == "Quarter end"]
    flows = [name for name, row in usd.items() if row.timing == "During quarter"]
    if not balances or not flows:
        return
    with st.expander("How much of the balance change came from net flows?"):
        balance = st.selectbox("Quarter-end balance", balances, index=None, key=scope + "-balance")
        if not balance:
            return
        flow = st.selectbox("Quarterly net flow", flows, index=None, key=_scope(scope, balance, "flow"),
                            placeholder="Choose a net flow only if it contributes to this balance")
        if flow:
            readings = (*series[balance].values(), *series[flow].values())
            _show_balance_change(st, readings, usd[balance].end, scope, show_opening=True, corrections=changes)


def _quarter_history(series, current, annual):
    """Use the same earlier pairs as Financials, bounded by the selected filing quarter."""
    first, second = current
    rows = (r for name in (first.metric, second.metric) for r in series[name].values() if r.end <= first.end)
    pairs = _paired_changes(rows, first.identity, first.metric, second.metric, annual=annual)
    return [sources for _, sources in pairs[1:]]


def _quarter_margin(st, series, sources, scope, rows, figures):
    flows = {r.metric: r for r in sources if r.timing == "During quarter" and r.unit in ("USD", "USD millions")}
    if len(flows) < 2:
        return
    with st.expander("What drove the change in quarterly profit?"):
        revenue = st.selectbox("Revenue measure for margin", list(flows), index=None, key=scope + "-revenue")
        if not revenue:
            return
        profit = st.selectbox("Profit measure for margin", [m for m in flows if m != revenue], index=None,
                              key=_scope(scope, revenue, "profit"))
        if not profit:
            return
        annual = st.radio("Compare this margin with", ("Prior quarter", "Same quarter last year"),
                          horizontal=True, key=_scope(scope, revenue, profit, "margin")) == "Same quarter last year"
        current = (flows[revenue], flows[profit])
        previous, issue = _paired_baselines(current, series, annual)
        if issue:
            st.caption(f"{issue} · Check both measures and their prior periods in Financials.")
            return
        for n, row in enumerate(previous, 1):
            st.text(f"{row.metric} · {row.start} to {row.end}")
            _show_source(st, row, f"Margin baseline {n}")
        selected = current + previous
        replays = []
        for figure, earlier in _earlier_pairs(rows, figures, selected, annual):
            if bridge := _margin_bridge(current + earlier, revenue, annual=annual):
                replays.append((figure, earlier, bridge))
        history = _quarter_history(series, current, annual)
        _show_margin_bridge(st, selected, scope, annual, revenue=revenue, replays=replays, history=history)


def _quarter_units(st, series, sources, scope, rows, figures):
    flows = {r.metric: r for r in sources if r.timing == "During quarter"}
    amounts = [m for m, r in flows.items() if r.unit in ("USD", "USD millions")]
    volumes = [m for m, r in flows.items() if r.unit in ("Count", "Units in millions") and Decimal(r.amount) > 0]
    if not amounts or not volumes:
        return
    with st.expander("What drove the change in quarterly dollars?"):
        metric = st.selectbox("Quarterly dollar measure", amounts, index=None, key=scope + "-money")
        if not metric:
            return
        activity = st.selectbox("Quarterly activity measure", volumes, index=None, key=_scope(scope, metric, "activity"))
        if not activity:
            return
        annual = st.radio("Compare this operating pair with", ("Prior quarter", "Same quarter last year"),
                          horizontal=True, key=_scope(scope, metric, activity, "interval")) == "Same quarter last year"
        current = (flows[metric], flows[activity])
        previous, issue = _paired_baselines(current, series, annual)
        if issue:
            st.caption(f"{issue} · Check both measures and their prior periods in Financials.")
            return
        if Decimal(previous[1].amount) <= 0:
            st.caption("A positive activity count is needed in both quarters.")
            return
        for n, row in enumerate(previous, 1):
            st.text(f"{row.metric} · {row.start} to {row.end}")
            _show_source(st, row, f"Baseline measure {n}")
        selected = current + previous
        replays = tuple(_unit_replays(rows, figures, selected, annual))
        history = _quarter_history(series, current, annual)
        _show_unit_bridge(st, selected, scope, annual, history[0] if history else (), replays=replays)


def render_quarter_measures(st, root, key, period, accepted, now, comparison=None, *, profile_revision, evidence):
    """Present today's owner readings alongside the exact checked quarter, outside forecast evaluation."""
    try:
        rows, revision = load_readings(root)
    except (ValueError, OSError, RecursionError):
        st.warning("Cannot verify private operating measures. The filing comparison remains available.")
        return
    series = _as_of(rows, key, period.end, now)
    table, sources = [], []
    for name, quarters in series.items():
        row = quarters.get(period.end)
        if not row or row.start != period.start:
            continue
        saved = _utc_timestamp(row.saved_at)
        timing = "Saved before filing" if saved < accepted else (
            "Saved after filing" if saved > accepted else "Saved at acceptance")
        history = quarters.values()
        table.append((name, row.amount, row.unit, row.timing, _change(row, history, annual=False),
                      _change(row, history, annual=True), row.published, timing))
        sources.append(row)
    guidance, _ = guidance_history(st, root)
    if guidance:
        reviews, closed = [], {}
        for review in comparisons(guidance, rows, key, now):
            target = review.versions[0]
            if (target.start, target.end) == (period.start, period.end):
                reviews.append(review)
            # A closed target straddling this quarter end makes its dates ambiguous.
            if target.start <= period.end and target.end < now.date().isoformat():
                closed.setdefault(target.metric, []).append(review)
        render_comparisons(st, reviews, screen="results", figures=comparison.figures if comparison else (), closed=closed)
        for review in reviews:
            window = closed.get(review.versions[0].metric, ())
            if window and window[0] is review:
                render_execution_pattern(st, window, prior_sources=True)
        _missing_result(st, root, key, period, now, reviews, profile_revision, revision, evidence)
    if not sources:
        return
    st.markdown("**My quarterly measures**")
    st.caption("Private transcriptions for this exact period. Changes use the latest saved versions, including "
               "corrections. Timing compares when you saved this value with SEC acceptance. "
               "These figures do not verify results or settle forecasts.")
    st.html(view._wrap(view._table("My quarterly measures",
            ("Measure", "Value", "Unit", "Timing", "QoQ", "YoY", "Published", "Entry"), table)))
    with st.expander("Check measure definitions and source wording"):
        for n, row in enumerate(sources, 1):
            st.text(row.metric)
            _show_source(st, row, f"Measure {n}")
    scope = _scope("post-units", profile_revision, key, period.start, period.end, evidence, revision)
    figures = comparison.figures if comparison else ()
    _quarter_units(st, series, sources, scope, rows, figures)
    _quarter_margin(st, series, sources, scope, rows, figures)
    changes = list(_corrections(rows, key, period, figures, sources, series))
    _quarter_balance(st, series, sources, scope, changes)
    _render_corrections(st, changes)


def _definition(st, basis, prefix):
    definition = st.text_input("Definition and business scope", value=basis.definition if basis else "",
                               key=prefix + "-definition", max_chars=240,
                               help="Keep identical wording when the issuer uses the same definition.").strip()
    left, right = st.columns(2)
    unit = left.selectbox("Unit", UNITS, index=UNITS.index(basis.unit) if basis else 0, key=prefix + "-unit")
    timing = right.selectbox("Measurement timing", TIMINGS, index=TIMINGS.index(basis.timing) if basis else 0,
                             key=prefix + "-timing")
    return definition, unit, timing


def _source_fields(st, prefix):
    excerpt = st.text_input("Exact source wording", key=prefix + "-words", max_chars=360).strip()
    source = st.text_input("Issuer document URL", key=prefix + "-url", max_chars=600).strip()
    return excerpt, source


def _guidance_entry(st, key, metric, versions, template, scope, now):
    st.caption("Use a management statement published before quarter end. Enter equal bounds for a single "
               "target. Use 12.5 for 12.5 percent. A revision keeps the original definition and dates.")
    latest = {v.end: v for v in versions}
    choice = st.selectbox("Guidance to revise", [None, *sorted(latest, reverse=True)],
                          format_func=lambda day: day or "New quarter", key=scope + "-revise") if latest else None
    prior = latest.get(choice)
    prefix = _scope(scope, metric, choice)
    if prior:
        definition, unit, timing = prior.definition, prior.unit, prior.timing
        start, end = prior.start, prior.end
        st.text(f"{start} to {end} · {prior.interval} · {unit} · {timing}\n{definition}\n"
                f"Last published {prior.published} · {prior.excerpt}", width="stretch")
    else:
        definition, unit, timing = _definition(st, template, prefix)
        left, right = st.columns(2)
        start = left.date_input("Period starts", None, key=prefix + "-start")
        end = right.date_input("Period ends", None, key=prefix + "-end")
        if str(end) in latest:
            st.warning("Choose the existing guidance above to revise or withdraw it.")
            return
    if not all((metric, definition, start, end)):
        return
    prefix = _scope(prefix, definition, unit, timing, str(start), str(end))
    withdraw = bool(prior and not prior.withdrawn and st.checkbox("Management withdrew this guidance",
                                                                  key=prefix + "-withdraw"))
    low = high = ""
    if not withdraw:
        left, right = st.columns(2)
        low = left.text_input("Lower bound", key=prefix + "-low", max_chars=24).strip()
        high = right.text_input("Upper bound", key=prefix + "-high", max_chars=24).strip()
    prefix = _scope(prefix, withdraw)
    published = st.date_input("Source publication date", None, max_value=now.date(), key=prefix + "-date")
    excerpt, source = _source_fields(st, prefix)
    if not all((published, excerpt, source)) or not withdraw and not (low and high):
        return
    try:
        draft = MeasureGuidance(*key, metric, definition, unit, timing, str(start), str(end), low, high,
                                withdraw, str(published), excerpt, source, now.isoformat())
        _validate_guidance((*versions, draft))
    except (ValueError, TypeError):
        st.warning("Check the fiscal quarter, bounds, unit and public HTTPS document. The source must be "
                   "published before quarter end and later than any earlier version for this period.")
        return
    st.text(f"{key[0]} · {metric} · {start} to {end}\n{definition}\nGuidance · {draft.interval} · {unit} · {timing}"
            f"\n{excerpt}\nPublished {published} · {source}", width="stretch")
    if draft.end <= now.date().isoformat():
        st.caption("This entry is retrospective. It will stay separate from guidance saved before quarter end.")
    return draft


def _entry(st, key, metric, active, selected, scope, now, template, versions, *, reuse=None):
    correcting = selected and st.radio("Operating entry", ("Add quarter", "Correct selected quarter"),
                                       horizontal=True, key=scope + "-action") == "Correct selected quarter"
    if not correcting and versions and not reuse:
        recorded = {r.end for r in active}
        latest = {v.end: v for v in versions}
        choices = sorted((end for end, v in latest.items() if not v.withdrawn
                          and end < now.date().isoformat() and end not in recorded), reverse=True)
        if choices:
            choice = st.selectbox("Use a period from guidance", [None, *choices],
                                  format_func=lambda x: f"{latest[x].start} to {x}" if x else "Enter dates manually",
                                  key=scope + "-reuse")
            if choice in choices:
                reuse = template = latest[choice]
    prefix = _scope(scope, metric, selected.end if correcting else None, reuse)
    definition, unit, timing = _definition(st, selected if correcting else template, prefix)
    if correcting:
        start, end = selected.start, selected.end
        st.caption(f"Correction for {start} to {end}. All previous versions stay available.")
    elif reuse:
        start, end = reuse.start, reuse.end
        st.caption("Check that the result uses this definition, unit and timing. Enter the value and source "
                   "from the results document.")
    else:
        left, right = st.columns(2)
        start = left.date_input("Period starts", None, max_value=now.date(), key=prefix + "-start")
        end = right.date_input("Period ends", None, max_value=now.date(), key=prefix + "-end")
        if any(r.end == str(end) for r in active):
            st.warning("Select this quarter above and choose Correct selected quarter.")
            return
    if not all((metric, definition, start, end)):
        return
    guide = next((g for g in reversed(versions) if g.end == str(end)), None)
    if guide and (guide.start != str(start) or guide.series != (metric, definition, unit, timing)):
        st.warning(f"This reading differs from guidance for {guide.start} to {guide.end} "
                   f"({guide.unit}, {guide.timing}). Check the definition and dates. "
                   "You can save the reading separately, but the comparison will be withheld.")
    prefix = _scope(prefix, definition, unit, timing, start, end)
    left, right = st.columns(2)
    published = left.date_input("Source publication date", None, max_value=now.date(), key=prefix + "-date")
    amount = right.text_input("Value in selected unit", key=prefix + "-amount", max_chars=24,
                              help="Use 12.5 for 12.5 percent. Omit commas and currency signs.").strip()
    excerpt, source = _source_fields(st, prefix)
    if not all((published, amount, excerpt, source)):
        return
    try:
        draft = BusinessReading(*key, metric, definition, unit, timing, str(start), str(end), amount,
                                str(published), excerpt, source, now.isoformat())
        _validate((*active, draft))
    except (ValueError, TypeError):
        st.warning("Check the quarter, numeric value and public HTTPS document. Publication must be on or "
                   "after quarter end. Corrections need changed content and cannot predate the prior source.")
        return
    st.text(f"{key[0]} · {metric} · {start} to {end}\n{definition}\n{amount} {unit} · {timing}\n"
            f"{excerpt}\nPublished {published} · {source}", width="stretch")
    return draft, reuse


def _confirm(st, root, scope, draft, profile_revision, revision, guide=None):
    guiding = isinstance(draft, MeasureGuidance)
    label = "measure guidance" if guiding else "operating measure"
    prompt = ("I checked the guidance, dates, definition and source" if guiding else
              "I checked the period, definition, value and source")
    receipt = _scope(scope, dict(asdict(draft), saved_at=draft.saved_at[:10]))
    reviewed = st.checkbox(prompt, key=receipt + "-review")
    if st.button("Save " + label, key=receipt + "-save", disabled=not reviewed) and reviewed:
        try:
            if guiding:
                save_measure_guidance(root, draft, profile_revision=profile_revision, revision=revision)
            else:
                save_reading(root, draft, profile_revision=profile_revision, revision=revision, guide=guide)
        except (OSError, ValueError, RecursionError):
            st.warning("Could not verify the save. Check the holding, guidance and measure before retrying.")
            return
        return label


def _missing_result(st, root, key, period, now, reviews, profile_revision, revision, evidence):
    pending = {r.versions[-1].metric: r for r in reviews if not r.reading and not r.versions[-1].withdrawn}
    if not pending or period.end >= now.date().isoformat():
        return
    scope = _scope("post", key, profile_revision, revision, evidence, period.accession, pending)
    name = st.selectbox("Enter a missing operating result", [None, *pending], key=scope + "-choose",
                        format_func=lambda s: s or "Choose a measure")
    if name not in pending:
        return
    versions = pending[name].versions
    guide = versions[-1]
    st.caption(f"{key[0]} · {guide.start} to {guide.end} · Private transcription for this quarter only.")
    entry = _entry(st, key, name, (), None, scope, now, guide, versions, reuse=guide)
    if entry and _confirm(st, root, scope, entry[0], profile_revision, revision, guide):
        st.rerun()


def render_business_history(st, issuers, profile, root, now):
    if not st.checkbox("Track a company measure across quarters", key="hp-business-measures"):
        return
    st.caption("Private transcriptions from issuer documents. Enter a single quarter or a quarter-end value. "
               "Keep guidance separate from results and exclude year-to-date totals. These entries are "
               "separate from verified SEC figures.")
    try:
        rows, revision = load_readings(root)
    except (ValueError, OSError, RecursionError):
        st.warning("Cannot verify your operating measures. The saved history is unchanged.")
        return
    key = st.selectbox("Company for operating measures", [(i.ticker, i.sec_cik) for i in issuers],
                       format_func=lambda k: k[0], key=_scope(profile.revision, "company"))
    guidance, guide_revision = guidance_history(st, root)
    scope = _scope(profile.revision, key, revision, guide_revision)
    company = [r for r in rows if r.identity == key and _utc_timestamp(r.saved_at) <= now]
    guides = [g for g in guidance or () if g.identity == key and _utc_timestamp(g.saved_at) <= now]
    actual_names = list(dict.fromkeys(r.metric for r in reversed(company)))
    names = list(dict.fromkeys([*actual_names, *(g.metric for g in reversed(guides))]))
    saved = st.session_state.pop("hp-business-saved", None)
    if saved and saved[0] == key and saved[1] in names:
        st.session_state[scope + "-metric"] = saved[1]
        st.success(f"Saved the {saved[2]} with its source.")
    chosen = st.selectbox("Operating measure", [*names, None], format_func=lambda m: "New measure" if m is None
                          else "Saved · " + m, key=scope + "-metric") if names else None
    active = [r for r in company if r.metric == chosen]
    selected = None
    if chosen is None:
        metric = st.text_input("Measure name", max_chars=80, key=scope + "-name",
                               help="For example, vehicle deliveries, net deposits or cloud revenue.").strip()
        if metric.casefold() in {name.casefold() for name in names}:
            st.warning("Choose the existing measure above to add or correct a quarter.")
            return
    else:
        metric = chosen
        scope = _scope(scope, metric)
        if active:
            _compare(st, company, key, metric, actual_names, scope, root=root, guides=guides, now=now)
            selected = _history(st, active, scope)
    versions = [g for g in guides if g.metric == metric]
    if versions:
        reviews = comparisons(versions, active, key, now)
        closed = [r for r in reviews if r.versions[0].end < now.date().isoformat()]
        render_comparisons(st, reviews, screen="financials", closed={metric: closed})
        render_track_record(st, reviews, now)
    template = max(reversed([*versions, *active]), key=lambda r: r.end, default=None)
    guiding = guidance is not None and st.checkbox("Record management guidance for this measure",
                                                   key=scope + "-guide")
    if guiding:
        draft = _guidance_entry(st, key, metric, versions, template, scope + "-guidance", now)
        revision, guide = guide_revision, None
    else:
        draft, guide = _entry(st, key, metric, active, selected, scope, now, template, versions) or (None, None)
    if not draft:
        return
    if label := _confirm(st, root, scope, draft, profile.revision, revision, guide):
        st.session_state["hp-business-saved"] = key, metric, label
        st.rerun()
