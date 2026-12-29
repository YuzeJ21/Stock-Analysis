"""Concentration and realized risk on the fixed-share paths used by Performance."""

from dataclasses import dataclass
from decimal import Decimal, localcontext
from itertools import pairwise
from math import fsum, isclose, sqrt
from statistics import fmean
from sys import float_info

import pandas as pd

from src import holdings_review as view
from src.holdings_analytics import _pairs, opening_paths
from src.holdings_concentration import leading_weight, stock_exposure, stock_values, stock_weights
from src.holdings_scenarios import scenario_rate, scenario_weight
from src.review_metrics import TRADING_DAYS


def _values(window):
    return pd.DataFrame({symbol: [close * path["shares"] for close in path["closes"]]
                         for symbol, path in window["holding_paths"].items()})


def _daily_risk(frame):
    """Use each day's opening basket value to preserve offsets and changing weights."""
    basket = frame.sum(axis=1, skipna=False)
    returns = basket.pct_change(fill_method=None).iloc[1:]
    declines = basket / basket.cummax() - 1
    sigma = returns.std(ddof=0)
    contributions = {}
    if sigma > 8 * float_info.epsilon:
        # Cov(component, return) / sigma sums to the basket's daily volatility.
        components = frame.diff().div(basket.shift(), axis=0).iloc[1:]
        covariance = (components - components.mean()).mul(returns - returns.mean(), axis=0).mean()
        contributions = (covariance * 100 / sigma).to_dict()
    return basket, returns, declines, sigma * 100, contributions


def _drivers(result):
    """Attribute basket moves over exactly 21 common intervals, including offsets."""
    window = result["horizons"]["21"]
    paths = window.get("holding_paths", {})
    dates = window.get("dates", ())
    rows = result["positions"]
    if (window["reason"] or len(dates) != 22 or dates[0] != window["start"]
            or dates[-1] != window["end"] or window["end"] != result["as_of"]
            or any(a >= b for a, b in zip(dates, dates[1:])) or len(paths) != len(rows)):
        return None
    for row in rows:
        path = paths.get(row["ticker"])
        if (not path or path["sec_cik"] != row["sec_cik"] or path["shares"] != row["shares"]
                or len(path["closes"]) != len(dates) or path["closes"][-1] != row["close"]
                or any(type(close) not in (float, int) or not 1e-20 <= close <= 1e20 for close in path["closes"])):
            return None
    _, _, declines, sigma, parts = _daily_risk(_values(window))
    annual = sqrt(TRADING_DAYS)
    totals = result["totals"]
    if (totals["volatility_pct"] is None or totals["drawdown_pct"] is None
            or not isclose(sigma * annual, totals["volatility_pct"], abs_tol=1e-10)
            or not isclose(declines.min() * 100, totals["drawdown_pct"], abs_tol=1e-10)):
        return None

    volatility = {symbol: value * annual for symbol, value in parts.items()}
    return volatility, *_worst_losses(dates, list(_stock_path(window).values()))


def _risk_row(label, before, after, unit="%"):
    def number(value, suffix, signed=False):
        if value is not None and abs(value) < .005:
            value = 0.
        return view.pct(value, unit=suffix, signed=signed)

    delta = after - before if before is not None and after is not None else None
    return label, number(before, unit), number(after, unit), number(delta, " pp", True)


def _weight_steps(baskets, names):
    """Measure a fixed set of names against every stock in each complete basket."""
    with localcontext() as context:
        context.prec = 128
        start, middle, end = (stock_exposure(values, names & values.keys())[1] for values in baskets)
        return (scenario_weight(start), scenario_rate(middle - start, " pp"), scenario_rate(end - middle, " pp"),
                scenario_weight(end), scenario_rate(end - start, " pp"))


def _quantity_change(name, opening, latest):
    if name not in opening:
        return "Added"
    if name not in latest:
        return "Removed"
    old, new = opening[name]["shares"], latest[name]["shares"]
    return "Unchanged" if old == new else "More" if new > old else "Fewer"


def _weight_changes(opening, latest, repriced, closing, *, window="over 21 sessions"):
    """Reprice the entire opening basket first. Each step has its own stock-value denominator."""
    baskets = (_values_at(opening, 0), repriced, closing)
    rows = [(name, _quantity_change(name, opening, latest), *_weight_steps(baskets, {name}))
            for name in sorted(opening.keys() | latest.keys())]
    columns = ("Holding", "Shares", "Start", "Price effect", "Share effect", "End", "Total change")
    return ('<details><summary>Why did my stock weights change?</summary>'
            '<small>First apply closing prices to the opening shares. Then switch to the latest share counts '
            'at those prices. Even a stock with unchanged shares can lose weight when other positions grow. '
            'The effects add to the change in percentage points before rounding.</small>'
            '<div class="hp-trend">' + view._table(f"Stock weight changes {window}", columns, rows)
            + '</div></details>')


def _mix_volatility(opening, latest, before, after, total):
    if not before and not after:
        return ""
    rows = []
    for name in sorted(opening.keys() | latest.keys()):
        # An absent holding has zero contribution only when this basket has measurable variation.
        left = before.get(name, 0.) if before else None
        right = after.get(name, 0.) if after else None
        rows.append((name, _quantity_change(name, opening, latest), *_risk_row(name, left, right, " pp")[1:]))
    rows.append(("Stocks", "—", *total[1:]))
    columns = ("Holding", "Shares", "Opening", "Latest", "Change")
    return ('<details><summary>Which holdings explain the change in daily volatility?</summary>'
            '<div class="hp-trend">' + view._table("Daily volatility by share mix", columns, rows) + '</div>'
            '<small>Each column uses the same 21 sessions. Contributions sum to daily volatility before rounding. '
            'A negative contribution offsets some variation. Changing other holdings can change a stock’s contribution '
            'even if its shares stayed fixed. A dash means the basket had no measurable variation or the change '
            'could not be calculated.</small></details>')


def _trend_cells(row):
    return f"{row[1]} → {row[2]}", row[3]


def _opposing_trends(opening, latest):
    return [row[0] for row, old, new in zip(opening.rows, opening.changes, latest.changes, strict=True)
            if old is not None and new is not None and round(old, 2) * round(new, 2) < 0]


def _trend_drivers(opening, latest, groups, *, linked=False):
    """Use each mix's own losses and covariance. Only absent stocks have zero contribution by default."""
    directions = _opposing_trends(opening, latest)
    if not directions:
        return ""
    fields = ("Selected links" if linked else "Holding", "Opening shares · Earlier → Latest", "Change",
              "Latest shares · Earlier → Latest", "Change")
    tables = []
    for metric in ("Daily volatility", "Max drawdown", "Average return on down sessions"):
        if metric not in directions:
            continue
        rows = []
        parts = []
        totals = []
        dates = []
        for trend in (opening, latest):
            totals.extend(_trend_cells(next(row for row in trend.rows if row[0] == metric)))
            if metric == "Daily volatility":
                parts.append(trend.volatility_parts)
            elif metric == "Max drawdown":
                parts.append(tuple(loss["contributions"] if loss else {} for loss in trend.drawdowns))
                dates.extend((" → ".join(" to ".join(loss["dates"]) if loss else "—" for loss in trend.drawdowns), "—"))
            else:
                parts.append(trend.down_day_parts)
        if dates:
            rows.append(("Peak to trough", *dates))
        for label, names in groups.items():
            cells = []
            for pair in parts:
                if metric == "Daily volatility":
                    values = (fsum(p.get(name, 0) for name in names) if p else None for p in pair)
                    row = _risk_row(label, *values, " pp")
                else:
                    values = (sum((p.get(name, 0) for name in names), Decimal(0)) if p else None for p in pair)
                    row = _loss_change(label, *values, " pp")
                cells.extend(_trend_cells(row))
            rows.append((label, *cells))
        rows.append(("Stocks", *totals))
        title = f"{metric} trend by " + ("business link" if linked else "holding")
        tables.append(f"<h5>{metric}</h5>" + view._table(title, fields, rows))
    if not tables:
        return ""
    return ('<div class="hp-trend">' + "".join(tables) + '</div>'
            '<small>Contributions add to each stock portfolio’s result before rounding. Each mix uses its own '
            'peak, trough and down days. An absent stock contributes zero. A dash means there was no drawdown '
            'or measurable volatility for that breakdown.</small>')


