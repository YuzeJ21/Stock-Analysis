from datetime import date
from types import SimpleNamespace

import pytest

from src import dashboard
from src.paths import DataProfile


def _profile(tmp_path):
    data = tmp_path / "data"
    (data / "reports").mkdir(parents=True)
    (data / "reports/ticker_readiness_report.csv").write_text("ticker,price_ready\nAAA,true\nBBB,true\n")
    (data / "prices.csv").write_text("ticker,date,close\nAAA,2026-12-04,5\nBBB,2026-12-11,0\n")
    return DataProfile("local", data, tmp_path / "outputs")


def _summary(profile):
    _, prices = dashboard.data_health_price_evidence(profile, date(2026, 12, 12), {})
    return {"master_universe": 2, "price_ready": 2, "_price_recency": prices}


def test_price_history_and_saved_proof_cannot_imply_current_market_coverage(tmp_path):
    summary = _summary(_profile(tmp_path))
    lanes = dashboard.data_health_public_lane_list_html(summary, research_mode=True)
    assert lanes.count("public-lane-row") == 4
    assert "0 / 2 (0.0%) recent" in lanes and "2 with enough saved history" in lanes
    assert "2026-12-04" in lanes and "7 days" in lanes and "2026-12-12" in lanes
    assert "1 older" in lanes and "1 unavailable" in lanes
    assert "Use now for market setup" not in lanes
    cards = dashboard.data_health_selected_lane_answer_cards(
        "prices", SimpleNamespace(status="current"), saved_readiness_summary=summary,
    )
    cards_text = " ".join(str(value) for card in cards for value in card.values())
    assert "0 / 2 (0.0%) recent" in cards_text and "2026-12-04" in cards_text
    assert "Price context is usable" not in cards_text
    assert "Current for saved sources" in cards_text and "preview" in cards_text
    assert "make " not in cards_text
    public = dashboard.data_health_public_lane_list_html(summary, research_mode=False)
    assert "Use now for market setup" in public and "2026-12-04" not in public
    demo = dashboard.data_health_public_lane_list_html({"master_universe": 2, "price_ready": 2}, research_mode=True)
    assert "Use now for market setup" in demo and "2026-12-04" not in demo


@pytest.mark.parametrize("state", ["recent", "partial", "missing_prices", "missing_report"])
def test_research_price_lane_uses_observations_or_shows_the_missing_evidence(tmp_path, state):
    profile = _profile(tmp_path)
    prices = profile.data_dir / "prices.csv"
    if state == "missing_prices":
        prices.unlink()
    elif state == "missing_report":
        (profile.data_dir / "reports/ticker_readiness_report.csv").unlink()
    else:
        close = 1 if state == "recent" else 0
        prices.write_text(f"ticker,date,close\nAAA,2026-12-05,5\nBBB,2026-12-11,{close}\n")
    lanes = dashboard.data_health_public_lane_list_html(_summary(profile), research_mode=True)
    if state == "missing_report":
        assert "Recent coverage unavailable" in lanes and "0 / 2" not in lanes.split("</article>")[0]
    elif state == "missing_prices":
        assert "2 unavailable" in lanes and "0 / 2 (0.0%) recent" in lanes
    elif state == "recent":
        assert "2 / 2 (100.0%) recent" in lanes
    else:
        assert "1 / 2 (50.0%) recent" in lanes and "1 unavailable" in lanes


def test_data_health_reuses_one_scan_until_date_profile_or_inputs_change(tmp_path, monkeypatch):
    profile = _profile(tmp_path)
    other = _profile(tmp_path / "other")
    calls = []
    load = dashboard.load_price_recency_coverage

    def counted(*args, **kwargs):
        calls.append(args)
        return load(*args, **kwargs)

    monkeypatch.setattr(dashboard, "load_price_recency_coverage", counted)
    cache = {}
    today = date(2026, 12, 12)
    lookup = dashboard.data_health_price_evidence
    raw_date, coverage = lookup(profile, today, cache)
    assert raw_date == "2026-12-11" and coverage["latest_usable_date"] == "2026-12-04"
    assert lookup(profile, today, cache) == (raw_date, coverage) and len(calls) == 1
    (profile.data_dir / "prices.csv").write_text("ticker,date,close\nAAA,2026-12-05,2\n")
    assert lookup(profile, today, cache)[1]["current"] == 1
    (profile.data_dir / "reports/ticker_readiness_report.csv").write_text("ticker\nAAA\n")
    assert lookup(profile, today, cache)[1]["total"] == 1
    assert lookup(profile, date(2026, 12, 13), cache)[1]["current"] == 0
    assert lookup(other, today, cache)[1]["total"] == 2 and len(calls) == 5
