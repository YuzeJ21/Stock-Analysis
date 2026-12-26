"""Annual P/E checks on synthetic statements and independently corroborated closes."""

from copy import deepcopy
from datetime import timedelta
import json

import pytest

from src.online_company_prices import price_source_url
from src.online_research_context_store import _snapshot
from test_holdings_valuation import PEER_NOW, _with_references, reseal_inventory


TODAY = PEER_NOW.date()
DAY, PREVIOUS = "2026-10-30", "2026-10-29"


@pytest.fixture(scope="module")
def sample():
    return _with_references()


def _save(context, price, eps=1, day=DAY):
    source = deepcopy(context)
    if day < DAY:
        source = json.loads(json.dumps(source).replace(PEER_NOW.isoformat(), f"{day}T22:00:00+00:00"))
        source["filing_inventory"] = reseal_inventory(source["filing_inventory"])
    peers = source["peer_read_through"]
    for row in (peers["subject"], *peers["peers"]):
        row.update(price_date=day, price_history_last_date=day)
    source["price_context"].update(last_price_date=day, close=price)
    peers["subject"].update(price=price, eps=eps, multiple=price / eps)
    peers["premium_fraction"] = price / eps / peers["peer_median"] - 1
    peers["subject_source_context"]["close_date_observation"].update(quote_day=day, close_day=day)
    return _snapshot(source)


def _inputs(sample, price=30, eps=1):
    issuer, context = sample
    check = dict(price_status="checked", currency="USD", price_url=price_source_url(issuer.ticker),
                 last_split=None, filing_status="checked", close=price, close_date=DAY, closes=[(DAY, price)],
                 price_success_at=PEER_NOW.isoformat())
    return dict(issuer=issuer, saves=[_save(context, price, eps)], check=check, today=TODAY, incomplete=False,
                inventory=deepcopy(context["filing_inventory"]), lower="25", upper="29")


def _read(**data):
    from src.holdings_pe_alerts import pe_reading

    return pe_reading(**data)


@pytest.mark.parametrize("day,price", [(DAY, 30), (PREVIOUS, 29)])
def test_split_conflict_on_the_same_annual_eps_cannot_trigger_a_pe_watch(sample, day, price):
    data = _inputs(sample)
    duplicate = deepcopy(sample[1])
    duplicate["peer_read_through"]["subject"]["last_split"] = "2026-01-02"
    data["saves"].append(_save(duplicate, price, day=day))
    hit, reason, url = _read(**data)
    assert hit is None and "split" in reason and url is None


@pytest.mark.parametrize("price,eps,expected,number", [
    (30, 1, True, "30.00"), (25, 1, False, "25.00"), (29, 1, False, "29.00"),
    (2.9, .1, False, "29.00"), (24.9999, 1, True, "24.9999"), (29.0001, 1, True, "29.0001"),
    (29.0000001, 1, True, "29.0000001"),
])
def test_strict_bounds_check_price_over_diluted_eps_without_rounding_before_comparison(sample, price, eps,
                                                                                      expected, number):
    values = _inputs(sample, price, eps)
    original = deepcopy(values)
    hit, detail, url = _read(**values)
    assert hit is expected and f"{number}×" in detail and DAY in detail
    assert "2025-12-31" in detail and "2026-11-01" in detail
    assert url == values["inventory"]["latest"]["annual"]["source_url"]
    assert values == original


def test_nearby_quotes_on_opposite_sides_of_a_level_do_not_supply_a_direction(sample):
    data = _inputs(sample, 29.0000001)
    data["check"].update(close=29, closes=[(DAY, 29)])
    hit, reason, url = _read(**data)
    assert hit is None and "close" in reason and url is None


def test_both_limit_distances_use_price_relative_to_current_close_at_unchanged_annual_eps(sample):
    hit, detail, _ = _read(**_inputs(sample, 54, 2))
    assert hit is False
    assert "Fixed annual EPS $2.00" in detail
    assert "25× at $50.00 (−7.41%)" in detail and "29× at $58.00 (+7.41%)" in detail
    one = dict(_inputs(sample, 2.9, .1), lower=None)
    hit, detail, _ = _read(**one)
    assert hit is False and "29× at $2.90 (at close)" in detail and "25×" not in detail
    small = dict(_inputs(sample, 2.9000001, .1), lower=None, upper="29.000002")
    hit, detail, _ = _read(**small)
    assert hit is False and "29.000002× at $2.9000002 (up <0.01%)" in detail
    assert "down <0.01%" in _read(**dict(small, upper="29"))[1]


