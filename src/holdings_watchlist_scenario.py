"""Session-only comparison of historical price paths at a user-specified starting weight."""
from dataclasses import dataclass
from decimal import Decimal, localcontext
from hashlib import sha256

from src import holdings_review as view
from src.holdings_concentration import leading_weight, stock_exposure
from src.holdings_risk import _worst_losses, assumption_groups, drawdown_timing
from src.holdings_scenarios import scenario_rate, scenario_weight


@dataclass(frozen=True)
class _MixClose:
    date: str
    stocks: dict[tuple[str, str], Decimal]
    candidate: Decimal
    total: Decimal


@dataclass(frozen=True)
class MixExposure:
    revision: str
    closing_weight: Decimal
    path: tuple[_MixClose, ...]
    crossings: dict[tuple[int, int], str]


@dataclass(frozen=True)
class _MixReplay:
    windows: list
    events: list
    recovery: list
    closing_weight: Decimal
    concentration: list
    limits: list
    path: tuple[_MixClose, ...]
    duration: str
    crossings: dict[tuple[int, int], str]


def _change(path, start, end):
    opening = sum(path[start].values())
    return scenario_rate((sum(path[end].values()) - opening) * 100 / opening)


def _drawdown(dates, path):
    _, loss = _worst_losses(dates, path)
    if not loss:
        return None, "No decline"
    peak, trough = loss["dates"]
    return (peak, trough), _change(path, dates.index(peak), dates.index(trough))


def _limit_history(dates, baskets, limits):
    """Apply today's review levels independently to the two fixed baskets at each close."""
    def only(days):
        return f"{len(days)} · {min(days)}" if days else "0"

    rows = []
    for key, count, label in (("largest", 1, "Largest"), ("top_two", 2, "Top two")):
        if not limits or key not in limits:
            continue
        limit = Decimal(limits[key])
        current, combined = set(), set()
        comparable = len(baskets[0][0]) >= count
        for day, (held, mix) in zip(dates, baskets, strict=True):
            if comparable and leading_weight(held, count)[1] > limit:
                current.add(day)
            if leading_weight(mix, count)[1] > limit:
                combined.add(day)
        rows.append((f"{label} · {limit:.2f}%", str(len(current)) if comparable else "—", str(len(combined)),
                     only(combined - current) if comparable else "—", only(current - combined) if comparable else "—"))
    return rows


def _mix_concentration(ticker, dates, baskets, weights):
    """Re-rank at the candidate's first peak weight, even when it comes from losses elsewhere."""
    def leaders(basket, count):
        if len(basket) < count:
            return "—"
        names, weight = leading_weight(basket, count)
        return f"{names} · {weight:.2f}%"

    peak = max(range(len(weights)), key=weights.__getitem__)
    points = {0: "Opening", len(dates) - 1: "Latest"}
    points[peak] = points[peak] + " · peak weight" if peak in points else "Peak weight"
    rows = []
    for i, label in sorted(points.items()):
        held, combined = baskets[i]
        candidate = combined[ticker]
        rank = str(1 + sum(value > candidate for value in held.values()))
        if candidate in held.values():
            rank = "Tied for " + rank
        rows.append((label, dates[i], scenario_weight(weights[i]), rank, leaders(held, 1), leaders(combined, 1),
                     leaders(held, 2), leaders(combined, 2)))
    return rows


def _interval_returns(values, mix, left, right):
    base = sum(mix[left].values())
    parts = [scenario_rate((mix[right][k] - mix[left][k]) * 100 / base, " pp")
             for k in ("stocks", "candidate")]
    return _change(values, left, right), _change(mix, left, right), *parts


def _mix_recovery(dates, values, mix, left, trough):
    """Compare each basket with its own value on the stock peak date, including ties."""
    if trough == len(dates) - 1:
        return []
    events = {}
    for label, path in (("Stocks", values), ("Mix", mix)):
        high = sum(path[left].values())
        regained = next((i for i in range(trough, len(dates)) if sum(path[i].values()) >= high), None)
        if regained is None:
            index, status = len(dates) - 1, "still below"
        else:
            index = regained
            status = "at or above at trough" if index == trough else "regained"
            if sum(path[-1].values()) < high:
                status += " · Now below" if index == trough else " · Below again"
        events.setdefault(index, []).append(f"{label} {status}")
    return [(dates[i], " / ".join(events[i]), *_interval_returns(values, mix, left, i)) for i in sorted(events)]


