"""A dated replay is an explicit, private reading of aged checks, separate from a refresh."""
from copy import deepcopy
from datetime import timedelta

import pytest

from src import holdings_benchmarks, holdings_review_ui
from src.holdings_analytics import analyze_holdings, historical_close_day
from src.holdings_profile import PositionProfile
from src.holdings_review_ui import printable_review
from test_holdings_analytics import A, B, TODAY, _prices
from test_holdings_review_ui import _DAYS, _NOW, _Clock, _html, _open, _section, portfolio  # noqa: F401


def _expire(checks):
    for record in checks.values():
        record.update(price_status="stale", original_price_status="checked",
                      price_success_at=record["close_date"] + "T23:00:00Z")
    return checks


LATER = TODAY + timedelta(days=8)


def test_expired_legacy_closes_explain_risk_hold_and_open_overview_without_requests(
        tmp_path, portfolio, monkeypatch):  # noqa: F811
    _, checks = portfolio
    _expire(checks)
    saved = deepcopy(checks)

    class Later(_Clock):
        @classmethod
        def now(cls, tz):
            return (_NOW + timedelta(days=8)).astimezone(tz)

    monkeypatch.setattr(holdings_review_ui, "datetime", Later)
    app = _open(tmp_path)
    _section(app, "Stress test")
    assert not any("matching closes" in c.value for c in app.caption)
    next(x for x in app.checkbox if "expired closes" in x.label).check().run()
    assert not app.exception and "How risk changed" not in _html(app)
    assert any("4 of 4 holdings have 22 matching closes" in c.value and "0 of 4 have split checks" in c.value
               for c in app.caption)
    assert "Split checks missing" in _html(app)
    app.button(key="hp-risk-refresh-options").click().run()
    assert not app.exception and app.radio(key="hp-section").value == "Overview"
    assert any(b.label == "Refresh tracked prices and benchmarks" for b in app.button)
    assert checks == saved


def test_originally_checked_expired_prices_require_a_distinct_historical_request():
    checks = _expire(_prices())
    saved = deepcopy(checks)
    assert historical_close_day((A, B), checks, today=TODAY + timedelta(days=7)) is None
    assert historical_close_day((A, B), checks, today=LATER) == TODAY
    assert analyze_holdings((A, B), checks, today=LATER)["totals"]["value"] is None
    result = analyze_holdings((A, B), checks, today=LATER, historical=True)
    assert result["historical"] and result["as_of"] == str(TODAY) and result["totals"]["value"] == 525
    profile = PositionProfile((A, B), str(TODAY), True, (), "private")
    html = printable_review(result, {("OTHER", "0000000999"): {}}, profile).decode()
    assert f"Historical prices only · {TODAY}" in html and "$525.00" in html and "Earnings bridge" not in html
    assert checks == saved


@pytest.mark.parametrize("change", [
    {"price_status": "unavailable"}, {"price_status": "not_attempted"}, {"original_price_status": "stale"},
    {"original_price_status": None}, {"price_success_at": None}, {"price_success_at": "2026-10-01T01:00:00Z"},
    {"close_date": "2026-08-17"}, {"price_url": "https://example.org/wrong"}, {"close": 999},
])
def test_replay_never_bypasses_a_failed_check_or_changed_price(change):
    checks = _expire(_prices())
    checks[A.identity].update(change)
    with pytest.raises(ValueError):
        analyze_holdings((A, B), checks, today=LATER, historical=True)


@pytest.mark.parametrize("later_fund", [False, True])
def test_historical_prices_and_export_are_explicit_and_bound_to_the_sheet(
        tmp_path, portfolio, monkeypatch, later_fund):  # noqa: F811
    from test_holdings_review_ui import _capture_reports

    tracked, checks = portfolio
    _expire(checks)
    raw = "ticker,date,close\n" + "".join(f"QQQ,{day},100\n" for day in _DAYS)
    observed = _NOW
    if later_fund:
        raw += "QQQ,2026-12-16,900\n"
        observed += timedelta(days=1)
    monkeypatch.setattr(holdings_benchmarks, "_now", lambda: observed)
    holdings_benchmarks.import_benchmark_csv("QQQ", raw.encode(), profile_key="local", project_root=tmp_path,
                                            today=observed.date(), source_url="https://stockanalysis.com/etf/qqq/history/")
    cache, = tmp_path.rglob("*.QQQ.external.json")
    original = cache.read_bytes()
    downloads = _capture_reports(monkeypatch)

    class Later(_Clock):
        @classmethod
        def now(cls, tz):
            return (_NOW + timedelta(days=8)).astimezone(tz)

    monkeypatch.setattr(holdings_review_ui, "datetime", Later)
    app = _open(tmp_path)
    assert "$1,410.00" not in _html(app)
    toggle = next(x for x in app.checkbox if "expired closes" in x.label)
    toggle.check().run()
    assert not app.exception and "$1,410.00" in _html(app)
    assert any("Historical prices only" in x.value for x in app.warning)
    assert [x.key for x in app.get("download_button")] == ["hp-history-export"]
    source = f"QQQ · Stock Analysis external import · {_DAYS[0]} to {_DAYS[-1]}"
    assert source in downloads[-1] and "Gap vs QQQ" in downloads[-1]
    if later_fund:
        assert "observed 2026-12-16" in downloads[-1] and "800.00%" not in downloads[-1]
    _section(app, "Performance")
    assert "Gap vs QQQ" in _html(app) and "Check benchmark prices" not in _html(app)
    assert any(source in c.value for c in app.caption) and cache.read_bytes() == original
    assert any("Historical prices only" in x.value for x in app.warning)
    _section(app, "Overview")
    checks[tracked[0].ticker, tracked[0].sec_cik]["price_status"] = "unavailable"
    app.run()
    assert not app.exception and "$1,410.00" not in _html(app)
    assert all("expired closes" not in x.label for x in app.checkbox)
    assert all(x.key != "hp-history-export" for x in app.get("download_button"))
