"""SEC acceptance times supply distinct price comparisons and never infer release dates."""

import pytest

from src import holdings_events as events, holdings_review_ui
from src.online_filing_context import build_filing_inventory
from test_holdings_event_moves import DAYS, FUNDS, _quote
from test_holdings_events import KEY, _open, _summary
from test_holdings_review_ui import _NOW, _html
from test_online_filing_context import _profile, _receipt
from test_personal_filing_check import _current_filing


pytest_plugins = ("test_holdings_events",)


def _inventory(*filings):
    receipt = _receipt(_profile(filings))
    receipt["observed_at"] = _NOW.isoformat()
    result = build_filing_inventory(receipt, ticker=KEY[0], expected_cik=KEY[1], as_of=_NOW)
    assert result["status"] == "inspection_only"
    return result


def _results(stamp, *, number=1, filed=DAYS[2], form="8-K", items="2.02,9.01"):
    return dict(_current_filing(number, filed, form=form, items=items), acceptanceDateTime=stamp)


@pytest.mark.parametrize("stamp,expected", [
    ("2026-12-07T14:29:59Z", "Before open"),
    ("2026-12-07T14:30:00Z", "During trading"),
    ("2026-12-07T20:59:59Z", "During trading"),
    ("2026-12-07T21:00:00Z", "After close"),
    ("2026-11-27T18:00:00Z", "After close"),
    ("2026-07-08T20:00:00Z", "After close"),
    ("2026-12-08T00:23:00Z", "After close"),
])
def test_acceptance_uses_eastern_time_and_regular_or_early_close(stamp, expected):
    from src.holdings_event_moves import filing_window

    day, timing, origin = filing_window({"form": "8-K", "accepted_at": stamp})
    assert timing == expected and "8-K" in origin
    assert day == ("2026-12-07" if stamp.startswith("2026-12-08T00") else stamp[:10])
    assert ":" in origin and "accepted" in origin


def test_latest_exact_acceptance_compares_saved_closes_without_creating_an_announcement(
        tmp_path, sheet, portfolio, monkeypatch):
    portfolio[1][KEY].update(_quote())
    evidence = _inventory(_results("2026-12-04T22:00:00Z", number=2, filed=DAYS[0]),
                          _results("2026-12-08T00:23:00Z", form="8-K/A"),
                          _results("2026-12-09T11:00:00Z", number=3, filed=DAYS[3], items="9.01"))
    monkeypatch.setattr(holdings_review_ui, "_saved_research", lambda *a, **k: ({}, {KEY: evidence}, set()))
    monkeypatch.setattr(holdings_review_ui, "benchmark_review", lambda **kw: (FUNDS, ()))
    app = _open(tmp_path)
    assert "No date entered" in _html(app) and not _summary(app)
    app.checkbox(key="hp-filing-moves").check().run()
    html = _html(app)
    assert not app.exception and "Price moves around SEC acceptance" in html
    assert "8-K/A · 2026-12-08" in html and "19:23" in html and "2026-12-07 · After close" in html
    assert "000000123426000001/report.htm" in html
    assert "−4.55%" in html and "−5.54 pp" in html
    assert "Scheduled date" not in html and "Owner-entered release" not in html
    assert events.announcements(tmp_path)[0] == {}
    portfolio[1][KEY]["filing_status"] = "unavailable"
    app.run()
    assert not app.exception and "Price moves around SEC acceptance" not in _html(app)
    assert not _summary(app)


@pytest.mark.parametrize("issue", ["tie", "foreign", "reused", "unrelated", "prior", "comparison gap", "missing"])
def test_ambiguous_or_unsupported_records_cannot_create_a_filing_move(tmp_path, sheet, portfolio, monkeypatch, issue):
    stamp = "2026-12-07T22:15:00Z"
    rows = [_results(stamp)]
    if issue == "tie":
        rows.append(_results(stamp, number=2))
    elif issue == "foreign":
        rows = [_results(stamp, form="6-K")]
    elif issue == "reused":
        rows.append(_results("2026-12-07T22:14:00Z", items="9.01"))
    elif issue == "unrelated":
        rows = [_results(stamp, items="9.01")]
    elif issue == "comparison gap":
        portfolio[1][KEY]["filing_comparison_incomplete"] = True
    elif issue == "missing":
        rows.append(dict(_results("2026-12-08T15:00:00Z", number=2), primaryDocument=""))
    inventory = _inventory(*rows)
    monkeypatch.setattr(holdings_review_ui, "_saved_research", lambda *a, **k: ({}, {KEY: inventory}, set()))
    if issue == "prior":
        monkeypatch.setattr(holdings_review_ui, "_apply_prior_filing_checks",
                            lambda state, issuers, inventories, now: (inventories, {KEY}))
    app = _open(tmp_path)
    assert not app.exception and not any(c.key == "hp-filing-moves" for c in app.checkbox) and not _summary(app)
    if issue == "missing":
        assert "Check filings" in _html(app)