def _mix_windows(dates, prices, values, percent, *, ticker, limits=None):
    """Start once at equal total capital. Only the candidate's relative weight is hypothetical."""
    if type(percent) not in (int, float) or not 0 < percent < 100:
        raise ValueError("Enter a starting weight greater than 0% and less than 100%.")
    if len(dates) != 22 or len(prices) != len(dates) or len(values) != len(dates):
        raise ValueError("This test needs 22 matching closes.")
    weight = Decimal(str(percent))
    rows, events = [], {}
    with localcontext() as ctx:
        ctx.prec = 128
        opening = sum(values[0].values())
        # Multiply both components by the initial candidate price. Keeping a common scale
        # avoids rounding hypothetical share quantities before comparing tied peaks.
        stock_scale = (100 - weight) * prices[0]
        mix = [dict(stocks=stock_scale * sum(held.values()),
                    candidate=weight * opening * price)
               for held, price in zip(values, prices, strict=True)]
        weights = [row["candidate"] * 100 / sum(row.values()) for row in mix]
        baskets, path = [], []
        for day, positions, row in zip(dates, values, mix, strict=True):
            scaled = {key: amount * stock_scale for key, amount in positions.items()}
            path.append(_MixClose(day, scaled, row["candidate"], sum(row.values())))
            held = {name: amount for (name, _), amount in scaled.items()}
            baskets.append((held, {**held, ticker: row["candidate"]}))
        concentration = _mix_concentration(ticker, dates, baskets, weights)
        history = _limit_history(dates, baskets, limits)
        for label, start, end in (("Full 21", 0, 21), ("Earlier 10", 1, 11), ("Latest 10", 11, 21)):
            window = slice(start, end + 1)
            stock_pair, stocks = _drawdown(dates[window], values[window])
            mix_pair, combined = _drawdown(dates[window], mix[window])
            rows.append((label, scenario_weight(weights[start]), scenario_weight(weights[end]), _change(values, start, end),
                         _change(mix, start, end), stocks, combined))
            if start == 0:
                if stock_pair:
                    events[stock_pair] = "Stocks"
                if mix_pair:
                    events[mix_pair] = "Both" if mix_pair == stock_pair else "Mix"
        comparisons, recovery = [], []
        for (peak, trough), name in events.items():
            left, right = dates.index(peak), dates.index(trough)
            comparisons.append((name, peak, trough, *_interval_returns(values, mix, left, right)))
            if name in ("Stocks", "Both"):
                recovery = _mix_recovery(dates, values, mix, left, right)
    duration, crossings = drawdown_timing(dates, (values, mix), ("Stocks", "Mix"),
                                          drawdown_limit=(limits or {}).get("drawdown"))
    return _MixReplay(rows, comparisons, recovery, weights[-1], concentration, history, tuple(path), duration, crossings)


