from dataclasses import replace

import pytest

from src.historical_valuation_regime import (
    ValuationObservation,
    build_valuation_regime,
    load_valuation_observations,
)
from src.commercial_source_rights import SourceRights


def _registry(*supported_fields: str):
    return {
        "reviewed_local_evidence": SourceRights(
            "reviewed_local_evidence", "Reviewed", "evidence", "approved",
            "derived_only", "reviewed", "required", "n/a", "none", "reviewed",
            supported_fields, 1,
        )
    }


def _observation(index: int, **overrides) -> ValuationObservation:
    month = index + 1
    values = {
        "ticker": "NVDA",
        "metric": "price_to_fcf_per_share",
        "numerator": 20.0 + index,
        "denominator": 1.0,
        "numerator_as_of": f"2025-{month:02d}-28T21:00:00Z",
        "denominator_period_end": "2024-12-31",
        "denominator_available_at": "2025-01-20T21:00:00Z",
        "definition_id": "trailing_fcf_per_share_v1",
        "source": "reviewed_local_evidence",
        "source_ref": f"evidence://valuation/{index}",
        "retrieved_at": f"2025-{month:02d}-28T21:01:00Z",
    }
    values.update(overrides)
    return ValuationObservation(**values)


def test_regime_uses_only_aligned_point_in_time_observations():
    packet = build_valuation_regime(
        tuple(_observation(index) for index in range(8)),
        ticker="NVDA",
        metric="price_to_fcf_per_share",
        as_of="2025-09-01T00:00:00Z",
    )

    assert packet.state == "ready"
    assert packet.observation_count == 8
    assert packet.latest_multiple == 27.0
    assert packet.percentile_rank == 100.0
    assert packet.segment_count == 1
    assert "descriptive" in packet.boundary


def test_regime_rejects_current_denominator_backfilled_over_older_prices():
    invalid = _observation(
        0,
        numerator_as_of="2024-12-31T21:00:00Z",
        denominator_available_at="2025-01-20T21:00:00Z",
    )
    packet = build_valuation_regime(
        (invalid,),
        ticker="NVDA",
        metric="price_to_fcf_per_share",
        as_of="2025-09-01T00:00:00Z",
    )

    assert packet.state == "insufficient_history"
    assert packet.observation_count == 0
    assert packet.rejected_count == 1
    assert "not public at the price timestamp" in packet.rejected_reasons[0]


def test_definition_change_splits_history_and_does_not_mix_regimes():
    rows = tuple(_observation(index) for index in range(4)) + tuple(
        replace(
            _observation(index + 4),
            definition_id="forward_fcf_per_share_v2",
            denominator_period_end="2025-03-31",
            denominator_available_at="2025-04-20T21:00:00Z",
        )
        for index in range(4)
    )
    packet = build_valuation_regime(
        rows,
        ticker="NVDA",
        metric="price_to_fcf_per_share",
        as_of="2025-09-01T00:00:00Z",
    )

    assert packet.segment_count == 2
    assert packet.state == "insufficient_history"
    assert packet.observation_count == 4
    assert packet.definition_id == "forward_fcf_per_share_v2"


def test_commercial_valuation_requires_exact_source_lane_scope():
    rows = tuple(_observation(index) for index in range(8))

    blocked = build_valuation_regime(
        rows,
        ticker="NVDA",
        metric="price_to_fcf_per_share",
        as_of="2025-09-01T00:00:00Z",
        commercial_mode=True,
        rights_registry=_registry("revenue"),
    )
    ready = build_valuation_regime(
        rows,
        ticker="NVDA",
        metric="price_to_fcf_per_share",
        as_of="2025-09-01T00:00:00Z",
        commercial_mode=True,
        rights_registry=_registry("valuation_history"),
    )

    assert blocked.state == "commercial_evidence_blocked"
    assert blocked.observation_count == 0
    assert blocked.commercial_blocker_count == 8
    assert "valuation_history" in blocked.commercial_blockers[0]
    assert ready.state == "ready"
    assert ready.observation_count == 8


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("numerator", float("nan")),
        ("numerator", float("inf")),
        ("numerator", float("-inf")),
        ("denominator", float("nan")),
        ("denominator", float("inf")),
        ("denominator", float("-inf")),
    ],
)
def test_regime_rejects_non_finite_multiple_inputs(field, value):
    packet = build_valuation_regime(
        (replace(_observation(0), **{field: value}),),
        ticker="NVDA",
        metric="price_to_fcf_per_share",
        as_of="2025-09-01T00:00:00Z",
        minimum_observations=1,
    )

    assert packet.state == "insufficient_history"
    assert packet.observation_count == 0
    assert packet.rejected_count == 1
    assert packet.rejected_reasons == ("numerator and denominator must be finite",)


