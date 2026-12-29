"""Prospective range confidence and rechecked outcomes, using only fictional estimates."""
from dataclasses import replace
from datetime import date
from decimal import Decimal
from hashlib import sha256
import json

import pytest

from src import holdings_expectations as review, holdings_range_confidence as confidence
from src.holdings_estimate_outcomes import _assessment_id
from src.online_research_context_store import _snapshot
from test_holdings_expectations import BEFORE, ENTRY, _held, _open, _path, _record, _text
from test_holdings_fundamentals import KEY, NOW, _context


def test_optional_chance_keeps_prior_records_and_assessment_ids(tmp_path, monkeypatch):
    _held(tmp_path)
    monkeypatch.setattr(review, "_now", lambda: BEFORE)
    old = replace(ENTRY, low_usd="-1", high_usd="15")
    _record(tmp_path, entry=old)
    before = json.loads(_path(tmp_path).read_bytes())
    assert before["schema"] == "holding-expectations-v3"
    bare, = before["entries"]
    assert "range_confidence" not in bare
    for invalid in ("-1", "101", "80.5", "1e1", " 5", "05", "４", None, 0, False):
        with pytest.raises(ValueError):
            replace(old, range_confidence=invalid)
    with pytest.raises(ValueError):
        replace(ENTRY, range_confidence="0")
    review._save(tmp_path, (KEY,), review.expectations(tmp_path)[1], KEY, ENTRY.start, ENTRY.end, "Revenues",
                 "150", low_usd="140", high_usd="160", range_confidence="0")
    mixed = json.loads(_path(tmp_path).read_bytes())
    assert mixed["schema"] == "holding-expectations-v8" and mixed["entries"][0] == bare
    prior, new = review.expectations(tmp_path)[0]
    assert new.range_confidence == "0" and prior == old
    anchor = dict(accession="filing", accepted_at=NOW.isoformat())
    legacy = dict(bare, reason="", alternative="", thesis_ref="")
    expected = "estimate-" + sha256(review._json((legacy, "filing", NOW.isoformat(), "13"))).hexdigest()
    assert _assessment_id(review.MatchedEstimate(prior, Decimal(13)), anchor) == expected


def test_scoring_includes_ties_and_extreme_chances_but_skips_unknown_outcomes():
    row = replace(ENTRY, usd="-1", low_usd="-2", high_usd="0")
    result = confidence.score([
        (row, Decimal(0)), (replace(row, range_confidence="55"), None),
        (replace(row, range_confidence="0"), Decimal("-2")),
        (replace(row, range_confidence="100"), Decimal(0)),
        (replace(row, range_confidence="80"), Decimal("-2.01")),
        (replace(row, range_confidence="20"), Decimal("0.01")),
    ])
    assert result == confidence.Score(5, 1, 2, 1, Decimal("0.5"), Decimal("0.5"), Decimal("0.42"))


def test_changed_chance_needs_fresh_preview_then_score_and_recall_only_checked_quarters(tmp_path, monkeypatch):
    _held(tmp_path)
    monkeypatch.setattr(review, "_now", lambda: BEFORE)
    app = _open(tmp_path, BEFORE.date())

    def submit(label):
        next(b for b in app.button if b.label == label).click().run()
        assert not app.exception

    def fill(prefix, value):
        next(w for w in app.text_input if w.label.startswith(prefix)).set_value(value)

    app.date_input[0].set_value(date.fromisoformat(ENTRY.start))
    app.date_input[1].set_value(date.fromisoformat(ENTRY.end))
    fill("My expectation", "10")
    fill("Chance the reported", "90")
    submit("Save my expectation")
    assert "Enter both range endpoints" in _text(app) and not _path(tmp_path).exists()
    fill("Lowest expected", "5")
    fill("Highest expected", "13")
    submit("Preview before locking")
    assert any("My confidence 90%" in h.proto.body for h in app.get("html"))
    fill("Chance the reported", "80")
    submit("Save my expectation")
    assert "preview no longer matches" in _text(app) and not _path(tmp_path).exists()
    submit("Preview before locking")
    submit("Save my expectation")
    assert app.success and "My confidence 80%" in _text(app)
    saved = _path(tmp_path).read_bytes()
    monkeypatch.setattr(review, "_now", lambda: NOW)
    context = _context()
    app = _open(tmp_path, NOW.date(), {KEY: _snapshot(context)})

    def scores():
        assert not app.exception
        return next(h.proto.body for h in app.get("html") if "Brier score" in h.proto.body)

    assert "0 of 1" in scores() and "0.0400" not in scores()
    app.session_state.inventories = {KEY: context["filing_inventory"]}
    app.session_state.checks = {KEY: dict(filing_status="checked",
                                          filing_success_at=context["filing_inventory"]["observed_at"])}
    app.session_state.coverage = {KEY: "Checked"}
    app.date_input[0].set_value(date(NOW.year + 1, 1, 1))
    app.date_input[1].set_value(date(NOW.year + 1, 3, 31))
    app.run()
    assert "1 of 1" in scores() and "0.0400" in scores() and "100.0%" in scores()
    assert "Average confidence 80.0% · 1 inside (100.0%)" in _text(app)
    app.session_state.incomplete = {KEY}
    app.run()
    assert "0 of 1" in scores() and "Average confidence" not in _text(app)
    assert _path(tmp_path).read_bytes() == saved