def render_candidate_mix(st, ticker, dates, prices, values, key, *, limits=None):
    with st.expander(f"Would including {ticker} have changed the largest decline?"):
        st.caption(f"Start on {dates[0]} with the same total value. Reduce all current stock weights "
                   f"proportionally to make room for {ticker}. Let weights drift with prices through {dates[-1]}. "
                   "This research scenario leaves your holdings and exposure totals unchanged.")
        token = sha256(repr((dates, prices, values)).encode()).hexdigest()[:24]
        weight = st.number_input(f"Hypothetical opening weight for {ticker} (%)", value=None,
                                 min_value=0., max_value=100., step=0.5, key=f"{key}-mix-{token}")
        if weight is None:
            return
        try:
            replay = _mix_windows(dates, prices, values, weight, ticker=ticker, limits=limits)
        except ValueError as exc:
            st.caption(str(exc))
            return
        columns = ("Sessions", f"{ticker} start", f"{ticker} end", "Stock return", "Mix return",
                   "Stock drawdown", "Mix drawdown")
        st.html(view._wrap(view._table("Fixed opening mix versus current stocks", columns, replay.windows)))
        st.caption(f"The two ten-session windows start at the {dates[1]} and {dates[11]} closes. "
                   "Neither resets the weights. Each series sets its own peak and trough. "
                   "Price changes exclude cash, trading costs and dividends. They cannot predict diversification.")
        if replay.events:
            columns = ("Dates set by", "Peak", "Trough", "Stock return", "Mix return",
                       "Stocks in mix", f"{ticker} in mix")
            st.html(view._wrap(view._table("Compare drawdowns on the same dates", columns, replay.events)))
            st.caption("The last two columns split the mix return using weights at each peak. "
                       "These full-window declines can overlap. Read each row separately.")
            if replay.recovery:
                fields = ("Close", "Starting value", "Stock return", "Mix return", "Stocks in mix", f"{ticker} in mix")
                title = "Recovery from the stock portfolio’s largest decline"
                peak, trough = next(row[1:3] for row in replay.events if row[0] in ("Stocks", "Both"))
                st.html(view._wrap(f"<details><summary>Did including {view._e(ticker)} change recovery?</summary>"
                                   f"<small>Stock peak {peak} · Trough {trough}. Compare each basket with its own "
                                   "value on the stock peak date. Rows show the first close at or above that value "
                                   "from the trough onward, or the latest close if still below. Contributions use "
                                   "weights on the stock peak date.</small>" + view._table(title, fields, replay.recovery)
                                   + "</details>"))
            st.html(view._wrap(replay.duration))
        columns = ("Point", "Close", f"{ticker} weight", f"{ticker} rank", "Largest stock", "Largest in mix",
                   "Top two stocks", "Top two in mix")
        st.html(view._wrap(view._table("Watchlist weight and concentration", columns, replay.concentration)))
        st.caption(f"Peak weight is the first of the 22 closes when {ticker} reached its highest share of the mix. "
                   "It can gain weight while its price stays flat. Compare the largest holdings with and without "
                   "the candidate on the same dates. Ranks use unrounded values.")
        if replay.limits:
            columns = ("Current limit", "Stocks above", "Mix above", "Mix only · first date", "Stocks only · first date")
            st.html(view._wrap(view._table("Concentration above saved limits", columns, replay.limits)))
            st.caption("Counts cover all 22 closes. Only weights strictly above today's limit at two decimals count. "
                       "The final columns count dates above the limit in just one basket and show the first such date. "
                       "A top-two comparison needs two current holdings. This replay creates no alerts.")
        return MixExposure(f"{key}-{token}-{weight}", replay.closing_weight, replay.path, replay.crossings)


def _link_groups(path, memberships, proposed):
    """Each group is a separate question. The candidate counts at most once per group."""
    numbers = set().union(*memberships.values())
    if (not proposed or not proposed <= numbers or not path
            or any(not memberships.keys() <= close.stocks.keys() for close in path)):
        return []
    groups = [(f"#{n}", {k for k, links in memberships.items() if n in links}, n in proposed)
              for n in sorted(numbers)]
    groups.append(("Any selected", memberships.keys(), True))
    groups.append(("Two or more", {k for k, links in memberships.items() if len(links) >= 2}, len(proposed) >= 2))
    return groups


def _link_weights(path, memberships, proposed):
    rows = []
    with localcontext() as ctx:
        ctx.prec = 128
        for name, keys, included in _link_groups(path, memberships, proposed):
            peak = Decimal(0)
            details = ("—", "—", "—")
            for close in path:
                held = sum((close.stocks[key] for key in keys), Decimal(0))
                extra = close.candidate if included else Decimal(0)
                linked = (held + extra) * 100 / close.total
                if linked > peak:
                    peak = linked
                    contribution = view.pct(extra * 100 / close.total, unit=" pp", signed=False)
                    details = (scenario_weight(peak), close.date, contribution)
            latest = path[-1]
            held, current = stock_exposure(latest.stocks, keys)
            without = held * 100 / latest.total
            closing = (held + (latest.candidate if included else 0)) * 100 / latest.total
            rows.append((name, scenario_weight(current), scenario_weight(without), scenario_weight(closing),
                         scenario_rate(closing - current, " pp"), *details))
    return rows


def _shared_tradeoffs(path, memberships, proposed, ticker):
    """Find lower name concentration and higher linked weight on the same close."""
    groups = _link_groups(path, memberships, proposed)
    if not groups:
        return []
    lower = {"Largest": [], "Top two": []}
    for close in path:
        held = {name: amount for (name, _), amount in close.stocks.items()}
        if ticker in held or len(held) != len(close.stocks):
            return []
        mix = held | {ticker: close.candidate}
        for label, count in (("Largest", 1), ("Top two", 2)):
            if len(held) < count:
                continue
            start = leading_weight(held, count)[1]
            end = leading_weight(mix, count)[1]
            if end < start:
                lower[label].append((close, f"{start:.2f}% → {end:.2f}%"))
    rows = []
    with localcontext() as ctx:
        ctx.prec = 128
        for group, keys, linked in groups:
            if not linked:
                continue
            for measure, points in lower.items():
                matches = []
                for close, change in points:
                    amount, current = stock_exposure(close.stocks, keys)
                    combined = (amount + close.candidate) * 100 / close.total
                    if round(combined, 2) > round(current, 2):
                        matches.append((combined - current, close.date, change, f"{current:.2f}% → {combined:.2f}%"))
                if matches:
                    increase, day, concentration, exposure = max(matches, key=lambda m: m[0])
                    rows.append((group, measure, f"{len(matches)} of {len(path)}", day, concentration, exposure,
                                 scenario_rate(increase, " pp")))
    return rows