def _mix_trends(dates, opening, latest, paths):
    """Compare the same ten-return windows twice, without splicing position sheets."""
    rows = [(left[0], *_trend_cells(left), *_trend_cells(right))
            for left, right in zip(opening.rows, latest.rows, strict=True)]
    reversed_trends = _opposing_trends(opening, latest)
    detail = _trend_drivers(opening, latest, {name: (name,) for name in sorted(paths)})
    title = "Risk trends at opening and latest shares"
    fields = ("Measure", "Opening shares · Earlier → Latest", "Change", "Latest shares · Earlier → Latest", "Change")
    label = "Opposite trends · " + ", ".join(reversed_trends) if reversed_trends else "Did the share mix change the trend?"
    return (f"<details><summary>{label}</summary>"
            f"<small>Earlier 10 · {dates[-21]} to {dates[-11]} / Latest 10 · {dates[-11]} to {dates[-1]}</small>"
            '<div class="hp-trend">' + view._table(title, fields, rows) + '</div>'
            '<small>Each mix holds quantities fixed across both windows. A positive drawdown change means '
            'the decline was smaller. A dash means there were no losses to average in a window. '
            'These comparisons cannot establish when shares changed.</small>' + detail + '</details>')


def _mix_table(result, opening_window, checks, today, confirmed, latest_trend, drawdown_limit=None):
    if not opening_window or not opening_window["changes"]:
        return ""
    opening = opening_window["opening"]
    paths, reason = opening_paths(opening, result, "21", checks, today=today)
    title = "Risk at opening and latest shares"
    html = f"<h4>{title}</h4>"
    if reason:
        return html + f"<small>Comparison unavailable. {view._e(reason)}</small>"
    horizon = result["horizons"]["21"]

    def measures(holdings):
        _, _, loss, volatility, parts = _daily_risk(_values({"holding_paths": holdings}))
        return (volatility, loss.min() * 100, loss.iloc[-1] * 100), parts

    latest = horizon["holding_paths"]
    before, opening_parts = measures(paths)
    after, latest_parts = measures(latest)
    labels = ("Daily volatility", "Max drawdown", "Current drawdown")
    rows = [_risk_row(label, before[i], after[i]) for i, label in enumerate(labels)]
    opening_values = _values_at(paths, -1)
    latest_values = _values_at(latest, -1)
    for count, label, names in ((1, "Largest closing weight", "Largest holding"),
                                (2, "Top two closing weight", "Top two holdings")):
        if min(len(opening_values), len(latest_values)) >= count:
            earlier, left = leading_weight(opening_values, count)
            current, right = leading_weight(latest_values, count)
            rows.append(_risk_row(label, left, right))
            rows.append((names, earlier, current, "—"))

    def heading(name, size):
        return f"{name} · {size} stock{'s' if size != 1 else ''}"

    columns = ("Measure", heading("Opening", len(paths)), heading("Latest", len(result["positions"])), "Change")
    history = "Historical · " if result["historical"] else ""
    estimate = "" if confirmed and opening.confirmed else "Provisional estimates · "
    html += (f'<small>{history}{estimate}Same 21 sessions · {horizon["start"]} to {horizon["end"]}. '
             f'Shares dated {opening.as_of} and {result["positions_as_of"]}.</small>')
    html += '<div class="hp-trend">' + view._table(title, columns, rows) + "</div>"
    html += ("<small>Each set of shares is held fixed across the same closes and uses its own high. Change is latest minus "
             "opening in percentage points. This comparison excludes trades and cash flows.</small>")
    html += _mix_volatility(paths, latest, opening_parts, latest_parts, rows[0])
    dates = horizon["dates"]
    baskets = [_stock_path({"dates": dates, "holding_paths": mix}) for mix in (paths, latest)]
    opening_trend = _trend_measures(dates, _values({"holding_paths": paths}), list(baskets[0].values()))
    html += _mix_trends(dates, opening_trend, latest_trend, paths.keys() | latest.keys())
    html += _mix_reversals(dates, baskets)
    if result["historical"] or not (confirmed and opening.confirmed):
        drawdown_limit = None
    html += _mix_drawdowns(dates, baskets, drawdown_limit=drawdown_limit)
    return html + _weight_changes(paths, latest, opening_values, latest_values)


def _values_at(paths, index):
    return stock_values(dict(ticker=name, shares=p["shares"], close=p["closes"][index])
                        for name, p in paths.items())


def aligned_stock_history(profile, checks, now, as_of):
    """Two complete ten-session windows ending on the reviewed closing date."""
    from src.holdings_analytics import _window, checked_session_prices

    paths = {}
    for position in profile.positions:
        prices, _ = checked_session_prices(position, checks.get(position.identity), profile.as_of, now)
        window = _window(prices, 20)
        if window is None or window.index[-1] != as_of or position.ticker in paths:
            return (), ()
        paths[position.ticker] = dict(shares=position.shares, closes=tuple(window))
    if not paths:
        return (), ()
    return tuple(window.index), [_values_at(paths, i) for i in range(21)]


def _scenario_history(history, checks, today, result):
    """Price the same confirmed share history for both weights and hypothetical returns."""
    from src.holdings_value_change import confirmed_opening

    window = result["horizons"]["21"]
    if window["reason"] or not (opening := confirmed_opening(history, result, "21")):
        return None, None, "Comparison needs confirmed positions at both ends and 22 matching closes."
    paths, reason = opening_paths(opening, result, "21", checks, today=today)
    if reason:
        return None, None, reason
    return (_values_at(paths, 0), _values_at(paths, -1), stock_values(result["positions"])), paths, None


def scenario_baskets(history, checks, today, result):
    baskets, _, reason = _scenario_history(history, checks, today, result)
    return baskets, reason


def render_linked_weights(st, history, groups, checks, now, result, *, memberships, drawdown_limit=None):
    """Apply today's reviewed group membership to two confirmed sheets at matching closes."""
    baskets, paths, reason = _scenario_history(history, checks, now.date(), result)
    if reason:
        st.caption("Linked weight change unavailable. " + reason)
        return
    window = result["horizons"]["21"]
    rows = [(label, ", ".join(names), *_weight_steps(baskets, set(names))) for label, names in groups if names]
    columns = ("Selected assumptions", "Holdings", "Start", "Price effect", "Share effect", "End", "Total change")
    st.html(view._wrap(
        '<details><summary>Why did the weight of linked holdings change?</summary>'
        f'<small>{window["start"]} to {window["end"]} · Apply today’s links to both dates. '
        'First reprice opening shares, then use the latest quantities. Each weight includes all stocks '
        'on its date. These links may have been recorded later.</small>'
        '<div class="hp-trend">' + view._table("Linked stock weights over 21 sessions", columns, rows)
        + '</div></details>'))
    if baskets[1] != baskets[2]:
        dates = window["dates"]
        mixes = [_stock_path({"dates": dates, "holding_paths": paths}), _stock_path(window)]
        _linked_reversals(st, window, paths, memberships, mixes, drawdown_limit=drawdown_limit)
        numbers = sorted(set().union(*memberships.values()))
        links = [(f"#{n}", {k[0] for k, ids in memberships.items() if n in ids}) for n in numbers]
        links.extend((label, set(names)) for label, names in groups if names)
        if contrasts := _linked_concentration(dates, mixes, links):
            with st.expander("Did lower stock concentration increase exposure to a shared assumption?"):
                fields = ("Assumption", "Lower weight", "Closes", "First largest gap", "Opening → latest shares",
                          "Opening linked up to", "Latest linked", "Minimum increase")
                title = "Concentration and business links at opening and latest shares"
                st.html(view._wrap(view._table(title, fields, contrasts)))
                st.caption("Compare the two fixed share counts at each close. A date qualifies when the largest "
                           "stock or top two weigh less and the reviewed group weighs more at two decimals. "
                           "The opening limit counts every former holding as linked, even when its role is unknown. "
                           "Each row shows the first date with the largest gap above that limit. Rows can overlap.")
    return baskets


