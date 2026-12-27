"""Session-only price scenarios at fixed shares and a common verified close."""

from decimal import Decimal, localcontext
from hashlib import sha256
import re

from src import holdings_review as view
from src.holdings_concentration import leading_weight


def _hold(result):
    if result.get("history_unverified"):
        return "Verify Monitor history before testing different price changes."
    if result["historical"]:
        return "Leave historical mode and refresh prices to test scenarios at current closes."
    if result["unknown_splits"]:
        return "Refresh prices to verify split dates before testing scenarios."
    rows = result["positions"]
    if (result["reason"] or not result["as_of"] or not result["totals"]["value"]
            or any(row["reason"] or row["date"] != result["as_of"] or not row["close"]
                   or row["value"] != row["shares"] * row["close"] for row in rows)
            or sum(row["value"] for row in rows) != result["totals"]["value"]):
        return "Scenarios need verified USD closes on the same date for every holding."
    if not result["positions_as_of"] or result["positions_as_of"] > result["as_of"]:
        return "Scenarios need closing prices on or after the saved position date."
    return None


def _move(ticker, raw):
    text = raw.strip() if isinstance(raw, str) else ""
    if not re.fullmatch(r"[+-]?(?:[0-9]{1,21}(?:\.[0-9]{1,2})?|\.[0-9]{1,2})", text):
        raise ValueError(f"{ticker} · Enter a percentage with up to two decimal places. Omit the percent sign.")
    move = Decimal(text)
    if move < -100:
        raise ValueError(f"{ticker} · A price can fall at most 100%.")
    if move > 10**20:
        raise ValueError(f"{ticker} · The increase exceeds the supported range.")
    return move or Decimal(0)


def _scenario(result, moves):
    """Each stock contributes its dollar change divided by the *starting* basket."""
    if reason := _hold(result):
        raise ValueError(reason)
    positions = result["positions"]
    if moves.keys() != {(r["ticker"], r["sec_cik"]) for r in positions}:
        raise ValueError("Enter a change for every holding on the displayed sheet.")
    with localcontext() as precision:
        precision.prec = 128
        rows = []
        for position in positions:
            ticker = position["ticker"]
            move = _move(ticker, moves[ticker, position["sec_cik"]])
            value = Decimal(str(position["shares"])) * Decimal(str(position["close"]))
            delta = value * move / 100
            rows.append(dict(ticker=ticker, move=move, before=value, change=delta, after=value + delta))
        before = sum(r["before"] for r in rows)
        after = sum(r["after"] for r in rows)
        for row in rows:
            row.update(weight=row["before"] * 100 / before, impact=row["change"] * 100 / before,
                       new_weight=row["after"] * 100 / after if after else None)
        return dict(rows=rows, before=before, after=after, change=after - before,
                    return_pct=(after - before) * 100 / before)


def scenario_dollars(value, signed=False):
    if 0 < abs(value) <= Decimal("0.005"):
        return view.exact_usd(Decimal(str(value)), signed=signed)
    return view.money(value, signed=signed)


def scenario_rate(value, unit="%"):
    """Distinguish a small move from zero and a residual value from a complete loss."""
    if 0 < abs(value) < Decimal("0.005"):
        return ("up " if value > 0 else "down ") + "<0.005" + unit
    if abs(value) == Decimal("0.005"):
        return ("+" if value > 0 else "−") + "0.005" + unit
    if -100 < value <= Decimal("-99.995"):
        return f"between −100{unit} and −99.99{unit}"
    return view.pct(value or Decimal(0), unit=unit)


def scenario_weight(value):
    if value is not None:
        if 0 < value < Decimal("0.005"):
            return "<0.005%"
        if value == Decimal("0.005"):
            return "0.005%"
        if Decimal("99.995") <= value < 100:
            return ">99.99%"
    return view.pct(value, signed=False)


def _limit_crossings(before, after, count, limit, start, end):
    """Locate changes on a 0.01% grid, reranking the holdings at every tested step."""
    if start <= limit and end <= limit:
        return
    full = 10_000

    def values(i):
        # The common scale cancels in each weight.
        return {k: v * (full - i) + after[k] * i for k, v in before.items()}

    def above(i):
        return leading_weight(values(i), count)[1] > limit

    def excess(i):
        # The largest k-stock sum is the maximum of linear sums. Subtracting the
        # linear threshold preserves convexity, even when the leaders switch.
        basket = values(i).values()
        largest = sum(sorted(basket, reverse=True)[:count])
        return largest * 100 - (limit + Decimal("0.005")) * sum(basket)

    if start <= limit:
        inside = 0
    elif end <= limit:
        inside = full
    else:
        # Both endpoints can be above with an interior interval inside. Find its
        # minimum excess, then let the normal alert rounding decide exact ties.
        left, right = 0, full
        while left < right:
            mid = (left + right) // 2
            if excess(mid) > excess(mid + 1):
                left = mid + 1
            else:
                right = mid
        inside = left
        if above(inside):
            return

    def boundary(a, b):
        """Keep a above the limit and b inside until the steps are adjacent."""
        while abs(a - b) > 1:
            mid = (a + b) // 2
            if above(mid):
                a = mid
            else:
                b = mid
        points = []
        for i in sorted((a, b)):
            names, weight = leading_weight(values(i), count)
            points.append(f"{Decimal(i) / 100:.2f}% · {names} · {weight:.2f}%")
        return points

    if start > limit:
        yield "Above → within", boundary(0, inside)
    if end > limit:
        yield "Within → above", boundary(full, inside)