def _crossing_rows(path, crossings, memberships, proposed, ticker):
    """Price both baskets over each distinct interval, using one group per held issuer."""
    if not crossings or not _link_groups(path, memberships, proposed):
        return []
    identities = path[0].stocks.keys()
    if any(close.stocks.keys() != identities for close in path) or any(k[0] == ticker for k in identities):
        return []
    groups = assumption_groups(identities, memberships)
    possible = " + ".join(f"#{n}" for n in sorted(proposed))
    rows = []
    with localcontext() as ctx:
        ctx.prec = 128
        for (peak, first), label in crossings.items():
            start, end = path[peak], path[first]
            dates = label, start.date, end.date
            base = sum(start.stocks.values())
            for name, keys in groups.items():
                move = sum(end.stocks[k] - start.stocks[k] for k in keys)
                rows.append((*dates, name, scenario_rate(100 * move / base, " pp"),
                             scenario_rate(100 * move / start.total, " pp")))
            added = 100 * (end.candidate - start.candidate) / start.total
            rows.append((*dates, f"{possible} · {ticker} (hypothetical)", "—", scenario_rate(added, " pp")))
            rows.append((*dates, "Basket return", scenario_rate(100 * (sum(end.stocks.values()) - base) / base),
                         scenario_rate(100 * (end.total - start.total) / start.total)))
    return rows


def render_candidate_links(st, comparison, memberships, assumptions, consent):
    exposure = comparison.mix
    ticker = comparison.ticker
    proposed = st.multiselect(f"Possible links for {ticker} in this mix", list(assumptions),
                              format_func=lambda n: f"#{n} · {assumptions[n]}",
                              key=f"hp-candidate-links-{consent}-{exposure.revision}")
    if not proposed:
        return
    rows = _link_weights(exposure.path, memberships, set(proposed))
    if not rows:
        return
    st.caption(f"At the {comparison.dates[-1]} close, {ticker} would represent "
               f"{scenario_weight(exposure.closing_weight)} of the mix. Compare the same mix with no "
               "candidate links and with the possible links you selected.")
    columns = ("Assumption", "Current stocks", "Mix without links", "Mix with links", "Change vs current",
               "Peak with links", "First peak", f"From {ticker} at peak")
    st.html(view._wrap(view._table("Candidate and shared exposure", columns, rows)))
    st.caption("The first four figures use the latest close. The peak uses all 22 closes and applies today's "
               "selected links throughout. The last column shows the candidate's contribution to that peak in "
               "percentage points. A dash means the group had no exposure.")
    st.caption("Each holding counts once per row. Rows can overlap. The change compares the linked mix "
               "with current stocks. A link is a hypothesis about exposure. It gives no direction or size "
               "for a price move. No business links are saved.")
    if moves := _crossing_rows(exposure.path, exposure.crossings, memberships, set(proposed), ticker):
        with st.expander("Which holdings contributed when a decline first crossed the limit?"):
            fields = ("Dates set by", "Prior high", "First crossing", "Links and holdings", "Stocks", "Mix")
            title = "Contributions at the first drawdown limit crossing"
            st.html(view._wrap(view._table(title, fields, moves)))
            st.caption(f"Each basket sets its own dates. Compare both over each interval using their respective "
                       f"starting values. Each stock counts once under its selected links. {ticker} appears "
                       "separately with its proposed links. Today’s links cannot establish why prices moved.")
    if conflicts := _shared_tradeoffs(exposure.path, memberships, set(proposed), ticker):
        with st.expander("Did lower concentration hide more shared exposure?"):
            fields = ("Assumption", "Lower weight", "Closes", "Date", "Stock weight", "Linked weight", "Linked change")
            st.html(view._wrap(view._table("Lower concentration with more shared exposure", fields, conflicts)))
            st.caption(f"Count closes when adding {ticker} reduced the largest or top-two weight and raised "
                       "the weight tied to this assumption, comparing both at two decimals. Each row shows "
                       "the first date of the largest linked increase among those closes. Arrows compare current "
                       "stocks with the hypothetical mix on that date. Overlapping rows cannot be added.")