@pytest.mark.parametrize(
    ("numerator", "denominator"),
    [
        ("", "1.0"),
        ("not-a-number", "1.0"),
        ("22.0", "not-a-number"),
    ],
)
def test_loader_keeps_valid_rows_and_rejects_invalid_numeric_evidence(
    tmp_path,
    numerator,
    denominator,
):
    observations_path = tmp_path / "historical_valuation_observations.csv"
    observations_path.write_text(
        "ticker,metric,numerator,denominator,numerator_as_of,denominator_period_end,"
        "denominator_available_at,definition_id,source,source_ref,retrieved_at\n"
        f"NVDA,price_to_fcf_per_share,{numerator},{denominator},2025-01-28T21:00:00Z,2024-12-31,"
        "2025-01-20T21:00:00Z,trailing_fcf_per_share_v1,reviewed_local_evidence,"
        "evidence://valuation/invalid,2025-01-28T21:01:00Z\n"
        "NVDA,price_to_fcf_per_share,22.0,1.0,2025-02-28T21:00:00Z,2024-12-31,"
        "2025-01-20T21:00:00Z,trailing_fcf_per_share_v1,reviewed_local_evidence,"
        "evidence://valuation/valid,2025-02-28T21:01:00Z\n",
        encoding="utf-8",
    )

    packet = build_valuation_regime(
        load_valuation_observations(observations_path),
        ticker="NVDA",
        metric="price_to_fcf_per_share",
        as_of="2025-03-01T00:00:00Z",
        minimum_observations=1,
    )

    assert packet.state == "ready"
    assert packet.observation_count == 1
    assert packet.rejected_count == 1
    assert packet.latest_multiple == 22.0
    assert packet.rejected_reasons == ("numerator and denominator must be finite",)


@pytest.mark.parametrize("period_end", ["", "2025-02-30", "2025/02/28"])
def test_regime_rejects_invalid_denominator_period_end(period_end):
    packet = build_valuation_regime(
        (_observation(0, denominator_period_end=period_end),),
        ticker="NVDA",
        metric="price_to_fcf_per_share",
        as_of="2025-09-01T00:00:00Z",
        minimum_observations=1,
    )

    assert packet.state == "insufficient_history"
    assert packet.observation_count == 0
    assert packet.rejected_count == 1
    assert packet.rejected_reasons == ("denominator_period_end must use YYYY-MM-DD",)


def test_regime_rejects_evidence_retrieved_after_review_cutoff():
    packet = build_valuation_regime(
        (_observation(0, retrieved_at="2025-09-02T00:00:00Z"),),
        ticker="NVDA",
        metric="price_to_fcf_per_share",
        as_of="2025-09-01T00:00:00Z",
        minimum_observations=1,
    )

    assert packet.state == "insufficient_history"
    assert packet.observation_count == 0
    assert packet.rejected_count == 1
    assert packet.rejected_reasons == ("observation contains post-cutoff evidence",)


def test_repeated_receipts_cannot_create_a_full_history_or_bias_the_percentile():
    first = _observation(0)
    repeated = replace(first, numerator_as_of="2025-01-28T16:00:00-05:00")
    packet = build_valuation_regime(
        (first, *([repeated] * 7)), ticker="NVDA", metric=first.metric, as_of="2025-09-01T00:00:00Z"
    )
    assert packet.state == "insufficient_history"
    assert packet.observation_count == 1 and packet.rejected_count == 7
    assert packet.source_refs == (first.source_ref,)
    assert packet.percentile_rank is None


def test_conflicting_latest_observations_withhold_comparison_in_either_order():
    series = tuple(_observation(i) for i in range(8))
    conflict = replace(series[-1], denominator=3.)
    for ordered in [(*series, conflict), (conflict, *series)]:
        packet = build_valuation_regime(
            ordered, ticker="NVDA", metric=conflict.metric, as_of="2025-09-01T00:00:00Z"
        )
        assert packet.state == "insufficient_history"
        assert packet.rejected_count == 2
        assert packet.latest_multiple is None and packet.percentile_rank is None
        assert "conflicting" in packet.rejected_reasons[0]


def test_return_to_a_previous_definition_starts_a_new_history_segment():
    series = [_observation(i) for i in range(9)]
    series[7] = replace(series[7], definition_id="other_definition")
    packet = build_valuation_regime(
        reversed(series), ticker="NVDA", metric=series[0].metric, as_of="2025-10-01T00:00:00Z"
    )
    assert packet.state == "insufficient_history" and packet.segment_count == 3
    assert packet.observation_count == 1 and packet.percentile_rank is None
    assert packet.source_refs == (series[-1].source_ref,)


@pytest.mark.parametrize("field,value", [("numerator", True), ("denominator", 1e-320),
                                          ("numerator", -1), ("denominator", -1)])
def test_invalid_price_to_fcf_ratio_is_not_a_usable_multiple(field, value):
    row = replace(_observation(0), **{field: value})
    packet = build_valuation_regime(
        (row,), ticker="NVDA", metric=row.metric, as_of="2025-09-01T00:00:00Z", minimum_observations=1
    )
    assert packet.observation_count == 0 and packet.latest_multiple is None


def test_commercial_review_checks_all_receipts_even_when_observed_at_same_instant():
    rows = tuple(_observation(i) for i in range(8))
    unapproved = replace(rows[-1], source="unreviewed_source")
    packet = build_valuation_regime(
        (*rows, unapproved), ticker="NVDA", metric=rows[0].metric, as_of="2025-09-01T00:00:00Z",
        commercial_mode=True, rights_registry=_registry("valuation_history"),
    )
    assert packet.state == "commercial_evidence_blocked" and packet.percentile_rank is None
