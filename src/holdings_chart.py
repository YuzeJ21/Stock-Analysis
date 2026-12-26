"""Private Monitor paths for the matched windows in holdings_analytics."""

from datetime import date, datetime, timezone
from math import isclose

import pandas as pd

from src.holdings_analytics import _checked_prices, _prices
from src.holdings_profile import Position


_COLORS = {"Portfolio": "#145347", "QQQ": "#3569ab", "SPY": "#b26418"}
_COMPANIES = ("#955196", "#b93f54", "#008b99", "#6444a8", "#65791c",
              "#ad533a", "#5688b3", "#5d6675", "#a6820e", "#ce516d")


def _matches(series, expected_pct):
    return expected_pct is not None and isclose(
        (series.iloc[-1] / series.iloc[0] - 1) * 100, expected_pct, abs_tol=1e-9,
    )


def render_price_path(st, result, checks, benchmarks, *, window="21"):
    """Send only rebased percentages to the chart. A changed period requires a new review."""
    window = str(window)
    if window not in ("5", "21") or result["reason"]:
        return False
    horizon = result["horizons"][window]
    if horizon["reason"] or horizon["end"] != result["as_of"]:
        return False
    start, end = horizon["start"], horizon["end"]
    as_of = date.fromisoformat(end)
    holdings, values = {}, {}
    paths = horizon["holding_paths"]
    for row in result["positions"]:
        position = Position(row["ticker"], row["sec_cik"], row["shares"])
        path = paths.get(position.ticker)
        if not path or path["sec_cik"] != position.sec_cik or path["shares"] != position.shares:
            return False
        # The price date is the end of the chart. Its receipt can be later.
        prices, _ = _checked_prices(position, checks.get(position.identity), as_of, now=datetime.now(timezone.utc),
                                    historical=result.get("historical", False),
                                    positions_as_of=result.get("positions_as_of"))
        if prices is None or row["reason"] or prices.iloc[-1] != row["close"]:
            return False
        series = prices.tail(int(window) + 1)
        if (len(series) != int(window) + 1 or series.index[0] != start or series.index[-1] != end
                or tuple(series.index) != horizon["dates"] or tuple(series) != path["closes"]
                or not _matches(series, row["returns_pct"][window])):
            return False
        holdings[position.ticker] = series
        values[position.ticker] = series * position.shares
    if not values or values.keys() != paths.keys():
        return False
    basket = pd.DataFrame(values).sum(axis=1, skipna=False)
    if not _matches(basket, horizon["return_pct"]):
        return False

    lines = {"Portfolio": basket}
    colors = [_COLORS["Portfolio"]]
    for symbol in ("QQQ", "SPY"):
        comparison = horizon["benchmarks"][symbol]
        if comparison["reason"]:
            continue
        # An ETF may have a later completed close than the holdings. Only the
        # original matching slice can be displayed, as in the attribution table.
        prices = _prices((benchmarks or {}).get(symbol, ()), max(as_of, datetime.now(timezone.utc).date()))
        if prices is None:
            continue
        series = prices.loc[start:end]
        if (series.index.equals(basket.index) and tuple(series) == comparison["closes"]
                and _matches(series, comparison["return_pct"])):
            lines[symbol] = series
            colors.append(_COLORS[symbol])

    selected = st.multiselect("Show individual holdings", list(holdings),
                              placeholder="Choose companies to compare")
    for index, (ticker, series) in enumerate(holdings.items()):
        if ticker in selected:
            lines[ticker + " holding" if ticker in _COLORS else ticker] = series
            colors.append(_COMPANIES[index % len(_COMPANIES)])
    frame = pd.DataFrame(lines)
    frame.index = pd.DatetimeIndex(frame.index, name="Close date")
    changes = (frame.div(frame.iloc[0]) - 1) * 100
    # Python's formatting of percentage ties can differ from pandas' vectorized rounding.
    rounded = changes.map(lambda value: round(float(value), 2))
    st.line_chart(rounded.reset_index(), x="Close date", y_label="Price return (%)",
                  x_label="", color=colors, height=280)
    st.caption(f"Each line starts at 0% on {start}. The portfolio uses constant shares "
               "and excludes cash, dividends, fees and trades.")
    return True
