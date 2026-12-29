"""An old direction can challenge a draft without giving the model a forecast or a write path."""
from datetime import date
import json

import test_online_research_tools
import test_reported_earnings

from src import holdings_expectations as review, holdings_passage_review as local
from src.online_research_context_store import _snapshot
from test_holdings_business_review import _widget
from test_holdings_earnings_review import _prior_year
from test_holdings_event_estimates import LOCKED, TARGET
from test_holdings_expectations import BEFORE, ENTRY, _held, _open, _path, _text
from test_holdings_fundamentals import KEY, _context


def _prepare(tmp_path, monkeypatch):
    _held(tmp_path)
    monkeypatch.setattr(review, "_now", lambda: BEFORE)
    review._save(tmp_path, (KEY,), None, KEY, ENTRY.start, ENTRY.end, ENTRY.basis, "18",
                 reason="I expect net income to rise YoY.", alternative="I expect net income to fall YoY.")
    for module in (test_online_research_tools, test_reported_earnings):
        monkeypatch.setattr(module, "NOW", LOCKED)
    monkeypatch.setattr(review, "_now", lambda: LOCKED)
    data = _context(_prior_year)
    inventory = data["filing_inventory"]
    app = _open(tmp_path, LOCKED.date(), {KEY: _snapshot(data)})
    app.session_state["inventories"] = {KEY: inventory}
    app.session_state["checks"] = {KEY: dict(filing_status="checked", filing_success_at=inventory["observed_at"])}
    app.session_state["coverage"] = {KEY: "Checked"}
    app.date_input[0].set_value(date.fromisoformat(TARGET.start))
    app.date_input[1].set_value(date.fromisoformat(TARGET.end)).run()
    assert not app.exception
    app.text_input[0].set_value("15")
    app.text_input[1].set_value("Net income will rise YoY.")
    app.text_input[2].set_value("Net income will fall YoY.")
    _widget(app.selectbox, "Revisit if reported amount is").select("Below")
    _widget(app.text_input, "Review threshold in full USD").set_value("9")
    _widget(app.text_input, "Lowest expected USD").set_value("9")
    _widget(app.text_input, "Highest expected USD").set_value("16")
    return app


def _submit(app, label):
    _widget(app.button, label).click().run()
    assert not app.exception
    return "\n".join(t.value for t in app.text)


def test_manual_replay_binds_the_signed_change_to_the_review_rule_and_checked_filings(tmp_path, monkeypatch):
    monkeypatch.setattr(local, "_run_swift", lambda _: (_ for _ in ()).throw(AssertionError("No consent")))
    app = _prepare(tmp_path, monkeypatch)
    original = _path(tmp_path).read_bytes()
    text = _submit(app, "Preview before locking")
    assert "Reported · $17.00 to $13.00 · −$4.00" in text
    assert "$13.00 −$4.00 = $9.00 · Within my range · No review triggered" in text
    assert "contradict your stated direction" in _text(app)
    assert any("Earlier baseline · 10-Q ended 2024-09-30" in b.proto.label for b in app.get("link_button"))
    assert any("Earlier result · 10-Q ended 2025-09-30" in b.proto.label for b in app.get("link_button"))
    _widget(app.text_input, "Review threshold in full USD").set_value("10")
    assert "Within my range · Review triggered" in _submit(app, "Preview before locking")
    app.session_state["incomplete"] = {KEY}
    _submit(app, "Save my expectation")
    assert app.warning and _path(tmp_path).read_bytes() == original
    assert "Hypothetical ·" not in _submit(app, "Preview before locking")


def test_only_selected_matches_reach_the_local_question_and_never_control_the_lock(tmp_path, monkeypatch):
    calls = []
    answers = iter(("A timing", "skip"))
    monkeypatch.setattr(local, "_run_swift", lambda payload: calls.append(json.loads(payload)) or next(answers))
    app = _prepare(tmp_path, monkeypatch)
    original = _path(tmp_path).read_bytes()
    picker = _widget(app.multiselect, "Earlier results for this Mac")
    picker.select(picker.options[0])
    ask = "Preview and ask this Mac"
    text = _submit(app, ask)
    assert "Suggested question · NetIncomeLoss" in text and "shifted between reporting periods" in text
    assert len(calls) == 1 and calls[0]["assumption"] == "Net income will rise YoY."
    assert calls[0]["passages"][0]["text"] == "NetIncomeLoss · 2024-09-30 to 2025-09-30 · YoY · Down"
    assert set(calls[0]) == {"assumption", "alternative", "passages"} and "I expect" not in str(calls)
    text = _submit(app, ask)
    assert "Suggested question ·" not in text and "No review triggered" in text and "did not select" in _text(app)
    app.text_input[1].set_value("Net income will rise QoQ.")
    app.text_input[2].set_value("Net income will fall QoQ.")
    assert "Hypothetical ·" not in _submit(app, ask)
    assert len(calls) == 2 and _path(tmp_path).read_bytes() == original
    app.text_input[1].set_value("Net income will rise YoY.")
    app.text_input[2].set_value("Net income will fall YoY.")
    _submit(app, "Save my expectation")
    assert _path(tmp_path).read_bytes() == original and app.warning
    _submit(app, "Preview before locking")
    _submit(app, "Save my expectation")
    assert app.success and len(calls) == 2 and review.expectations(tmp_path)[0][-1].usd == "15"
