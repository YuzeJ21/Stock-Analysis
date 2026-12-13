import pandas as pd
import pytest

from src.config import AppConfig
from src.indicators import (
    average_true_range_pct,
    build_indicator_snapshot,
    compute_return,
    ema,
    indicator_quant_assessment,
    relative_strength,
    sma,
)
from src.observation_recency import ObservationRecency
from src.quant_interpretation_eligibility import evaluate_quant_interpretation


def _recency(scope: str, state: str, through_date: str) -> ObservationRecency:
    return ObservationRecency(scope, through_date, 1, state, "test observation")


def test_relative_indicator_requires_both_ticker_and_benchmark_observations():
    assessment = indicator_quant_assessment(
        {"ticker": "NVDA", "relative_return_vs_spy": 0.12},
        metric_name="relative_return_vs_spy",
        observation=_recency("NVDA", "current", "2026-07-27"),
        benchmark_observation=_recency("SPY", "stale_review_only", "2026-06-01"),
        provenance_state="verified",
        rights_state="permitted",
        field_scope_state="permitted",
    )

    assert evaluate_quant_interpretation(
        assessment
    ).interpretation_state == "historical_review_only"


@pytest.mark.parametrize("value", [None, "not-a-number", float("nan"), float("inf")])
def test_indicator_adapter_withholds_a_non_finite_selected_metric(value):
    assessment = indicator_quant_assessment(
        {"ticker": "NVDA", "return_1m": value},
        metric_name="return_1m",
        observation=_recency("NVDA", "current", "2026-07-27"),
        benchmark_observation=None,
        provenance_state="verified",
        rights_state="permitted",
        field_scope_state="permitted",
    )

    assert assessment.calculation_state == "unavailable"


def test_relative_indicator_rejects_a_benchmark_observation_for_another_scope():
    with pytest.raises(ValueError, match="benchmark observation scope"):
        indicator_quant_assessment(
            {"ticker": "NVDA", "relative_return_vs_spy": 0.12},
            metric_name="relative_return_vs_spy",
            observation=_recency("NVDA", "current", "2026-07-27"),
            benchmark_observation=_recency("QQQ", "current", "2026-07-27"),
            provenance_state="verified",
            rights_state="permitted",
            field_scope_state="permitted",
        )


@pytest.mark.parametrize("benchmark_through_date", ["2099-01-01", "malformed"])
def test_relative_indicator_withholds_when_benchmark_date_is_rejected(benchmark_through_date):
    assessment = indicator_quant_assessment(
        {"ticker": "NVDA", "relative_return_vs_spy": 0.12},
        metric_name="relative_return_vs_spy",
        observation=_recency("NVDA", "current", "2026-07-27"),
        benchmark_observation=_recency("SPY", "current", benchmark_through_date),
        provenance_state="verified",
        rights_state="permitted",
        field_scope_state="permitted",
    )

    assert assessment.observation_state == "unavailable"
    assert evaluate_quant_interpretation(assessment).interpretation_state == "withheld"


def test_moving_averages():
    series = pd.Series([10.0, 20.0, 30.0, 40.0])
    assert sma(series, 2).tolist() == [10.0, 15.0, 25.0, 35.0]
    ema_result = ema(series, 2).round(4).tolist()
    assert ema_result[0] == 10.0
    assert ema_result[-1] > 30.0


def test_relative_strength():
    stock = pd.Series([100.0, 105.0, 110.0, 120.0])
    benchmark = pd.Series([100.0, 104.0, 108.0, 112.0])
    result = relative_strength(stock, benchmark, 3)
    expected = (120.0 / 100.0 - 1) - (112.0 / 100.0 - 1)
    assert round(result, 6) == round(expected, 6)


def test_compute_return():
    series = pd.Series([100.0, 105.0, 110.0, 120.0])
    result = compute_return(series, 3)
    assert round(result, 6) == round(120.0 / 100.0 - 1, 6)


def test_compute_return_handles_short_or_invalid_history():
    short_series = pd.Series([100.0, 105.0])
    zero_start_series = pd.Series([0.0, 5.0, 10.0])
    nan_start_series = pd.Series([float("nan"), 5.0, 10.0])

    assert pd.isna(compute_return(short_series, 3))
    assert pd.isna(compute_return(zero_start_series, 2))
    assert pd.isna(compute_return(nan_start_series, 2))


@pytest.mark.parametrize("bad", [0, -1, float("inf"), float("nan"), pd.NA])
def test_returns_and_atr_withhold_invalid_closes(bad):
    assert pd.isna(compute_return(pd.Series([10, bad]), 1))
    assert pd.isna(compute_return(pd.Series([bad, 10]), 1))
    frame = pd.DataFrame({"close": [10, bad], "high": [11, 12], "low": [9, 10]})
    assert pd.isna(average_true_range_pct(frame))


def test_atr_does_not_substitute_an_older_range_for_an_invalid_day():
    frame = pd.DataFrame({"close": [10, 11], "high": [11, 10], "low": [9, 9]})
    assert pd.isna(average_true_range_pct(frame))
    frame.loc[1, "high"] = 12
    assert average_true_range_pct(frame) == pytest.approx(2.5 / 11)


def test_relative_strength_aligns_by_shared_dates():
    index_stock = pd.to_datetime(["2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04"])
    index_benchmark = pd.to_datetime(["2026-01-02", "2026-01-03", "2026-01-04", "2026-01-05"])
    stock = pd.Series([100.0, 110.0, 120.0, 130.0], index=index_stock)
    benchmark = pd.Series([200.0, 210.0, 220.0, 230.0], index=index_benchmark)
    result = relative_strength(stock, benchmark, 2)
    expected = (130.0 / 110.0 - 1) - (220.0 / 200.0 - 1)
    assert round(result, 6) == round(expected, 6)


def test_indicator_snapshot_preserves_rs_percentile_and_respects_history_windows():
    config = AppConfig.load(__import__("pathlib").Path("config.yaml"))
    dates = pd.date_range("2026-01-01", periods=25, freq="B")
    prices = pd.DataFrame(
        [
            *[
                {"date": date, "ticker": "SPY", "close": 100.0 + idx, "volume": 1000}
                for idx, date in enumerate(dates)
            ],
            *[
                {"date": date, "ticker": "AAA", "close": 50.0 + (idx * 2), "volume": 500}
                for idx, date in enumerate(dates)
            ],
        ]
    )
    universe = pd.DataFrame([{"ticker": "AAA", "theme": "Theme", "sector_etf": "SPY"}])
    snapshot, _ = build_indicator_snapshot(prices, universe, pd.DataFrame(), config)
    aaa = snapshot.loc[snapshot["ticker"] == "AAA"].iloc[0]
    assert pd.notna(aaa["rs_percentile"])
    assert pd.isna(aaa["sma_50"])