def _linked_concentration(dates, mixes, groups):
    """Only report an increase that survives treating all departed holdings as members of the group."""
    opening, latest = mixes
    falls = {"Largest": [], "Top two": []}
    for day in dates:
        before, after = opening[day], latest[day]
        for label, size in (("Largest", 1), ("Top two", 2)):
            if min(len(before), len(after)) < size:
                continue
            first = leading_weight(before, size)[1]
            last = leading_weight(after, size)[1]
            if last < first:
                falls[label].append((day, f"{first:.2f}% → {last:.2f}%"))
    rows = []
    with localcontext() as ctx:
        ctx.prec = 128
        for group, names in groups:
            for label, candidates in falls.items():
                matches = []
                for day, concentration in candidates:
                    before, after = opening[day], latest[day]
                    former = before.keys() - after.keys()
                    _, upper = stock_exposure(before, (names & before.keys()) | former)
                    _, current = stock_exposure(after, names & after.keys())
                    if round(current, 2) > round(upper, 2):
                        matches.append((current - upper, day, concentration, upper, current))
                if matches:
                    gap, day, change, upper, current = max(matches, key=lambda match: match[0])
                    rows.append((group, label, f"{len(matches)} of {len(dates)}", day, change, scenario_weight(upper),
                                 scenario_weight(current), scenario_rate(gap, " pp")))
    return rows


def _linked_recovery(st, dates, history, groups):
    """Follow the worst drawdown up to first recovery, keeping the peak denominator for both legs."""
    _, loss = _worst_losses(dates, history)
    if not loss:
        return "No peak-to-trough decline over 20 sessions."
    if loss["dates"][1] == dates[-1]:
        return "The largest decline ended at the latest close. No later close is available to measure recovery."
    peak, trough = loss["dates"]
    with localcontext() as ctx:
        ctx.prec = 128
        totals = [sum(day.values()) for day in history]
        start, low = dates.index(peak), dates.index(trough)
        high = totals[start]
        regained = next((i for i in range(low + 1, len(dates)) if totals[i] >= high), None)
        end = regained if regained is not None else len(dates) - 1

        def row(label, a, b, c, unit=" pp"):
            return (label, _signed_change(100 * (b - a) / high, unit),
                    _signed_change(100 * (c - b) / high, " pp"), _signed_change(100 * (c - a) / high, unit))

        rows, behind = [], []
        for label, keys in groups.items():
            first, bottom, last = (sum(history[i][k[0]] for k in keys) for i in (start, low, end))
            rows.append(row(label, first, bottom, last))
            if last < first:
                behind.append(label)
        rows.append(row("Stocks", totals[start], totals[low], totals[end], "%"))
    st.markdown("**Which business links contributed to the recovery?**")
    status = f"First regained {dates[end]}" if regained is not None else f"Still below on {dates[end]}"
    detail = " · Groups still below their starting value at that close · " + " / ".join(behind) if behind else ""
    st.caption(f"Worst decline over 20 sessions · Peak {peak} · Trough {trough} · {status}{detail}")
    columns = ("Selected links", "Peak to trough", "Since trough", "Net since peak")
    st.html(view._wrap(view._table("Business links from decline through recovery", columns, rows)))
    st.caption("Contributions use the portfolio value at the peak. The comparison ends at the first close "
               "back at or above that value, or the latest close if still below. Each stock counts once "
               "under today’s links and share counts. The links cannot establish what caused the move.")
    return ""


