"""Synthetic personal estimates, with signed and absolute differences from direct 10-Q amounts."""

from dataclasses import replace
from datetime import datetime
import re

import pytest

from src import holdings_expectations as review
from src.online_research_context_store import _snapshot
from test_holdings_expectations import ENTRY, _held, _open, _path, _record, _text
from test_holdings_fundamentals import FICT, KEY, NOW, OTHER, _context
from test_online_filing_context import _filing


FIRST = replace(ENTRY, start="2025-01-01", end="2025-03-31", saved_at="2024-12-01T12:00:00Z", usd="-6")
SECOND = replace(ENTRY, start="2025-04-01", end="2025-06-30", saved_at="2025-03-12T12:00:00Z", usd="0")
FUTURE = replace(ENTRY, start="2027-01-01", end="2027-03-31", usd="2")


def _seed(tmp_path, monkeypatch, entries):
    _held(tmp_path)
    for row in entries:
        monkeypatch.setattr(review, "_now", lambda: datetime.fromisoformat(row.saved_at))
        _record(tmp_path, review.expectations(tmp_path)[1], row)
    monkeypatch.setattr(review, "_now", lambda: NOW)


def _summary(app, title="Historical estimate accuracy"):
    panel = next((n.proto.body for n in app.get("html") if title in n.proto.body), "")
    return [re.findall(r"<t[dh][^>]*>([^<]*)</t[dh]>", row)
            for row in re.findall("<tr>(.*?)</tr>", panel)][1:]


def test_signed_and_absolute_errors_include_losses_zeroes_and_offsetting_misses(tmp_path, monkeypatch):
    # Reported -12, 0 and 13 against -6, 0 and 10. A positive-only ratio would miss two quarters.
    _seed(tmp_path, monkeypatch, [FIRST, SECOND, ENTRY, FUTURE])
    original = _path(tmp_path).read_bytes()
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(_context())})
    assert _summary(app) == [["FICT", "Net income", "Before", "3 of 3", ENTRY.end, "-1.00", "3.00", "1 / 1 / 1"]]
    assert "2025-03-31" in _text(app) and "2025-09-30" in _text(app)
    assert "Reported USD -12" in _text(app) and "Reported USD 0" in _text(app)
    assert "000000123425000003/report.htm" in _text(app)
    picker = next(item for item in app.selectbox if item.label == "Saved expectations")
    picker.select("FICT · 2025-09-30").run()
    assert not app.exception and not _summary(app)
    assert "Difference +3" in _text(app) and "Reported USD -12" not in _text(app)
    assert _path(tmp_path).read_bytes() == original


def test_definition_and_timing_stay_separate_and_unmatched_periods_stay_in_coverage(tmp_path, monkeypatch):
    rows = [FIRST, replace(FIRST, basis="Revenues", usd="90"), SECOND,
            replace(SECOND, basis="SalesRevenueNet", usd="100"), replace(ENTRY, basis="Revenues", usd="134"),
            replace(ENTRY, saved_at="2025-07-09T09:00:00Z"), replace(FUTURE, start="2025-10-01",
                end="2025-12-31", saved_at="2025-09-30T12:00:00Z")]
    _seed(tmp_path, monkeypatch, rows)
    snapshots = {KEY: _snapshot(_context())}
    app = _open(tmp_path, NOW.date(), snapshots)
    table = _summary(app)
    assert len(table) == 4
    assert ["FICT", "Net income", "Before", "2 of 3", SECOND.end, "-3.00", "3.00", "1 / 1 / 0"] in table
    assert ["FICT", "Net income", "During", "1 of 1", ENTRY.end, "+3.00", "3.00", "0 / 0 / 1"] in table
    assert ["FICT", "Revenue", "Before", "2 of 2", ENTRY.end, "+3.00", "7.00", "1 / 0 / 1"] in table
    assert ["FICT", "Revenue · net sales", "Before", "0 of 1", "—", "—", "—", "—"] in table
    assert "No matching dates and US GAAP figure" in _text(app) and "No matching direct 10-Q" in _text(app)
    for other in (OTHER, replace(FICT, sec_cik=OTHER.sec_cik)):
        assert not _summary(_open(tmp_path, NOW.date(), snapshots, (other,)))


