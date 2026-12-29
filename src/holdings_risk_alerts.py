"""Owner-set review thresholds evaluated against the same closes as Stress test."""
from decimal import Decimal

from src.company_sec_online_preview import _iso_date
from src.holdings_beta import _number as beta_number, beta_trends, measure_beta
from src.holdings_concentration import leading_weight, stock_values
from src.holdings_review import pct
from src.holdings_risk import _drivers, drawdown_review
from src.holdings_sessions import trailing_sessions
from src.holdings_value_change import confirmed_opening, current_mix_prices, previous_mix


_LABELS = {"largest": "Largest weight", "top_two": "Top two weights", "drawdown": "21-session max drawdown",
           "spy_beta": "63-session beta vs SPY", "qqq_beta": "63-session beta vs QQQ"}


def _reading(key, limit, value, context):
    places, unit = (3, "") if key.endswith("_beta") else (2, "%")
    condition = f"above {limit}{unit}"
    if value is None:
        return None, f"{_LABELS[key]} {condition} · {context}"
    # Compare at the displayed precision so an apparent tie never alerts.
    current = Decimal(f"{value:.{places}f}") or Decimal(0)
    text = f"{_LABELS[key]} · {current:.{places}f}{unit} · Review {condition} · {context}"
    return current > Decimal(limit), text


def _drawdown(result, series):
    dates = trailing_sessions(_iso_date(result["as_of"]), 22)
    window = result["horizons"]["21"]
    if (not dates or dates != window.get("dates") or not (drivers := _drivers(result))
            or any(tuple(s.index[-22:]) != dates or tuple(s.iloc[-22:]) != window["holding_paths"][symbol]["closes"]
                   for symbol, s in series.items())):
        return None, "Need 22 consecutive matching closes for every holding."
    progress = drawdown_review(window, drivers[2]).summary()
    return abs(result["totals"]["drawdown_pct"]), f"{dates[0]} to {dates[-1]} · Fixed shares · {progress}"


def _leaders(paths, count, index):
    values = stock_values(dict(ticker=ticker, shares=row["shares"], close=row["closes"][index])
                          for ticker, row in paths.items())
    return leading_weight(values, count)


def _change(previous, count, weight, limit):
    if not previous or len(previous[1]) < count:
        return ""
    day, paths = previous
    names, start = _leaders(paths, count, 0)
    _, repriced = _leaders(paths, count, 1)
    end = Decimal(f"{weight:.2f}")
    limit = Decimal(limit)
    if end > limit:
        state = "Above at both closes" if start > limit else "Newly above"
    else:
        state = "Back within limit" if start > limit else "Within limit at both closes"
    return (f" · {state} · {day} {names} {start:.2f}% · Prices {pct(repriced - start, unit=' pp')}"
            f" · Recorded shares {pct(end - repriced, unit=' pp')}")


def _beta_change(trend, day, limit):
    """Only compare the two endpoints. The intervening path of the limit is unknown."""
    if not trend or not trend.recorded or trend.earlier is None:
        return ""
    before, after = (Decimal(f"{v:.3f}") > Decimal(limit) for v in (trend.earlier, trend.latest))
    if before == after:
        state = "Above at both closes" if after else "Within limit at both closes"
    else:
        state = "Above only at latest close" if after else "Above only at earlier close"
    return (f" · {state} · {day} {beta_number(trend.earlier)} · Window {beta_number(trend.window_effect, True)}"
            f" · Recorded shares {beta_number(trend.share_effect, True)}")


def risk_readings(rules, result, checks, benchmarks, *, now, confirmed, history=()):
    """Return a hit, miss or evidence gap for each enabled rule. No fallback thresholds."""
    return risk_review(rules, result, checks, benchmarks, now=now, confirmed=confirmed, history=history)[0]


def risk_review(rules, result, checks, benchmarks, *, now, confirmed, history=()):
    """Return readings and the exact confirmed opening basket used to explain concentration."""
    if not rules:
        return {}, None
    series, problem = current_mix_prices(result, checks, now, confirmed)
    if problem:
        return {k: _reading(k, limit, None, problem) for k, limit in rules.items()}, None

    values = stock_values(result["positions"])
    prior = previous_mix(history, result, checks, now) if {"largest", "top_two"} & rules.keys() else None
    readings = {}
    for key, count in (("largest", 1), ("top_two", 2)):
        if key not in rules:
            continue
        if len(values) < count:
            readings[key] = _reading(key, rules[key], None, "Need two holdings.")
            continue
        symbols, weight = leading_weight(values, count)
        context = f"{symbols} · {result['as_of']}" + _change(prior, count, weight, rules[key])
        readings[key] = _reading(key, rules[key], weight, context)
    if "drawdown" in rules:
        readings["drawdown"] = _reading("drawdown", rules["drawdown"], *_drawdown(result, series))
    if "spy_beta" in rules or "qqq_beta" in rules:
        dates, fits, issues = measure_beta(result, checks, benchmarks, now=now)
        trends = {}
        if fits and (opening := confirmed_opening(history, result, "21")):
            trends, _ = beta_trends(result, checks, benchmarks, dates, fits, opening=opening,
                                    confirmed=confirmed, now=now)
        for key, fund in (("spy_beta", "SPY"), ("qqq_beta", "QQQ")):
            if key not in rules:
                continue
            if fund in fits:
                value, context = fits[fund][0], f"{dates[0]} to {dates[-1]} · Fixed shares"
                context += _beta_change(trends.get(fund), dates[-22], rules[key])
            else:
                value, context = None, next((issue for issue in issues if issue.startswith(fund)), issues[0])
            readings[key] = _reading(key, rules[key], value, context)
    return readings, prior
