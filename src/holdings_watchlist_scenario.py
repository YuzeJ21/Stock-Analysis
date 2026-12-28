"""Session-only comparison of historical price paths at a user-specified starting weight."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from hashlib import sha256

from src import holdings_review as view
from src.holdings_concentration import leading_weight, stock_exposure
from src.holdings_risk import _below_high, _worst_losses, assumption_groups, drawdown_timing
from src.holdings_scenarios import scenario_rate, scenario_weight
from src.holdings_sessions import close_time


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
    intervals: dict[tuple[int, int], str]


@dataclass(frozen=True)
class _MixReplay:
    windows: list
    events: list
    recoveries: dict[str, list]
    closing_weight: Decimal
    concentration: list
    limits: list
    path: tuple[_MixClose, ...]
    duration: str
    intervals: dict[tuple[int, int], str]


@dataclass(frozen=True)
class _ShortlistReplay:
    rows: list
    longer: list[str]
    paths: dict[str, tuple[_MixClose, ...]]
    declines: dict[tuple[str, str], list[str]]


def _return_rate(path, start, end):
    opening = sum(path[start].values())
    return (sum(path[end].values()) - opening) * 100 / opening


def _change(path, start, end):
    return scenario_rate(_return_rate(path, start, end))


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


def _contributions(mix, left, right):
    base = sum(mix[left].values())
    return tuple(scenario_rate((mix[right][k] - mix[left][k]) * 100 / base, " pp")
                 for k in ("stocks", "candidate"))


def _interval_returns(values, mix, left, right):
    return _change(values, left, right), _change(mix, left, right), *_contributions(mix, left, right)


def _mix_recovery(dates, values, mix, left, trough):
    """Compare each basket with its own value on the selected peak date, including ties."""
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


def _mix_path(dates, prices, values, percent):
    """Start once at equal total capital. Only the candidate's relative weight is hypothetical."""
    if type(percent) not in (int, float) or not 0 < percent < 100:
        raise ValueError("Enter a starting weight greater than 0% and less than 100%.")
    if len(dates) != 22 or len(prices) != len(dates) or len(values) != len(dates):
        raise ValueError("This test needs 22 matching closes.")
    weight = Decimal(str(percent))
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
        path = []
        for day, positions, row in zip(dates, values, mix, strict=True):
            scaled = {key: amount * stock_scale for key, amount in positions.items()}
            path.append(_MixClose(day, scaled, row["candidate"], sum(row.values())))
    return tuple(path), mix, weights


def _mix_windows(dates, prices, values, percent, *, ticker, limits=None):
    path, mix, weights = _mix_path(dates, prices, values, percent)
    rows, events = [], {}
    with localcontext() as ctx:
        ctx.prec = 128
        baskets = []
        for close in path:
            held = {name: amount for (name, _), amount in close.stocks.items()}
            baskets.append((held, {**held, ticker: close.candidate}))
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
        comparisons, recoveries, intervals = [], {}, {}
        for (peak, trough), name in events.items():
            left, right = dates.index(peak), dates.index(trough)
            comparisons.append((name, peak, trough, *_interval_returns(values, mix, left, right)))
            intervals[left, right] = f"Worst · {name}"
            if recovery := _mix_recovery(dates, values, mix, left, right):
                recoveries[name] = recovery
    duration, crossings = drawdown_timing(dates, (values, mix), ("Stocks", "Mix"),
                                          drawdown_limit=(limits or {}).get("drawdown"))
    for pair, name in crossings.items():
        reason = f"First crossing · {name}"
        intervals[pair] = f"{intervals[pair]} / {reason}" if pair in intervals else reason
    return _MixReplay(rows, comparisons, recoveries, weights[-1], concentration, history, path, duration, intervals)