@pytest.mark.parametrize("price,previous", [(27, 24), (29, 30), (25, 24)])
def test_return_within_levels_requires_an_independent_prior_save_and_does_not_trigger(sample, price, previous):
    data = _inputs(sample, price)
    data["check"]["closes"].insert(0, (PREVIOUS, previous))
    assert "Back within" not in _read(**data)[1]
    data["saves"].append(_save(sample[1], previous, day=PREVIOUS))
    hit, detail, _ = _read(**data)
    assert hit is False and f"Back within limits since {PREVIOUS} ({previous:.2f}×)" in detail
    data["check"]["closes"][0] = (PREVIOUS, previous + 1)
    assert "Back within" not in _read(**data)[1]


@pytest.mark.parametrize("damage", ["unavailable", "incomplete", "missing filing", "newer failed", "old",
                                    "wrong quote", "wrong symbol", "split", "premarket", "unverified eps",
                                    "conflict", "stale price", "different currency", "early observation"])
def test_ineligible_evidence_is_never_treated_as_a_pass_or_replaced_by_older_saves(sample, damage):
    values = _inputs(sample)
    check = values["check"]
    if damage == "unavailable":
        check["filing_status"] = "unavailable"
    elif damage == "incomplete":
        values["incomplete"] = True
    elif damage == "missing filing":
        values["inventory"] = None
    elif damage == "newer failed":
        values["saves"].insert(0, _snapshot(dict(sample[1], peer_read_through={"status": "not_requested"})))
    elif damage == "old":
        values["today"] += timedelta(days=7)
    elif damage == "wrong quote":
        check.update(close=31, closes=[(DAY, 31)])
    elif damage == "wrong symbol":
        check["price_url"] = price_source_url("MOCK")
    elif damage == "split":
        check["last_split"] = DAY
    elif damage == "premarket":
        check["price_success_at"] = DAY + "T19:59:59Z"
    elif damage == "unverified eps":
        values["saves"][0]["context"]["peer_read_through"]["subject"]["eps"] = 1.2
    elif damage == "conflict":
        values["saves"].append(_save(sample[1], 25, eps=2, day=PREVIOUS))
    elif damage == "stale price":
        check["price_status"] = "stale"
    elif damage == "different currency":
        check["currency"] = "CAD"
    elif damage == "early observation":
        context = deepcopy(sample[1])
        context["peer_read_through"]["subject"]["price_observed_at"] = DAY + "T18:00:00Z"
        values["saves"] = [_save(context, 30)]
    hit, reason, url = _read(**values)
    assert hit is None and reason and url is None


@pytest.mark.parametrize("price,previous,lower,upper,crossed", [
    (30, 29, None, "29", True), (30, 31, None, "29", False), (24, 25, "25", None, True),
    (24, 23, "25", None, False), (25, 26, "25", None, False),
])
def test_crossing_requires_verified_consecutive_observations_on_the_same_annual_basis(
        sample, price, previous, lower, upper, crossed):
    data = _inputs(sample, price)
    data.update(lower=lower, upper=upper)
    data["saves"].append(_save(sample[1], previous, day=PREVIOUS))
    data["check"]["closes"].insert(0, (PREVIOUS, previous))
    hit, detail, _ = _read(**data)
    assert hit is (price != 25) and ("Crossed" in detail) == crossed
    if crossed:
        assert PREVIOUS in detail


@pytest.mark.parametrize("problem", ["missing", "unmatched", "skipped", "conflict", "no close", "unsupported"])
def test_incomplete_previous_evidence_never_turns_an_active_threshold_into_a_crossing(sample, problem):
    data = _inputs(sample)
    day = PREVIOUS if problem != "skipped" else "2026-10-28"
    if problem != "no close":
        data["check"]["closes"].insert(0, (day, 26 if problem == "unmatched" else 25))
    if problem != "missing":
        data["saves"].append(_save(sample[1], 25, day=day))
    if problem == "conflict":
        data["saves"].append(_save(sample[1], 24, day=day))
    elif problem == "unsupported":
        previous = data["saves"][-1]["context"]
        del previous["peer_read_through"]["subject"]["last_split"]
        data["saves"][-1] = _snapshot(previous)
    hit, detail, _ = _read(**data)
    assert hit is True and "Crossed" not in detail
