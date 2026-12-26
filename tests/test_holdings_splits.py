"""Never value old quantities on the other side of a disclosed split."""
from datetime import timedelta

import pytest

from src.holdings_analytics import historical_close_day
from src.holdings_profile import PositionProfile
from src.holdings_review_ui import printable_review
from src.holdings_value_change import compare_values
from test_holdings_analytics import A, B, DAYS, TODAY, _prices, _review
from test_holdings_replay import _expire
from test_holdings_value_change import _sheet


def _split_prices():
    data = _prices()
    row = data[A.identity]
    row.update(last_split=DAYS[-6], closes=row["closes"][-6:])
    data[B.identity]["last_split"] = None
    return data


@pytest.mark.parametrize("effective", [None, DAYS[-7], "invalid"])
def test_pre_split_or_unknown_sheet_holds_basket_and_keeps_other_prices(effective):
    checks = _split_prices()
    review = _review(checks, positions_as_of=effective)
    assert review["totals"]["value"] is None and review["correlations"] == []
    a, b = review["positions"]
    assert a["value"] is a["pnl"] is a["shock_pnl"] is None and DAYS[-6] in a["reason"]
    assert b["value"] == 225 and b["weight_pct"] is None
    assert historical_close_day((A, B), _expire(checks), today=TODAY + timedelta(days=8),
                                positions_as_of=effective) is None


def test_dated_new_share_basis_does_not_restore_pre_split_performance():
    data = _split_prices()
    result = _review(data, positions_as_of=DAYS[-6])
    assert result["totals"]["value"] == 525 and result["horizons"]["5"]["pnl"] is not None
    assert result["horizons"]["21"]["pnl"] is None and result["unknown_splits"] == []
    assert compare_values(_sheet(A), _sheet(A, day=DAYS[-1]), data, today=TODAY)["totals"] is None
    after = _sheet(A, day=DAYS[-6])
    assert compare_values(after, _sheet(A, day=DAYS[-1]), data, today=TODAY)["totals"] is not None
    assert historical_close_day((A, B), _expire(data), today=TODAY + timedelta(days=8),
                                positions_as_of=DAYS[-6]) == TODAY


@pytest.mark.parametrize("split", [DAYS[-5], "2026-10-10", True, "bad"])
def test_conflicting_or_invalid_boundary_rejects_price_history(split):
    data = _split_prices()
    data[A.identity]["last_split"] = split
    assert _review(data, positions_as_of=DAYS[-1])["totals"]["value"] is None


def test_older_cache_does_not_claim_split_verification_in_download():
    result = _review(_prices())
    profile = PositionProfile((A, B), DAYS[0], False, (), "id")
    assert result["unknown_splits"] == [A.ticker, B.ticker]
    report = printable_review(result, {}, profile).decode()
    assert "did not retain split dates" in report and "Annualized estimate · Split checks missing" in report
    assert "Price shocks and any correlations are estimates" in report
    assert "Drawdown and recovery" not in report