def _offset_losses(dates, history, memberships):
    """Find declines in each reviewed group that gains elsewhere fully offset."""
    numbers = sorted(set().union(*memberships.values()))
    groups = [(f"#{n}", {k[0] for k, links in memberships.items() if n in links}) for n in numbers]
    union = {k[0] for k in memberships}
    if all(names != union for _, names in groups):
        groups.append(("Any selected", union))
    rows = []
    with localcontext() as ctx:
        ctx.prec = 128
        sessions = []
        counts = [0, 0]
        for i, (before, after) in enumerate(pairwise(history)):
            opening = sum(before.values())
            move = sum(after.values()) - opening
            if move >= 0:
                counts[i // 10] += 1
                sessions.append((i, opening, move, {k: after[k] - v for k, v in before.items()}))
        for label, names in groups:
            hits = [0, 0]
            worst = None
            for i, opening, move, changes in sessions:
                linked = sum(changes[name] for name in names)
                if linked < 0:
                    hits[i // 10] += 1
                    rate = 100 * linked / opening
                    if worst is None or rate < worst[0]:
                        worst = rate, dates[i + 1], 100 * (move - linked) / opening, 100 * move / opening
            if worst:
                rate, day, rest, total = worst
                frequency = [f"{n} of {m}" if m else "—" for n, m in zip(hits, counts, strict=True)]
                rows.append((f"{label} · {', '.join(sorted(names))}", *frequency, day, scenario_rate(rate, " pp"),
                             scenario_rate(rest, " pp"), scenario_rate(total)))
    return rows


def render_overlap_losses(st, profile, memberships, checks, now, as_of):
    """Partition current positions before taking daily changes so no stock appears twice."""
    groups = {}
    for position in profile.positions:
        count = len(memberships.get(position.identity, ()))
        label = "Multiple assumptions" if count > 1 else "One assumption" if count else "Unlinked"
        groups.setdefault(label, []).append(position.ticker)
    partitions = assumption_groups((p.identity for p in profile.positions), memberships)
    if len(partitions) < 2:
        return
    overlap = "Multiple assumptions" in groups and len(groups) > 1
    title = ("Did overlapping holdings add to losses or offset them?" if overlap
             else "Which business links contributed to the decline and recovery?")
    with st.expander(title):
        dates, history = aligned_stock_history(profile, checks, now, as_of)
        if not dates:
            st.caption("This comparison needs 21 consecutive matching closes for every holding, including unlinked stocks.")
            return
        if offsets := _offset_losses(dates, history, memberships):
            st.markdown("**Which linked holdings lost ground while my stocks held up?**")
            fields = ("Assumption", "Earlier 10", "Latest 10", "Worst date", "Linked", "Other stocks", "Portfolio")
            st.html(view._wrap(view._table("Linked losses on flat or rising portfolio days", fields, offsets)))
            st.caption(f"Count group declines on flat or rising stock portfolio days, splitting the 20 sessions "
                       f"at the {dates[10]} close. A dash means no qualifying days. Only groups with a loss appear. "
                       "The first largest drag uses the previous close’s full stock value and today’s shares and "
                       "links. Each stock counts once per row. Rows can overlap and cannot establish a cause.")
        message = _linked_recovery(st, dates, history, partitions)
        if not overlap:
            if message:
                st.caption(message)
            return
        with localcontext() as ctx:
            ctx.prec = 128
            values = [{f"{label} · {', '.join(names)}": sum(day[name] for name in names)
                       for label, names in groups.items()} for day in history]
        summary, detail, _, _ = _loss_rows(values)
        rows = [summary[0], *detail] if detail else summary
        columns = ("Group", "Earlier 10", "Latest 10", "Change")
        st.html(view._wrap(view._table("Assumption overlap on portfolio down days", columns, rows)))
        st.caption(f"Earlier {dates[0]} to {dates[10]} · Latest {dates[10]} to {dates[-1]}. "
                   "Each group shows its average contribution in percentage points on days the whole stock "
                   "portfolio fell, using current shares and the previous close. Gains offset losses. "
                   "A dash means no qualifying comparison. Price changes alone cannot establish a common cause.")
        _, earlier = _worst_losses(dates[:11], values[:11])
        _, recent = _worst_losses(dates[10:], values[10:])
        if drawdowns := _drawdown_rows(earlier, recent):
            st.markdown("**Which holdings drove the largest drawdown in each window?**")
            st.html(view._wrap(view._table("Assumption overlap during portfolio drawdowns", columns, drawdowns)))
            st.caption("Each group uses the portfolio’s peak and trough dates. Its change in value is shown in "
                       "percentage points of the full stock value at the peak. A positive contribution offset "
                       "part of the loss. The comparison applies today’s shares and business links to both windows.")
        else:
            st.caption("No peak-to-trough decline in either ten-session window.")


def _stock_path(window):
    return {day: _values_at(window["holding_paths"], i) for i, day in enumerate(window["dates"])}


def _worst_losses(dates, values):
    """Compare decimal values as in recovery. A tied high may have a different holding mix."""
    with localcontext() as ctx:
        ctx.prec = 128
        levels = [sum(row.values()) for row in values]
        # Keep the first occurrence of a tied loss, but the last high before it.
        worst = 1
        high = peak = low = 0
        for i in range(1, len(levels)):
            if levels[i] * levels[worst - 1] < levels[worst] * levels[i - 1]:
                worst = i
            if levels[i] >= levels[high]:
                high = i
            elif levels[i] * levels[peak] < levels[low] * levels[high]:
                peak, low = high, i

        def loss(start, end):
            if levels[end] >= levels[start]:
                return None
            changes = {name: value - values[start][name] for name, value in values[end].items()}
            rate = 100 * (levels[end] - levels[start]) / levels[start]
            return dict(dates=(dates[start], dates[end]), pct=float(rate),
                        changes={name: float(delta) for name, delta in changes.items()},
                        contributions={name: 100 * delta / levels[start] for name, delta in changes.items()})

        return loss(worst - 1, worst), loss(peak, low)


def _loss_change(label, before, after, unit):
    def render(value, suffix):
        return _signed_change(value, suffix) if value is not None else "—"

    change = after - before if before is not None and after is not None else None
    return label, render(before, unit), render(after, unit), render(change, " pp")


def _opposite_sessions(dates, baskets):
    """Return each mix's prior value and dollar moves only for strict gain/loss switches."""
    sessions = {}
    with localcontext() as ctx:
        ctx.prec = 128
        for start, end in pairwise(dates):
            bases = [sum(b[start].values()) for b in baskets]
            moves = [{name: b[end][name] - old for name, old in b[start].items()} for b in baskets]
            left, right = (sum(m.values()) for m in moves)
            if left * right < 0:
                sessions[end] = bases, moves
    return sessions


def _mix_reversals(dates, baskets):
    """Compare identical sessions. Rank contributions before dividing by the common denominator."""
    rows, gain_to_loss = [], 0
    with localcontext() as ctx:
        ctx.prec = 128
        for end, (bases, moves) in _opposite_sessions(dates, baskets).items():
            left, right = (sum(m.values()) for m in moves)
            gain_to_loss += left > 0
            delta = {name: moves[1].get(name, 0) * bases[0] - moves[0].get(name, 0) * bases[1]
                     for name in moves[0].keys() | moves[1].keys()}
            largest = (max if right > 0 else min)(delta.values())
            names = sorted(name for name, change in delta.items() if change == largest)
            lead = largest * len(names)
            rest = sum(delta.values()) - lead
            denominator = bases[0] * bases[1]
            returns = _loss_change(end, left * 100 / bases[0], right * 100 / bases[1], "%")
            rows.append((*returns, ", ".join(names), _signed_change(lead * 100 / denominator, " pp"),
                         _signed_change(rest * 100 / denominator, " pp")))
    if not rows:
        return ""
    columns = ("Session", "Opening mix", "Latest mix", "Difference", "Largest contributors", "Their effect", "Rest")
    title = "Opposite daily returns at opening and latest shares"
    return ('<details><summary>Which days switched between gains and losses?</summary>'
            f'<small>Gain to loss · {gain_to_loss}. Loss to gain · {len(rows) - gain_to_loss}. '
            'Each mix holds its shares fixed for all 21 sessions. Flat returns are excluded.</small>'
            '<div class="hp-trend">' + view._table(title, columns, list(reversed(rows))) + '</div>'
            '<small>Compare each holding’s contribution using the prior closing value of its own mix. '
            'The largest changes in the direction of the switch appear together when tied. Their combined '
            'effect plus the rest equals the return difference before rounding. This does not measure actual '
            'trading results.</small></details>')


@dataclass(frozen=True)
class _BelowHigh:
    declines: tuple[Decimal, ...]
    longest: int
    peak: str
    regained: str
    active: int

    def row(self, label):
        depth = max(self.declines)
        return (label, scenario_rate(-depth) if depth else "No decline", sum(d > 0 for d in self.declines),
                self.longest, self.peak, self.regained, self.active)


def _below_high(dates, values):
    """Keep the first longest stretch and restart at every tied or higher close."""
    with localcontext() as ctx:
        ctx.prec = 128
        high = sum(values[0].values())
        active = longest = start = 0
        declines = []
        for index, row in enumerate(values):
            total = sum(row.values())
            if total >= high:
                high = total
                active = 0
            else:
                active += 1
                if active > longest:
                    longest, start = active, index - active
            declines.append(100 * (high - total) / high)
    after = start + longest + 1
    regained = dates[after] if after < len(dates) else "Still below"
    return _BelowHigh(tuple(declines), longest, dates[start] if longest else "—", regained if longest else "—", active)


def drawdown_timing(dates, baskets, labels, *, drawdown_limit=None):
    """Compare two fixed baskets on the same checked closes without inferring recovery from the worst dip."""
    histories = [_below_high(dates, values) for values in baskets]
    if not any(h.longest for h in histories):
        return "", {}
    rows = [h.row(name) for h, name in zip(histories, labels, strict=True)]
    columns = ("Basket", "Max drawdown", "Closes below", "Longest stretch", "Prior high", "Regained", "Still below now")
    title = "Closes below each basket’s running high"
    crossings = {}
    note = ""
    rule = ""
    if drawdown_limit is not None:
        limit = Decimal(drawdown_limit)
        columns += (f"First decline above {limit:.2f}%",)
        for index, history in enumerate(histories):
            first = next((i for i, loss in enumerate(history.declines) if Decimal(f"{loss:.2f}") > limit), None)
            rows[index] += (dates[first] if first is not None else "Never",)
            if first is not None:
                # The last tie before this crossing can differ from the peak of the worst or longest decline.
                peak = max(i for i in range(first) if not history.declines[i])
                interval = peak, first
                crossings[interval] = "Both" if interval in crossings else labels[index]
        rule = ("<small>The final column shows the first decline from a running high strictly above today’s "
                "21-session limit at two decimals. This replay creates no alerts.</small>")
    if rows[0][1] != rows[1][1]:
        shallow, deep = sorted(range(2), key=lambda i: max(histories[i].declines))
        if histories[shallow].longest > histories[deep].longest:
            note = f"{view._e(labels[shallow])} had a smaller maximum decline but a longer stretch below its high. "
    return ('<details><summary>How long did each basket stay below its high?</summary>'
            f'<small>{note}Count closes strictly below each basket’s highest close so far in these 21 sessions. '
            'A tie ends a stretch. Prior high and Regained describe the first longest stretch. Still below now '
            'counts consecutive closes below the high through the latest date.</small>'
            '<div class="hp-trend">' + view._table(title, columns, rows) + '</div>' + rule + '</details>'), crossings


def _mix_drawdowns(dates, baskets, *, drawdown_limit=None, groups=None):
    """Select dates separately, then price both complete baskets over each distinct interval."""
    intervals = {}
    paths = [[basket[day] for day in dates] for basket in baskets]
    for label, path in zip(("Opening mix drawdown", "Latest mix drawdown"), paths, strict=True):
        _, loss = _worst_losses(dates, path)
        if loss:
            pair = loss["dates"]
            intervals[pair] = "Both mixes" if pair in intervals else label
    if not intervals:
        return ""
    duration, crossings = drawdown_timing(dates, paths, ("Opening shares", "Latest shares"),
                                          drawdown_limit=drawdown_limit)
    for (start, end), name in crossings.items():
        pair = dates[start], dates[end]
        label = f"{name} · First limit crossing"
        intervals[pair] = f"{intervals[pair]} / {label}" if pair in intervals else label
    tables = []
    columns = ("Selected links" if groups else "Holding", "Opening shares", "Latest shares", "Difference")
    with localcontext() as ctx:
        ctx.prec = 128
        for (peak, trough), label in intervals.items():
            parts, totals = [], []
            for basket in baskets:
                start, end = basket[peak], basket[trough]
                base = sum(start.values())
                moves = {name: end[name] - value for name, value in start.items()}
                if groups:
                    moves = {group: sum(moves.get(name, 0) for name in names) for group, names in groups.items()}
                parts.append({name: move * 100 / base for name, move in moves.items()})
                totals.append((sum(end.values()) - base) * 100 / base)
            rows = [_loss_change(name, parts[0].get(name, 0), parts[1].get(name, 0), " pp")
                    for name in sorted(parts[0].keys() | parts[1].keys())]
            rows.append(_loss_change("Stocks", *totals, "%"))
            title = f"{label} · {peak} to {trough}"
            if groups:
                title = "Business links · " + title
            tables.append(f"<h5>{view._e(title)}</h5>" + view._table(title, columns, rows))
    timing = (" Each first limit crossing also uses its own preceding high. Matching intervals appear once."
              if crossings else "")
    summary = "How did both mixes perform on the same drawdown dates?"
    if groups:
        duration = ""
        summary = "Which business links contributed to each drawdown?"
        timing += (" Each stock counts once under today’s reviewed links. Former holdings stay separate. "
                   "These links may have been recorded later and cannot establish a cause.")
        if drawdown_limit is not None:
            timing += (f" Crossings use declines strictly above today’s {Decimal(drawdown_limit):.2f}% limit "
                       "at two decimals.")
    return (duration + f'<details><summary>{summary}</summary>'
            f'<small>Each mix sets the dates of its largest decline.{timing} The other mix can gain over those dates. '
            'Holding contributions use each mix’s total stock value at the start of that interval. '
            'Difference is latest minus opening. Intervals can overlap, so read each separately.</small>'
            '<div class="hp-trend">' + "".join(tables) + '</div></details>')


def _drawdown_rows(earlier, recent):
    def dates(loss):
        return " to ".join(loss["dates"]) if loss else "No decline"

    before, after = ((loss or {}).get("contributions", {}) for loss in (earlier, recent))
    if len(after or before) < 2:
        return []
    rows = [("Peak to trough", dates(earlier), dates(recent), "—")]
    for name in sorted(after or before, key=(after or before).get):
        rows.append(_loss_change(name, before.get(name), after.get(name), " pp"))
    rows.append(_loss_change("Stocks", earlier and earlier["pct"], recent and recent["pct"], "%"))
    return rows


def _loss_rows(values):
    """Use each down day's starting stock value for all contributions, including offsets."""
    def losses(closes):
        moves = []
        parts = dict.fromkeys(closes[0], Decimal(0))
        for left, right in zip(closes, closes[1:]):
            start, end = sum(left.values()), sum(right.values())
            if end >= start:
                continue
            moves.append(100 * (end - start) / start)
            for name in parts:
                parts[name] += 100 * (right[name] - left[name]) / start
        if not moves:
            return 0, None, {}
        count = len(moves)
        return count, sum(moves) / count, {name: value / count for name, value in parts.items()}

    with localcontext() as ctx:
        ctx.prec = 128
        first, earlier, before = losses(values[-21:-10])
        last, recent, after = losses(values[-11:])
        count = f"{last - first:+d}".replace("-", "−") if first != last else "0"
        summary = [("Down sessions", f"{first} of 10", f"{last} of 10", count),
                   _loss_change("Average return on down sessions", earlier, recent, "%")]
        detail = []
        if len(values[0]) > 1 and (first or last):
            names = sorted(after or before, key=(after or before).get)
            detail = [_loss_change(name, before.get(name), after.get(name), " pp") for name in names]
            detail.append(_loss_change("Stocks", earlier, recent, "%"))
        change = recent - earlier if first and last else None
        return summary, detail, (last - first, change), (before, after)


def _pair_window(paths, values, interval):
    """Keep joint declines even if other stocks more than offset the pair's loss."""
    prices = {ticker: path["closes"][interval] for ticker, path in paths.items()}
    periods = [(a, b, sum(a.values()), sum(b.values())) for a, b in pairwise(values[interval])]
    result = {}
    for pair in _pairs(prices):
        names = pair["left"], pair["right"]
        joint = [(100 * sum(b[n] - a[n] for n in names) / opening, 100 * (closing - opening) / opening)
                 for a, b, opening, closing in periods if all(b[n] < a[n] for n in names)]
        coefficient = pair["correlation"]
        correlation = "—" if coefficient is None else f"{round(coefficient, 2) or 0:.2f}".replace("-", "−")
        if joint:
            count = len(joint)
            contribution = _signed_change(sum(x for x, _ in joint) / count, " pp")
            basket = _signed_change(sum(y for _, y in joint) / count, "%")
        else:
            contribution = basket = "—"
        result[names] = correlation, len(joint), contribution, basket
    return result


def _breadth_trends(dates, values):
    """Count a session once even if several overlapping pairs moved against the portfolio."""
    rows = []
    up, down = [0, 0], [0, 0]
    with localcontext() as ctx:
        ctx.prec = 128
        sessions = zip(dates[-20:], pairwise(values[-21:]), strict=True)
        for index, (day, (before, after)) in enumerate(sessions):
            total = sum(before.values())
            moves = {name: after[name] - value for name, value in before.items()}
            net = sum(moves.values())
            if not net:
                continue
            opposite = [name for name, move in moves.items() if move and (move > 0) != (net > 0)]
            amount = sum(before[name] for name in opposite)
            if amount * 2 <= total:
                continue
            drivers = [name for name, move in moves.items() if move and name not in opposite]
            offset = sum(moves[name] for name in opposite)
            weight = scenario_weight(100 * amount / total)
            counts = up if net > 0 else down
            counts[index // 10] += 1
            rows.append((day, ", ".join(opposite), "over 50%" if weight == "50.00%" else weight,
                         _signed_change(100 * offset / total, " pp"), ", ".join(drivers),
                         _signed_change(100 * (net - offset) / total, " pp"), _signed_change(100 * net / total, "%")))
    if not rows:
        return ""
    columns = ("Session", "Against the portfolio", "Prior weight", "Contribution", "With the portfolio",
               "Contribution", "Portfolio return")
    title = "Sessions when most stock value moved against the portfolio"
    return ('<details><summary>When did a smaller group drive the portfolio?</summary>'
            f'<small>Earlier 10 → latest 10. Portfolio up against declines · {up[0]} → {up[1]}. '
            f'Portfolio down against gains · {down[0]} → {down[1]}.</small>'
            '<div class="hp-trend">' + view._table(title, columns, list(reversed(rows))) + '</div>'
            '<small>Stocks worth more than half of the previous close’s portfolio moved against the total return. '
            'Both groups contribute percentage points of the whole portfolio. Flat stocks stay in the denominator. '
            'Each session counts once.</small></details>')


def _pair_trends(paths, values):
    if len(paths) < 2:
        return ""
    with localcontext() as ctx:
        ctx.prec = 128
        before = _pair_window(paths, values, slice(-21, -10))
        after = _pair_window(paths, values, slice(-11, None))
        weights = {names: stock_exposure(values[-1], names)[1] for names in after}
    order = sorted(after, key=lambda names: (before[names][1] - after[names][1], -weights[names], names))
    rows = [(" / ".join(names), view.pct(weights[names], signed=False),
             *(f"{a} → {b}" for a, b in zip(before[names], after[names], strict=True))) for names in order]
    columns = ("Pair", "End weight", "Correlation", "Both down out of 10", "Pair contribution", "Portfolio return")
    return ('<details><summary>Which stocks fell together more often?</summary>'
            '<small>Earlier 10 → latest 10. Pairs with the largest increase in shared declines appear first. '
            'Correlation uses all ten daily returns and needs variation in both stocks.</small>'
            '<div class="hp-trend">' + view._table("Pair trends", columns, rows) + '</div>'
            '<small>The final two columns average only sessions when both stocks fell. Pair contribution uses '
            'the full basket’s previous closing value, in percentage points. Portfolio return includes the other '
            'holdings. A dash means no joint decline or an unavailable correlation. Pair weights overlap. '
            'Short windows cannot establish a common cause.</small></details>')


@dataclass(frozen=True)
class _RiskTrend:
    rows: list
    changes: tuple
    volatility_parts: tuple
    drawdowns: tuple
    loss_parts: list
    down_day_parts: tuple


def _trend_measures(dates, frame, values):
    # Share just the close that ends the first window and starts the next.
    _, _, _, first_vol, first_parts = _daily_risk(frame.iloc[-21:-10])
    _, _, _, last_vol, last_parts = _daily_risk(frame.iloc[-11:])
    _, earlier = _worst_losses(dates[-21:-10], values[-21:-10])
    _, recent = _worst_losses(dates[-11:], values[-11:])
    before, after = (loss["pct"] if loss else 0 for loss in (earlier, recent))
    losses, contributions, changes, down_day_parts = _loss_rows(values)
    rows = [_risk_row("Daily volatility", first_vol, last_vol),
            _loss_change("Max drawdown", before, after, "%"), *losses]
    return _RiskTrend(rows, (last_vol - first_vol, after - before, *changes), (first_parts, last_parts),
                      (earlier, recent), contributions, down_day_parts)


def _trend_table(window):
    """Only called after the 21-session paths reconcile with the displayed positions and totals."""
    dates = window["dates"]
    frame = _values(window)
    values = list(_stock_path(window).values())
    trend = _trend_measures(dates, frame, values)
    first_parts, last_parts = trend.volatility_parts
    rows = list(trend.rows)
    show_parts = len(frame.columns) > 1 and bool(first_parts or last_parts)
    if show_parts:
        rows.extend(_risk_row(f"{symbol} contribution", first_parts.get(symbol), last_parts.get(symbol), " pp")
                    for symbol in frame.columns)
    title = "How risk changed"
    dates_label = f"Earlier 10 · {dates[-21]} to {dates[-11]} / Latest 10 · {dates[-11]} to {dates[-1]}"
    html = (f"<h4>{title}</h4><small>{view._e(dates_label)}</small>"
            '<style>.hp-review .hp-trend .hp-scroll td {color:inherit}</style><div class="hp-trend">')
    html += view._table(title, ("Measure", "Earlier 10", "Latest 10", "Change"), rows)
    html += ("</div><small>Each period uses 10 daily returns at fixed shares. Volatility is the standard "
             "deviation of those returns. Drawdown uses only peaks within each period. "
             "Down sessions count declines in total stock value. The average uses only those declines and is "
             "blank (—) when there are none. Change is latest minus earlier in sessions or percentage points (pp).</small>")
    if show_parts:
        html += "<small>Contributions sum to daily volatility before rounding. Negative values offset some volatility."
        if not first_parts or not last_parts:
            html += " A dash in a contribution row means one period had no measurable variation."
        html += "</small>"
    html += _breadth_trends(dates, values)
    html += _pair_trends(window["holding_paths"], values)
    if declines := _drawdown_rows(*trend.drawdowns):
        html += '<details><summary>Which holdings drove each drawdown?</summary>'
        html += view._table("Contributions to each drawdown",
                            ("Holding", "Earlier 10", "Latest 10", "Change"), declines)
        html += ("<small>Each stock’s change from the portfolio peak to the trough is divided by the "
                 "combined stock value at that peak. Gains offset losses. A change requires a decline "
                 "in both periods.</small></details>")
    if contributions := trend.loss_parts:
        html += '<details><summary>Which holdings drove the average loss?</summary>'
        html += view._table("Contributions on portfolio down days",
                            ("Holding", "Earlier 10", "Latest 10", "Change"), contributions)
        html += ("<small>Each holding’s daily change is divided by the previous close’s total stock value. "
                 "Averages use only days when the portfolio fell. Positive contributions offset losses. "
                 "Each column sums to the average stock return before rounding.</small></details>")
    return html, trend


@dataclass(frozen=True)
class DrawdownReview:
    peak_date: str
    sessions: int
    peak: dict
    end: dict
    high: Decimal
    latest: Decimal
    progress: str
    decline: str
    recovery: str

    def summary(self):
        current = (f"Current drawdown {self.decline} from {self.peak_date} · {self.recovery} to recover"
                   if self.sessions else "At the 21-session high")
        return " · ".join(filter(None, (self.progress, current)))


def _signed_change(value, unit):
    if 0 < abs(value) < Decimal("0.005"):
        return ("down " if value < 0 else "up ") + "<0.005" + unit
    return view.pct(value, unit=unit)


def _recovery_progress(dates, totals, worst):
    if not worst:
        return ""
    start, trough = worst["dates"]
    high, low = totals[start], totals[trough]
    if high <= low:
        return ""
    prefix = f"Worst decline {start} to {trough} · "
    regained = next((d for d in dates if d > trough and totals[d] >= high), None)
    if regained:
        return prefix + f"Regained that high on {regained}"
    fraction = 100 * (totals[dates[-1]] - low) / (high - low)
    if fraction < 0:
        return ""
    label = (">99.99%" if fraction >= Decimal("99.995") else "<0.005%" if 0 < fraction < Decimal("0.005")
             else view.pct(fraction, signed=False))
    return prefix + label + " of the loss recovered"


def drawdown_review(window, worst):
    """The worst decline may have recovered before a new, independent decline."""
    dates = window["dates"]
    with localcontext() as ctx:
        ctx.prec = 128
        values = _stock_path(window)
        totals = {d: sum(v.values()) for d, v in values.items()}
        # Use decimal shares and closes so a tie cannot become a tiny outstanding loss.
        high, day = max((total, d) for d, total in totals.items())
        latest = totals[dates[-1]]
        sessions = len(dates) - 1 - dates.index(day)
        return DrawdownReview(day, sessions, values[day], values[dates[-1]], high, latest,
                              _recovery_progress(dates, totals, worst),
                              _signed_change(100 * (latest - high) / high, "%"),
                              _signed_change(100 * (high - latest) / latest, "%"))


def _active_drawdown(window, worst):
    """Use the most recent joint high. Individual highs on different dates cannot be added."""
    def money(value, signed=False):
        if 0 < abs(value) < Decimal("0.005"):
            return view.exact_usd(value, signed=signed)
        return view.money(value, signed=signed)

    with localcontext() as ctx:
        ctx.prec = 128
        review = drawdown_review(window, worst)
        sessions, high, latest = review.sessions, review.high, review.latest
        progress = f"<small>{view._e(review.progress)}</small>" if review.progress else ""
        if not sessions:
            return progress + f"<small>At the 21-session high · {money(high)} on {view._e(review.peak_date)}.</small>"
        peak, end = review.peak, review.end
        duration = f"{sessions} session{'s' if sessions != 1 else ''} below the high on {review.peak_date}"
        cards = (view._card("Current drawdown", review.decline, duration),
                 view._card("Shortfall", money(high - latest), f"From {money(high)} to {money(latest)}"),
                 view._card("Gain to recover", review.recovery, f"From the {window['end']} close"))

        def row(name, start, finish):
            delta = finish - start
            return (name, money(start), money(finish), money(delta, True), _signed_change(100 * delta / high, " pp"))

        rows = [row(name, peak[name], end[name]) for name in sorted(peak, key=lambda k: end[k] - peak[k])]
        rows.append(row("Stocks", high, latest))
        columns = ("Holding", "At portfolio high", "Latest", "Change · USD", "Contribution")
        html = progress + '<div class="hp-cards">' + "".join(cards) + "</div>"
        html += view._table("Changes from portfolio high", columns, rows)
        return html + ("<small>Each stock’s dollar change is divided by the portfolio high. "
                       "Gains offset losses. Recovery uses the smaller, latest portfolio value.</small>")


def _loss_card(title, loss):
    if not loss:
        return view._card(title, "—", "No down session")
    return view._card(title, _signed_change(loss["pct"], "%"), " to ".join(loss["dates"]))


def _attribution(result, volatility, session, drawdown):
    def change(loss, ticker=None):
        if not loss:
            return "—"
        changes = loss["changes"]
        return view.money(changes[ticker] if ticker else sum(changes.values()), signed=True)

    rows = []
    weights = stock_weights(result)
    for row in sorted(result["positions"], key=lambda row: volatility.get(row["ticker"], 0), reverse=True):
        ticker = row["ticker"]
        rows.append((ticker, view.pct(weights[ticker], signed=False),
                     view.pct(volatility.get(ticker), signed=False, unit=" pp"),
                     change(session, ticker), change(drawdown, ticker)))
    rows.append(("Stocks", "100%", view.pct(result["totals"]["volatility_pct"], signed=False),
                 change(session), change(drawdown)))
    window = result["horizons"]["21"]
    context = (f'21 sessions · {window["start"]} to {window["end"]} · constant shares and USD closes. '
               'Cash, trades, dividends and fees are excluded.')
    html = f"<small>{view._e(context)}</small>"
    html += view._table("Stock risk over 21 sessions",
                        ("Holding", "End weight", "Volatility contribution", "Worst session · USD", "Drawdown · USD"),
                        rows)
    if volatility:
        html += ("<small>Contributions add up to annualized volatility in percentage points (pp). "
                 "They reflect each holding’s daily move, prior weight and co-movement with the stocks combined. "
                 "A negative contribution offset some volatility.</small>")
    else:
        html += ("<small>Combined daily returns had no measurable variation, "
                 "so volatility contributions are unavailable.</small>")
    if drawdown:
        html += ("<small>Dollar changes use the same dates for every holding. The worst session is the largest "
                 "one-session percentage loss. Drawdown runs from a closing high to the deepest decline.</small>")
    return html


@dataclass(frozen=True)
class DownSession:
    day: str
    fund: float
    stocks: float
    contributions: dict[str, float]

    @property
    def gap(self):
        difference = self.stocks - self.fund
        return 0. if abs(difference) < 8 * float_info.epsilon * 100 else difference


def _down_sessions(window, symbol):
    """Use the exact benchmark interval matched in Performance and the verified fixed shares."""
    benchmark = window["benchmarks"][symbol]
    prices = benchmark.get("closes", ())
    dates = window.get("dates", ())
    if (window["reason"] or benchmark["reason"] or len(prices) != 22 or len(prices) != len(dates)
            or any(type(p) not in (int, float) or not 1e-20 <= p <= 1e20 for p in prices)):
        return None
    paths = window["holding_paths"]
    sessions = []
    for i in range(1, len(prices)):
        if prices[i] >= prices[i - 1]:
            continue
        opening = fsum(p["closes"][i - 1] * p["shares"] for p in paths.values())
        parts = {ticker: (p["closes"][i] - p["closes"][i - 1]) * p["shares"] / opening * 100
                 for ticker, p in paths.items()}
        stocks = fsum(parts.values())
        if abs(stocks) < 8 * float_info.epsilon * 100:
            stocks = 0.
        sessions.append(DownSession(dates[i], (prices[i] / prices[i - 1] - 1) * 100, stocks, parts))
    return tuple(sessions)


def _benchmark_periods(window, days):
    """Match the two stock-risk windows by return end date, before filtering on fund declines."""
    dates = window["dates"]
    return [[d for d in days if d.day in ends] for ends in (dates[-20:-10], dates[-10:])]


def _benchmark_trend(window, days, *, groups=None):
    dates = window["dates"]
    periods = _benchmark_periods(window, days)
    rows = [
        ("Closing dates", f"{dates[-21]} to {dates[-11]}", f"{dates[-11]} to {dates[-1]}", "—"),
        ("Fund fell", *(f"{len(p)} of 10" for p in periods), "—"),
        ("Stocks also fell", *(f"{sum(d.stocks < 0 for d in p)} of {len(p)}" if p else "—" for p in periods), "—"),
    ]

    def add_average(name, measure, unit):
        means = [fmean(measure(d) for d in p) if p else None for p in periods]
        rows.append(_loss_change(name, *means, unit))

    add_average("Avg fund", lambda d: d.fund, "%")
    add_average("Avg stocks", lambda d: d.stocks, "%")
    add_average("Avg gap", lambda d: d.gap, " pp")
    if groups is None:
        groups = {f"{ticker} contribution": (ticker,) for ticker in window["holding_paths"]}
    for label, names in groups.items():
        add_average(label, lambda d, tickers=names: fsum(d.contributions[t] for t in tickers), " pp")
    return rows


def _gap_contributions(window, day):
    """Subtract the return the same opening dollars would have earned in the fund."""
    opening = window["dates"].index(day.day) - 1
    values = {t: p["closes"][opening] * p["shares"] for t, p in window["holding_paths"].items()}
    total = fsum(values.values())
    parts = {}
    for name, value in values.items():
        part = day.contributions[name] - day.fund * (value / total)
        parts[name] = 0. if abs(part) < 8 * float_info.epsilon * 100 else part
    return parts


def _render_gap_review(st, window, days, symbol, *, groups=None):
    periods = _benchmark_periods(window, days)
    if not any(periods):
        return
    if groups is None:
        groups = {ticker: (ticker,) for ticker in window["holding_paths"]}
    totals, detail = [], []
    for label, period in zip(("Earlier", "Latest"), periods, strict=True):
        observations = []
        for d in period:
            parts = _gap_contributions(window, d)
            values = (d.gap, *(fsum(parts[t] for t in names) for names in groups.values()))
            observations.append(values)
            detail.append((f"{label} · {d.day}", *(_signed_change(v, " pp") for v in values)))
        totals.append([fmean(series) for series in zip(*observations)] if period else [None] * (1 + len(groups)))
    names = (f"Stocks − {symbol}", *groups)
    rows = [_loss_change(name, before, after, " pp") for name, before, after in zip(names, *totals, strict=True)]
    headers = ("Average gap", "Earlier 10", "Latest 10", "Change")
    body = view._table(f"Contributions to the gap vs {symbol}", headers, rows)
    body += view._table(f"Daily gaps vs {symbol}", ("Session", *names), detail)
    st.html(view._wrap(
        f"<details><summary>What explains the gap to {symbol} on down days?</summary>"
        "<small>Each stock’s return minus the fund return is weighted by its share of the portfolio at the "
        "previous close. A stock can fall and still contribute positively if the fund fell more. "
        "Contributions add to the gap before rounding. Each average uses only fund declines in that period.</small>"
        + body + "</details>"))


def assumption_groups(identities, memberships):
    """Keep the issuer key until display and count each held stock under exactly one set of links."""
    buckets = {}
    for key in identities:
        numbers = memberships.get(key, ())
        label = " + ".join(f"#{n}" for n in sorted(numbers)) or "Unlinked"
        buckets.setdefault(label, []).append(key)
    return {f"{label} · {', '.join(k[0] for k in keys)}": keys for label, keys in buckets.items()}


def _linked_reversals(st, window, opening, memberships, baskets, *, drawdown_limit=None):
    """Apply only the reviewed current links. Keep departed holdings in their own group."""
    dates = window["dates"]
    latest = window["holding_paths"]
    identities = [(name, path["sec_cik"]) for name, path in latest.items()]
    groups = {label: [k[0] for k in keys] for label, keys in assumption_groups(identities, memberships).items()}
    former = sorted(opening.keys() - latest.keys())
    if former:
        groups["Former holdings · " + ", ".join(former)] = former
    if losses := _mix_drawdowns(dates, baskets, drawdown_limit=drawdown_limit, groups=groups):
        st.html(view._wrap(losses))
    trends = [_trend_measures(dates, _values({"holding_paths": paths}), list(basket.values()))
              for paths, basket in zip((opening, latest), baskets, strict=True)]
    if detail := _trend_drivers(*trends, groups, linked=True):
        st.html(view._wrap(
            '<details><summary>Which business links contributed to opposite risk trends?</summary>'
            f'<small>Earlier 10 · {dates[-21]} to {dates[-11]} / Latest 10 · {dates[-11]} to {dates[-1]}. '
            'Both mixes hold shares fixed. Each stock counts once under its current combination of reviewed '
            'links. Former holdings stay separate. Links may have been recorded later and cannot establish '
            'a cause.</small>' + detail + '</details>'))
    sessions = _opposite_sessions(dates, baskets)
    if not sessions:
        return
    with st.expander("Which business links contributed when a gain became a loss or a loss became a gain?"):
        day = st.selectbox("Session with opposite returns", tuple(reversed(sessions)))
        bases, moves = sessions[day]
        with localcontext() as ctx:
            ctx.prec = 128
            rows = []
            for label, names in groups.items():
                parts = [100 * sum(change.get(name, 0) for name in names) / base
                         for change, base in zip(moves, bases, strict=True)]
                rows.append(_loss_change(label, *parts, " pp"))
            totals = [100 * sum(change.values()) / base for change, base in zip(moves, bases, strict=True)]
            rows.append(_loss_change("Stocks", *totals, "%"))
        fields = ("Selected links", "Opening shares", "Latest shares", "Difference")
        st.html(view._wrap(view._table("Business links on a return reversal", fields, rows)))
        st.caption("Each stock counts once under its current combination of reviewed links. Contributions use the "
                   "previous close’s total stock value for each fixed mix. Former holdings remain separate. "
                   "The links may have been saved later. These price changes cannot establish a common cause.")


def render_overlap_benchmarks(st, window, memberships, sources):
    """Partition by exact, reviewed link combinations. All stocks remain in the denominator."""
    if window["reason"]:
        st.caption("Fund comparisons need 22 matching closes for every stock, including unlinked holdings.")
        return
    identities = [(ticker, path["sec_cik"]) for ticker, path in window["holding_paths"].items()]
    groups = {label: [k[0] for k in keys] for label, keys in assumption_groups(identities, memberships).items()}
    st.caption("Each holding appears once under its exact combination of selected assumptions. "
               "The numbers refer to the links reviewed above. Today's links and shares apply to both periods. "
               "These moves cannot establish what caused a change.")
    for symbol in ("SPY", "QQQ"):
        days = _down_sessions(window, symbol)
        if days is None:
            st.caption(f"{symbol} · Need 22 fund closes matching the stock dates.")
            continue
        columns = ("Measure or links", "Earlier 10", "Latest 10", "Change")
        rows = _benchmark_trend(window, days, groups=groups)
        st.markdown(f"**When {symbol} fell**")
        st.html(view._wrap(view._table(f"Assumption links on {symbol} down days", columns, rows)))
        _render_gap_review(st, window, days, symbol, groups=groups)
    st.caption("Each ten-session period includes only days the fund fell, even when your stocks rose. "
               "Contributions use the previous close’s full stock value and sum to the average stock return. "
               "The gap is stocks minus fund in percentage points (pp). A dash indicates no comparison.")
    for source in sources:
        st.caption(source)


def _render_down_days(st, window, sources, label):
    funds = {symbol: _down_sessions(window, symbol) for symbol in ("SPY", "QQQ")}
    if all(days is None for days in funds.values()):
        st.caption("To compare down days, refresh SPY or QQQ for the same 22 closes as the stocks.")
        return
    with st.expander("How stocks moved when SPY or QQQ fell"):
        st.caption(f'{label} · {window["start"]} to {window["end"]} · Each row uses just the sessions when that fund fell. '
                   'Averages are arithmetic daily returns at fixed shares. The gap is stocks minus fund in '
                   'percentage points (pp). Cash, trades, dividends and fees are excluded.')
        rows = []
        for symbol, days in funds.items():
            if not days:
                status = "0 of 21" if days is not None else "Need matching closes"
                rows.append((symbol, status, "—", "—", "—", "—"))
                continue
            stocks = fmean(d.stocks for d in days)
            fund = fmean(d.fund for d in days)
            rows.append((symbol, f"{len(days)} of 21", f"{sum(d.stocks < 0 for d in days)} of {len(days)}",
                         view.pct(fund), view.pct(stocks), _signed_change(fmean(d.gap for d in days), " pp")))
        headers = ("Fund", "Fund fell", "Stocks also fell", "Avg fund", "Avg stocks", "Avg gap")
        st.html(view._wrap(view._table("Benchmark down days", headers, rows)))
        choices = [symbol for symbol, days in funds.items() if days]
        if choices:
            symbol = st.selectbox("Show days when this fund fell", choices, key="hp-down-fund")
            trend = _benchmark_trend(window, funds[symbol])
            headers = ("Measure", "Earlier 10", "Latest 10", "Change")
            st.html(view._wrap(view._table(f"Trend on {symbol} down days", headers, trend)))
            _render_gap_review(st, window, funds[symbol], symbol)
            st.caption(f"Each period uses only the days {symbol} fell in those ten sessions. "
                       "The earliest of the 21 sessions stays in the full summary and daily detail only. "
                       "A dash in an average means no down days. Compare sample sizes before interpreting changes. "
                       "Holding contributions sum to the average stock return before rounding.")
            columns = ("Session", symbol, "Stocks", "Gap", *(f"{t} · pp" for t in window["holding_paths"]))
            detail = [(d.day, view.pct(d.fund), view.pct(d.stocks), _signed_change(d.gap, " pp"),
                       *(view.pct(x, unit="") for x in d.contributions.values())) for d in reversed(funds[symbol])]
            st.html(view._wrap(view._table(f"Stocks on {symbol} down days", columns, detail)))
            st.caption("Each holding’s contribution uses the previous close’s stock weight. "
                       "Contributions sum to the stock return before rounding.")
        for line in sources:
            if line.startswith(("SPY", "QQQ")):
                st.caption(line)


def _trend_gap(result):
    """Count the same validated 21-session windows used by Performance, with the full sheet as denominator."""
    rows = result["positions"]
    unknown = result["unknown_splits"]
    missing = [row for row in rows if row["returns_pct"]["21"] is None]
    if not missing and not unknown:
        return "Check that the 21-session price history agrees with the displayed positions and totals."
    count = len(rows)
    if count == 1:
        summary = "22 matching closes" if not missing else "Fewer than 22 matching closes"
        if not unknown:
            summary += " · Split check available"
    else:
        summary = (f"{count - len(missing)} of {count} holdings have 22 matching closes · "
                   f"{count - len(unknown)} of {count} have split checks")
    lines = [f"21-session risk through {result['as_of']} · {summary}."]
    if unknown:
        lines.append("Split check missing · " + ", ".join(unknown) + ".")
    groups = {}
    for row in missing:
        groups.setdefault(row.get("first_missing_close"), []).append(row["ticker"])
    for gap, tickers in groups.items():
        detail = f"First missing close {gap}" if gap else "Check trading dates"
        lines.append(f"{', '.join(tickers)} · {detail}.")
    return " ".join(lines)


def _risk_problem(result):
    if result.get("history_unverified"):
        return "Verify Monitor history to review stock risk."
    if result["reason"] or not result["as_of"]:
        return "Stock risk needs verified USD closes on the same date for every holding."
    if result["unknown_splits"]:
        return _trend_gap(result)
    if result["positions_as_of"] and result["positions_as_of"] > result["as_of"]:
        return "Stock risk needs closing prices on or after the saved position date."
    return ""


def _risk_label(result, confirmed):
    label = "Historical stock risk · expired closes" if result["historical"] else "Stock risk"
    return label if confirmed else label + " · Provisional estimates"


def printable_drawdown(result, profile):
    """Only attach a recovery calculation for the same dated sheet and complete stock paths."""
    if _risk_problem(result) or profile.as_of != result["positions_as_of"]:
        return ""
    shares = {p.identity: p.shares for p in profile.positions}
    if shares != {(r["ticker"], r["sec_cik"]): r["shares"] for r in result["positions"]}:
        return ""
    drivers = _drivers(result)
    if not drivers:
        return ""
    window = result["horizons"]["21"]
    label = _risk_label(result, profile.confirmed)
    note = (f"{label} · {window['start']} to {window['end']} · fixed shares · "
            f"Max drawdown {view.pct(result['totals']['drawdown_pct'])}")
    return ("<h2>Drawdown and recovery · 21 sessions</h2>"
            + view._wrap(f"<small>{view._e(note)}</small>" + _active_drawdown(window, drivers[2])))


def render_holdings_risk(st, result, *, confirmed, sources=(), opening_window=None, checks=None, today=None,
                         benchmarks=None, now=None, drawdown_limit=None):
    """Show closing concentration independently of longer-window availability."""
    if problem := _risk_problem(result):
        st.caption(problem)
        return

    rows = sorted(result["positions"], key=lambda row: row["weight_pct"], reverse=True)
    effective = 1 / sum((row["weight_pct"] / 100) ** 2 for row in rows)
    cards = []
    if len(rows) > 1:
        leaders, weight = leading_weight(stock_values(result["positions"]), 2)
        cards.append(view._card("Top two weights", view.pct(weight, signed=False), leaders))
    count = f"Across {len(rows)} stocks" if len(rows) > 1 else "One stock"
    cards.append(view._card("Effective holdings", f"{effective:.2f}", count))
    drivers = _drivers(result)
    if drivers:
        _, session, drawdown = drivers
        cards.extend((_loss_card("Worst session", session), _loss_card("Max drawdown", drawdown)))
    label = _risk_label(result, confirmed)
    html = f'<h4>{view._e(label)} · {view._e(result["as_of"])}</h4>'
    html += '<div class="hp-cards">' + "".join(cards) + "</div>"
    html += ("<small>The effective count is the number of equal weights with the same concentration. "
             "It uses closing stock weights and ignores co-movement.</small>")
    if drivers:
        html += _attribution(result, *drivers)
        html += _active_drawdown(result["horizons"]["21"], drawdown)
        trend_table, trend = _trend_table(result["horizons"]["21"])
        html += trend_table
        html += _mix_table(result, opening_window, checks, today, confirmed, trend, drawdown_limit)
    else:
        html += f"<small>{view._e(_trend_gap(result))}</small>"
    st.html(view._wrap(html))
    if drivers:
        _render_down_days(st, result["horizons"]["21"], sources, label)
        if benchmarks is not None and st.checkbox("Show 63-session beta vs SPY and QQQ", key="hp-beta"):
            from src.holdings_beta import render_beta

            render_beta(st, result, checks, benchmarks, now=now, label=label, sources=sources,
                        opening_window=opening_window, confirmed=confirmed)
        if (benchmarks is not None and len(rows) > 1
                and st.checkbox("Which holdings fell short together after adjusting for a fund?", key="hp-adjusted")):
            from src.holdings_adjusted_moves import render_adjusted

            return render_adjusted(st, result, checks, benchmarks, now=now, label=label, sources=sources)