def _shortlist_mixes(dates, values, series, weight):
    """Compare the same capital and dates with only one unheld company in each test."""
    rows, longer, paths, declines = [], [], {}, {}

    def measure(name, path, weights):
        pair, loss = _drawdown(dates, path)
        if pair:
            declines.setdefault(pair, []).append(name)
        history = _below_high(dates, path)
        exposure = (scenario_weight(max(weights)), scenario_weight(weights[-1])) if weights else ("—", "—")
        rows.append((name, *exposure, _change(path, 0, -1), loss, *(pair or ("—", "—")),
                     history.longest, history.active))
        return history, loss

    with localcontext() as ctx:
        ctx.prec = 128
        baseline, stock_loss = measure("Stocks alone", values, None)
        for ticker, prices in series.items():
            paths[ticker], path, weights = _mix_path(dates, prices, values, weight)
            history, loss = measure(ticker, path, weights)
            if (loss != stock_loss and history.longest > baseline.longest
                    and max(history.declines) < max(baseline.declines)):
                longer.append(ticker)
    return _ShortlistReplay(rows, longer, paths, declines)


def _shortlist_interval(values, paths, left, right):
    """Use each basket's actual capital at the chosen peak, including weight drift."""
    with localcontext() as ctx:
        ctx.prec = 128
        stocks = _return_rate(values, left, right)
        rows = [("Stocks alone", "—", scenario_rate(stocks, " pp"), "—", scenario_rate(stocks), "—")]
        for ticker, path in paths.items():
            pair = [dict(stocks=sum(p.stocks.values()), candidate=p.candidate) for p in (path[left], path[right])]
            weight = path[left].candidate * 100 / path[left].total
            result = _return_rate(pair, 0, 1)
            rows.append((ticker, scenario_weight(weight), *_contributions(pair, 0, 1),
                         scenario_rate(result), scenario_rate(result - stocks, " pp")))
    return rows


def render_shortlist_mixes(st, dates, values, series, key, selection):
    token = sha256(repr((selection, dates, values, series)).encode()).hexdigest()[:24]
    weight = st.number_input("Opening weight for each separate test (%)", value=None, min_value=0., max_value=100.,
                             step=0.5, key=f"{key}-shortlist-mix-{token}",
                             help="Try each company separately. Reduce all held stocks proportionally on the first "
                                  "date, then let weights drift. This changes no positions or saved limits.")
    if weight is None:
        return
    try:
        replay = _shortlist_mixes(dates, values, series, weight)
    except ValueError as exc:
        st.caption(str(exc))
        return
    columns = ("Test", "Peak weight", "End weight", "Return", "Worst decline", "Peak", "Trough",
               "Longest below high", "Still below")
    st.html(view._wrap(view._table("One watchlist company at a time", columns, replay.rows)))
    if replay.longer:
        st.caption(f"{', '.join(replay.longer)} · A smaller worst decline came with a longer stretch below a high.")
    st.caption(f"Each test starts with {scenario_weight(Decimal(str(weight)))} in one company, reducing current "
               "stocks proportionally. Weights drift without rebalancing. Peak and end weights describe that company. "
               "Each basket sets its own worst decline dates. The last two columns count consecutive closes below "
               "a running high, including stretches outside that decline. A tie ends a stretch. "
               "These historical tests leave holdings unchanged.")
    if replay.declines:
        def label(pair):
            return f"{pair[0]} to {pair[1]} · Worst for {', '.join(replay.declines[pair])}"

        pair = st.selectbox("Compare mixes over the same decline", tuple(replay.declines), index=None,
                            format_func=label, placeholder="Choose a basket’s peak and trough",
                            key=f"{key}-decline-{token}-{weight}")
        if pair:
            rows = _shortlist_interval(values, replay.paths, dates.index(pair[0]), dates.index(pair[1]))
            columns = ("Test", "Candidate at start", "From stocks", "From candidate", "Return", "Change vs stocks")
            st.html(view._wrap(view._table("Mix returns on the same dates", columns, rows)))
            st.caption("Use each basket’s value at the selected peak. Weights keep drifting from the first close. "
                       "Contributions are percentage points of that basket’s return, rounded separately. "
                       "Other baskets can gain over these dates. Change compares each return with stocks alone.")
    return replay.paths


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
            for name, peak, trough, *_ in replay.events:
                basket = {"Stocks": "the stock portfolio’s", "Both": "both baskets’", "Mix": "the mix’s"}[name]
                if name not in replay.recoveries:
                    st.caption(f"The trough of {basket} largest decline is the latest close. No later close is available.")
                    continue
                fields = ("Close", "Starting value", "Stock return", "Mix return", "Stocks in mix", f"{ticker} in mix")
                title = f"Recovery from {basket} largest decline"
                st.html(view._wrap(f"<details><summary>{title}</summary>"
                                   f"<small>Peak {peak} · Trough {trough}. Compare each basket with its own "
                                   "value on this peak date. Rows show the first close at or above that value "
                                   "from the trough onward, or the latest close if still below. Contributions use "
                                   "weights on the peak date.</small>"
                                   + view._table(title, fields, replay.recoveries[name]) + "</details>"))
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
        return MixExposure(f"{key}-{token}-{weight}", replay.closing_weight, replay.path, replay.intervals)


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