def test_range_history_measures_misses_beyond_bounds_and_keeps_ineligible_quarters_visible(tmp_path, monkeypatch):
    def amend(facts, filings):
        filings.append(_filing(ENTRY.end, "2026-05-01", "0000001234-26-000038", "10-Q/A"))

    entries = [replace(FIRST, low_usd="-9", high_usd="-4"),
               replace(FIRST, basis="Revenues", usd="90"),
               replace(SECOND, low_usd="-1", high_usd="0"),
               replace(SECOND, basis="SalesRevenueNet", usd="100", low_usd="90", high_usd="110"),
               replace(ENTRY, low_usd="8", high_usd="12"),
               replace(FUTURE, low_usd="0", high_usd="5"),
               replace(ENTRY, basis="Revenues", usd="130", low_usd="127", high_usd="131",
                       saved_at="2025-07-09T09:00:00Z")]
    _seed(tmp_path, monkeypatch, entries)
    original = _path(tmp_path).read_bytes()
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(_context())})
    table = _summary(app, "My forecast ranges")
    assert len(table) == 3
    assert ["FICT", "Net income", "Before", "3 of 3", "1 / 1 / 1", "3.33", "2.00"] in table
    assert ["FICT", "Revenue", "During", "1 of 1", "0 / 1 / 0", "4.00", "—"] in table
    assert ["FICT", "Revenue · net sales", "Before", "0 of 1", "—", "—", "—"] in table
    app.session_state["snapshots"] = {KEY: _snapshot(_context(amend))}
    app.run()
    assert not app.exception
    assert ["FICT", "Net income", "Before", "2 of 3", "1 / 1 / 0", "3.00", "3.00"] in _summary(app, "My forecast ranges")
    assert _path(tmp_path).read_bytes() == original


def test_amendment_withdraws_the_latest_result_without_hiding_the_closed_estimate(tmp_path, monkeypatch):
    def amend(facts, filings):
        filings.append(_filing(ENTRY.end, "2026-05-01", "0000001234-26-000038", "10-Q/A"))

    _seed(tmp_path, monkeypatch, [SECOND, ENTRY])
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(_context())})
    assert _summary(app)[0][3:6] == ["2 of 2", ENTRY.end, "+1.50"]
    app.session_state["snapshots"] = {KEY: _snapshot(_context(amend))}
    app.run()
    assert not app.exception and _summary(app)[0][3:6] == ["1 of 2", SECOND.end, "0.00"]
    assert "10-Q amendment requires review" in _text(app) and "Difference +3" not in _text(app)


@pytest.mark.parametrize("problem", ["amendment", "incomplete check", "broken save", "future observation",
                                     "wrong start", "issuer mismatch"])
def test_missing_and_conflicting_evidence_never_become_zero_errors(problem):
    def amend(facts, filings):
        filings.append(_filing(FIRST.end, "2026-05-01", "0000001234-26-000038", "10-Q/A"))

    entry, issuer, saved, inventory, when = FIRST, FICT, _snapshot(_context()), None, NOW
    if problem == "amendment":
        inventory = _context(amend)["filing_inventory"]
    elif problem == "broken save":
        saved["snapshot_sha256"] = "0" * 64
    elif problem == "future observation":
        when = NOW.replace(hour=0)
    elif problem == "wrong start":
        entry = replace(FIRST, start="2025-01-02")
    elif problem == "issuer mismatch":
        issuer = OTHER
    detail, gap = review._assessment(entry, issuer, saved, inventory, when, incomplete=problem == "incomplete check")
    assert detail and "Reported USD" not in detail and gap is None
