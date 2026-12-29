"""Reverse a hypothetical enterprise value into all checked revenue paths at a fixed FCFF margin."""

from dataclasses import dataclass, replace
from math import inf, isclose, isfinite, nextafter

from src.online_peer_valuation import _positive
from src.online_research_tools import _finite, run_online_scenario
from src.scenario_lab import ScenarioParameters
from src.valuation import DCFAssumptions, ValuationInput, calculate_dcf


@dataclass(frozen=True)
class SalesPath:
    low: float
    high: float
    applied: tuple[float, ...]
    first_sales: float
    exit_sales: float
    checked_ev: float


def _solutions(value, wacc, target):
    """Each band is nondecreasing, but the normalized final growth resets at WACC."""
    for low, high in ((-.50, -.10), (-.10, nextafter(wacc, -inf)), (wacc, .40)):
        start, end = value(low), value(high)
        if target < start or target > end:
            continue
        # One-year forecasts can be constant over a full band.
        if start == end:
            yield low, high
            continue
        if target == start or target == end:
            point = low if target == start else high
        else:
            for _ in range(60):
                point = (low + high) / 2
                actual = value(point)
                if actual == target or point in (low, high):
                    break
                if actual < target:
                    low = point
                else:
                    high = point
        yield point, point


def growth_solutions(context, inputs, target):
    """Return all solutions, an empty tuple for unreachable EV, or None if verification fails."""
    if not _positive(target):
        return None
    params = ScenarioParameters(**{name: inputs[name] for name in (
        "revenue_growth", "fcf_margin", "wacc", "terminal_growth", "forecast_years")})
    original = run_online_scenario(context, params)
    if original["status"] != "calculated":
        return None
    if params.fcf_margin <= 0:
        return ()
    revenue = original["assumptions"]["source_revenue"]
    source = ValuationInput(ticker=context["ticker"], revenue=revenue)
    # Use the model kernel for search trials. Only final paths need full scenario grids.
    assumptions = DCFAssumptions(
        method_name="revenue_hypothetical_fcff_margin", revenue_growth=params.revenue_growth,
        fcf_margin=params.fcf_margin, operating_margin=None, tax_rate=None, wacc=params.wacc,
        terminal_growth=params.terminal_growth, forecast_years=params.forecast_years,
        base_revenue=revenue, max_projected_fcf_growth=None)

    def value(rate):
        trial = calculate_dcf(source, replace(assumptions, revenue_growth=rate, normalized_growth_target=rate))
        if trial.status != "calculated" or not isfinite(trial.enterprise_value):
            raise ValueError("Unverified trial")
        return trial.enterprise_value

    paths = []
    try:
        for low, high in _solutions(value, params.wacc, target):
            if paths and low == high == paths[-1].high:
                continue
            checked = run_online_scenario(context, replace(params, revenue_growth=low))
            if checked["status"] != "calculated" or not isclose(checked["enterprise_value"], target, rel_tol=1e-10):
                return None
            applied = tuple(checked["assumptions"]["growth_path"])
            if low != high:
                other = run_online_scenario(context, replace(params, revenue_growth=high))
                if other["status"] != "calculated" or tuple(other["assumptions"]["growth_path"]) != applied:
                    return None
            sales = revenue
            for growth in applied:
                sales *= 1 + growth
                if not _finite(sales):
                    return None
            paths.append(SalesPath(low, high, applied, revenue * (1 + applied[0]), sales, checked["enterprise_value"]))
    except (ValueError, OverflowError):
        return None
    return tuple(paths)