def _link_exposure(close, keys, included):
    """Compare current stocks with an identical mix under both possible link decisions."""
    held, current = stock_exposure(close.stocks, keys)
    without = held * 100 / close.total
    closing = (held + (close.candidate if included else 0)) * 100 / close.total
    return current, without, closing


def _exposure_cells(current, without, closing):
    return (scenario_weight(current), scenario_weight(without), scenario_weight(closing),
            scenario_rate(closing - current, " pp"))


def _single_dependency(paths, keys):
    """Count only simultaneous changes that are visible at the displayed precision."""
    rows = []
    with localcontext() as ctx:
        ctx.prec = 128
        for ticker, path in paths.items():
            matches = 0
            for close in path:
                held = {name: amount for (name, _), amount in close.stocks.items()}
                if not keys <= close.stocks.keys() or ticker in held or len(held) != len(close.stocks):
                    break
                start = leading_weight(held, 1)[1]
                end = leading_weight(held | {ticker: close.candidate}, 1)[1]
                current, without, closing = _link_exposure(close, keys, True)
                if end < start and round(closing, 2) > round(current, 2):
                    matches += 1
            else:
                if path:
                    rows.append((ticker, *_exposure_cells(current, without, closing),
                                 f"{start:.2f}% → {end:.2f}%", f"{matches} of {len(path)}"))
    return rows


TEST_MISSES = ("Miss inside financial range", "Other miss")


def _miss_timing(start, end, inputs):
    """Both the filed result and the exact current transcription must predate a close."""
    first, final = close_time(date.fromisoformat(start)), close_time(date.fromisoformat(end))
    rows, by_close = [], set()
    for key, figure, accepted, recorded in inputs:
        available = max(accepted, recorded)
        if available < final:
            by_close.add(key)
        state = ("Before first close" if available < first else
                 "During window" if available < final else "At or after final close")
        rows.append((key[0], figure, f"{accepted:%Y-%m-%d %H:%M:%S}", f"{recorded:%Y-%m-%d %H:%M:%S}", state))
    return rows, by_close


