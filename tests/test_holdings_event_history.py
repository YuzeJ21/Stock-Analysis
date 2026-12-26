"""Verify enough post-split close evidence survives an offline reopening for older results."""
from datetime import datetime, time, timedelta
import json
from zoneinfo import ZoneInfo

import pytest

from src import holdings_benchmarks as funds
from src.holdings_event_moves import event_moves
from src.holdings_profile import Position
from test_holdings_benchmarks import _chart, _response
from test_personal_filing_check import CLOSE_CHECK_TIME, FICT
from test_personal_refresh_store import _open, _refresh, _status
import test_personal_refresh_store as monitor_fixture

pytest_plugins = ("test_personal_refresh_store",)
ET = ZoneInfo("America/New_York")
DAY = CLOSE_CHECK_TIME.date()
DAYS = [d for n in range(159, -1, -1) if (d := DAY - timedelta(days=n)).weekday() < 5
        and d.isoformat() not in {"2026-06-19", "2026-07-03", "2026-09-07"}]


def _quotes(chart, url, split):
    stamps = [int(datetime.combine(d, time(9, 30), tzinfo=ET).timestamp()) for d in DAYS]
    end = int(datetime.combine(DAY, time(16), tzinfo=ET).timestamp())
    chart["meta"].update(currentTradingPeriod={"regular": {"start": stamps[-1], "end": end}},
                         regularMarketTime=end, regularMarketPrice=11)
    chart["timestamp"] = stamps
    values = [10 if d.isoformat() < "2026-08-12" else 11 for d in DAYS]
    chart["indicators"] = dict(quote=[dict(open=values, high=values, low=values, close=values, volume=[3] * len(DAYS))])
    if split:
        chart["events"] = {"splits": {"1": {"date": stamps[-42], "numerator": 2, "denominator": 1}}}
    return _response(chart, url)


@pytest.mark.parametrize("split", (False, True))
def test_one_refresh_retains_the_prior_earnings_window_without_extra_requests(tmp_path, sources, monkeypatch, split):
    original = monitor_fixture._price_response

    def stock(**kwargs):
        def fetch(url):
            raw, _ = original(**kwargs)(url)
            return _quotes(json.loads(raw)["chart"]["result"][0], url, split)
        return fetch

    requested = []

    def benchmark(url):
        requested.append(url)
        return _quotes(_chart("SPY" if "SPY" in url else "QQQ"), url, split)

    monkeypatch.setattr(monitor_fixture, "_price_response", stock)
    monkeypatch.setattr(funds, "_now", lambda: CLOSE_CHECK_TIME)
    scope = dict(profile_key="local", project_root=tmp_path, today=DAY)
    _refresh(_open(tmp_path))
    assert not funds.refresh_benchmarks(**scope, fetcher=benchmark)
    status = _status(_open(tmp_path))
    series, _ = funds.benchmark_review(**scope)
    assert len(sources["calls"]) == 2 and len(requested) == 2
    expected = [d.isoformat() for d in DAYS[-42 if split else -90:]]
    for prices in (status["closes"], series["SPY"], series["QQQ"]):
        assert [d for d, _ in prices] == expected
    first, fifth = event_moves(Position(FICT.ticker, FICT.sec_cik, 1), "2026-08-12", "Before open", status, series,
                               positions_as_of=expected[-1], now=CLOSE_CHECK_TIME)
    if split:
        assert first.change is None and fifth.change is None and "Missing" in first.reason
    else:
        assert first.change == pytest.approx(10) and fifth.change == pytest.approx(10)
        assert first.spy == first.qqq == fifth.spy == fifth.qqq == 0