def scenario_concentration(before, after, confirmed, limits):
    """Re-rank both baskets. Never evaluate a saved limit on partial or provisional shares."""
    if len(before) < 2 or before.keys() != after.keys() or not any(after.values()):
        return ""
    rows, crossings = [], []
    limits = limits if confirmed and limits else {}
    with localcontext() as precision:
        precision.prec = 128
        for key, count, label in (("largest", 1, "Largest"), ("top_two", 2, "Top two")):
            prior, start = leading_weight(before, count)
            current, end = leading_weight(after, count)
            row = [label, f"{prior} · {start:.2f}%", f"{current} · {end:.2f}%", view.pct(end - start, unit=" pp")]
            if key in limits:
                limit = Decimal(limits[key])
                if end > limit:
                    status = "Above at both ends" if start > limit else "Newly above"
                else:
                    status = "Back within limit" if start > limit else "Within limit"
                row.append(f"{status} {limit:.2f}%")
                for direction, points in _limit_crossings(before, after, count, limit, start, end):
                    crossings.append((f"{label} · {limit:.2f}%", direction, *points))
            rows.append(row)
    columns = ["Measure", "Starting weight", "Scenario weight", "Change"]
    if any(len(row) > len(columns) for row in rows):
        columns.append("Scenario vs saved limit")
        for row in rows:
            if len(row) < len(columns):
                row.append("No limit set")
    html = '<h4>Scenario concentration</h4>' + view._table("Scenario concentration", columns, rows)
    if crossings:
        fields = ("Saved limit", "Crossing", "Previous step · leaders · weight", "Next step · leaders · weight")
        html += ('<details><summary>Where does concentration cross my limit?</summary>'
                 '<small>Each step applies another 0.01% of every stock’s change in value. '
                 '50% means halfway from starting to scenario values at fixed shares. '
                 'The steps describe scenario size. Weights count as above only when they exceed the limit '
                 'after rounding to two decimals.</small>'
                 + view._table("Scenario limit crossings", fields, crossings) + '</details>')
    return html


def _summary(scenario, day, confirmed, limits=None):
    label = "Hypothetical stock values" if confirmed else "Provisional estimates · hypothetical stock values"
    html = f"<h4>{label} · {view._e(day)} closes</h4>"
    html += '<div class="hp-cards">' + "".join((
        view._card("Scenario value", scenario_dollars(scenario["after"]), "From " + scenario_dollars(scenario["before"])),
        view._card("Combined change", scenario_dollars(scenario["change"], signed=True), "USD · fixed shares"),
        view._card("Price return", scenario_rate(scenario["return_pct"]), "Stocks only"),
    )) + "</div>"
    rows = [(r["ticker"], view.pct(r["move"]), scenario_dollars(r["change"], signed=True),
             scenario_rate(r["impact"], unit=" pp"), scenario_dollars(r["after"]),
             scenario_weight(r["weight"]), scenario_weight(r["new_weight"])) for r in scenario["rows"]]
    columns = ("Holding", "Move", "Change · USD", "Impact", "New value · USD", "Weight", "New weight")
    html += view._table("Simultaneous price changes", columns, rows)
    html += ("<small>Impact is each holding’s contribution to the stock return in percentage points (pp). "
             "New weights use the combined scenario value. Cash, trades, fees and dividends are excluded.</small>")
    if not scenario["after"]:
        html += "<small>New weights are undefined when the combined stock value is zero.</small>"
    else:
        html += scenario_concentration({r["ticker"]: r["before"] for r in scenario["rows"]},
                                       {r["ticker"]: r["after"] for r in scenario["rows"]}, confirmed, limits)
    return view._wrap(html)


def _overlap_impact(scenario, counts):
    """Disjoint groups, both measured against the full starting basket."""
    rows = []
    with localcontext() as precision:
        precision.prec = 128
        for label, multiple in (("Multiple assumptions", True), ("One assumption", False)):
            linked = [row for row in scenario["rows"]
                      if (n := counts.get(row["ticker"])) and (n > 1) == multiple]
            if not linked:
                continue
            change = sum(row["change"] for row in linked)
            impact = change * 100 / scenario["before"]
            rows.append((label, ", ".join(row["ticker"] for row in linked),
                         scenario_dollars(change, signed=True), scenario_rate(impact, unit=" pp")))
    fields = ("Linked to", "Holdings", "Change · USD", "Impact on portfolio")
    return view._wrap(view._table("Impact by assumption overlap", fields, rows))