def render_test_weights(st, ticker, path, groups, miss_times):
    """Today's checked outcomes at the two closing allocations, with the candidate kept separate."""
    close = path[-1]
    rows, misses = [], set()
    with localcontext() as ctx:
        ctx.prec = 128
        for label, keys in groups.items():
            if label in TEST_MISSES:
                misses.update(keys)
            current, mixed, _ = _link_exposure(close, keys, False)
            rows.append((label, ", ".join(key[0] for key in keys), scenario_weight(current),
                         scenario_weight(mixed), scenario_rate(mixed - current, " pp")))
        weight = close.candidate * 100 / close.total
        rows.append(("Possible new link", ticker, "—", scenario_weight(weight), scenario_rate(weight, " pp")))
        if misses:
            current, mixed, _ = _link_exposure(close, misses, False)
            st.caption(f"Holdings that missed at least one test account for {scenario_weight(current)} of all stocks "
                       f"and {scenario_weight(mixed)} of the mix at the {close.date} close.")
    fields = ("Operating tests", "Company", "Stocks alone", "In mix", "Change")
    st.html(view._wrap(view._table("Operating tests at the final mix weights", fields, rows)))
    st.caption("Each linked holding counts once. A miss inside a financial range takes priority, followed by "
               f"other misses and unresolved tests. No test outcome is assigned to {ticker}.")
    if not miss_times:
        return
    timing, by_close = _miss_timing(path[0].date, close.date, miss_times)
    if by_close != misses:
        with localcontext() as ctx:
            ctx.prec = 128
            current, mixed, _ = _link_exposure(close, by_close, False)
        st.caption("Counting only holdings with evidence for a current miss before the final close gives "
                   f"{scenario_weight(current)} of stocks and {scenario_weight(mixed)} of the mix.")
    with st.expander("When did the evidence for each miss arrive?"):
        fields = ("Holding", "Figure", "10-Q accepted UTC", "Reading saved UTC", "Later input")
        st.html(view._wrap(view._table("When the current operating miss evidence arrived", fields, timing)))
        st.caption(f"The window runs from the {path[0].date} close to the {close.date} close. A holding counts "
                   "once if both inputs for any current miss predate the final close. A correction uses its "
                   "own save time. Earlier versions could have led to different conclusions.")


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
            rows.append((name, *_exposure_cells(*_link_exposure(path[-1], keys, included)), *details))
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
                    current, _, combined = _link_exposure(close, keys, True)
                    if round(combined, 2) > round(current, 2):
                        matches.append((combined - current, close.date, change, f"{current:.2f}% → {combined:.2f}%"))
                if matches:
                    increase, day, concentration, exposure = max(matches, key=lambda m: m[0])
                    rows.append((group, measure, f"{len(matches)} of {len(path)}", day, concentration, exposure,
                                 scenario_rate(increase, " pp")))
    return rows


def _decline_rows(path, intervals, memberships, proposed, ticker):
    """Price both baskets over each distinct interval, using one group per held issuer."""
    if not intervals or not _link_groups(path, memberships, proposed):
        return []
    identities = path[0].stocks.keys()
    if any(close.stocks.keys() != identities for close in path) or any(k[0] == ticker for k in identities):
        return []
    groups = assumption_groups(identities, memberships)
    possible = " + ".join(f"#{n}" for n in sorted(proposed))
    rows = []
    with localcontext() as ctx:
        ctx.prec = 128
        for (peak, last), label in intervals.items():
            start, end = path[peak], path[last]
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
    if moves := _decline_rows(exposure.path, exposure.intervals, memberships, set(proposed), ticker):
        with st.expander("Which linked holdings contributed to each basket’s decline?"):
            fields = ("Dates set by", "Prior high", "End", "Links and holdings", "Stocks", "Mix")
            title = "Business links during stock and mix declines"
            st.html(view._wrap(view._table(title, fields, moves)))
            st.caption("Worst ends at each basket’s deepest drawdown. First crossing ends when a decline first "
                       "exceeded your saved limit, if applicable. Compare both baskets from the same prior high "
                       f"date using their own starting values. Count each stock once per interval. {ticker} appears "
                       "separately with its proposed links. Intervals can overlap. Links cannot explain causation.")
    if conflicts := _shared_tradeoffs(exposure.path, memberships, set(proposed), ticker):
        with st.expander("Did lower concentration hide more shared exposure?"):
            fields = ("Assumption", "Lower weight", "Closes", "Date", "Stock weight", "Linked weight", "Linked change")
            st.html(view._wrap(view._table("Lower concentration with more shared exposure", fields, conflicts)))
            st.caption(f"Count closes when adding {ticker} reduced the largest or top-two weight and raised "
                       "the weight tied to this assumption, comparing both at two decimals. Each row shows "
                       "the first date of the largest linked increase among those closes. Arrows compare current "
                       "stocks with the hypothetical mix on that date. Overlapping rows cannot be added.")