def scenario_history(scenario, baskets, window):
    """Hold percentage moves fixed while repricing, then changing the share mix."""
    if baskets[-1] != {r["ticker"]: r["before"] for r in scenario["rows"]}:
        return ""
    moves = {r["ticker"]: r["move"] for r in scenario["rows"]}
    with localcontext() as precision:
        precision.prec = 128
        totals = [sum(values.values()) for values in baskets]
        shocks = [{name: value * moves.get(name, 0) for name, value in values.items()} for values in baskets]

        def steps(label, move, numerators, unit):
            start, repriced, end = (n / total for n, total in zip(numerators, totals, strict=True))
            return (label, move, scenario_rate(start, unit), scenario_rate(repriced - start, " pp"),
                    scenario_rate(repriced, unit), scenario_rate(end - repriced, " pp"),
                    scenario_rate(end, unit), scenario_rate(end - start, " pp"))

        rows = [steps("Stocks", "—", [sum(group.values()) for group in shocks], "%")]
        for name in sorted(baskets[0].keys() | moves.keys()):
            move = view.pct(moves[name]) if name in moves else "Exited · flat"
            rows.append(steps(name, move, [group.get(name, Decimal(0)) for group in shocks], " pp"))
    columns = ("Holding", "Move", "Opening", "Price effect", "Repriced", "Share effect", "Latest", "Net change")
    return view._wrap(
        '<details><summary>Why did the impact of this scenario change?</summary>'
        f'<small>{window["start"]} to {window["end"]} · Apply today’s assumptions to both dates. '
        'First reprice opening shares, then switch to the latest quantities. Exited stocks stay flat. '
        'Each column uses the entire stock portfolio at that step.</small>'
        + view._table("Same scenario over 21 sessions", columns, rows)
        + '<small>Holding contributions and changes are in percentage points. A negative effect makes the '
        'hypothetical return lower. Actual trades and cash flows are excluded.</small></details>')


def render_linked_scenario(st, result, links, version, limits, *, combined=False, baskets=None):
    """Collect exactly one move per selected issuer. Other holdings explicitly stay flat."""
    positions = [(p["ticker"], p["sec_cik"]) for p in result["positions"]]
    if not links or not set(links).issubset(positions):
        return
    if combined:
        st.caption("Enter one net move per stock across all selected assumptions. Use 0 for no change. "
                   "Unlinked stocks stay flat. These moves stay in this session.")
    else:
        st.caption("Enter a hypothetical price move for each, including 0 for no change. Other stocks stay flat.")
    moves = dict.fromkeys(positions, "0")
    columns = st.columns(min(len(links), 4))
    for index, key in enumerate(k for k in positions if k in links):
        label = "combined move" if combined else "price move"
        moves[key] = columns[index % len(columns)].text_input(
            f"{key[0]} {label} (%)", key=version + "-move-" + key[1], max_chars=26).strip()
    if not all(moves.values()):
        return
    try:
        scenario = _scenario(result, moves)
    except ValueError as exc:
        st.warning(str(exc))
        return
    if combined:
        counts = {ticker: count for (ticker, _), count in links.items()}
        st.html(_overlap_impact(scenario, counts))
        st.caption("Each stock appears in one group. Impact uses the full starting stock value. "
                   "The calculation cannot attribute a move to a specific assumption.")
    st.html(_summary(scenario, result["as_of"], True, limits))
    if baskets:
        st.html(scenario_history(scenario, baskets, result["horizons"]["21"]))


def _scenario_key(result, confirmed, revision):
    # One changed issuer, quantity, date or close invalidates the entire set of assumptions.
    basis = [(r["ticker"], r["sec_cik"], r["shares"], r["close"], r["value"]) for r in result["positions"]]
    scope = revision, confirmed, result["positions_as_of"], result["as_of"], basis
    return sha256(repr(scope).encode()).hexdigest()[:24]


def render_portfolio_scenarios(st, result, *, confirmed, revision, limits=None, baskets=None):
    positions = result["positions"]
    if len(positions) < 2:
        return
    with st.expander("Test different price changes together"):
        if reason := _hold(result):
            st.caption(reason)
            return
        st.caption("Enter a percentage for every holding, including 0 for an unchanged price. "
                   "Use up to two decimal places and omit the percent sign. "
                   "Moves apply together, independently of the slider. They stay in this session only.")
        prefix = "hp-scenario-" + _scenario_key(result, confirmed, revision)
        keys = [f"{prefix}-{index}" for index in range(len(positions))]

        def clear():
            for key in keys:
                st.session_state[key] = ""

        columns = st.columns(min(len(positions), 4))
        moves = {}
        for index, (row, key) in enumerate(zip(positions, keys)):
            column = columns[index % len(columns)]
            moves[row["ticker"], row["sec_cik"]] = column.text_input(f'{row["ticker"]} move (%)', key=key)
        st.button("Clear scenario", key=prefix + "-clear", on_click=clear)
        if any(not move.strip() for move in moves.values()):
            return
        try:
            scenario = _scenario(result, moves)
        except ValueError as exc:
            st.warning(str(exc))
            return
        st.html(_summary(scenario, result["as_of"], confirmed, limits))
        if confirmed and baskets:
            st.html(scenario_history(scenario, baskets, result["horizons"]["21"]))
