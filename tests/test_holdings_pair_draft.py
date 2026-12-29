"""Preview an earlier pair warning without writing an interpretation into a forecast."""
from datetime import date

from src import holdings_expectations as forecasts, holdings_pair_draft as draft, holdings_review_ui as ui
from test_holdings_business_review import _widget, _table
from test_holdings_candidate_history import _record
from test_holdings_daily_notes import _seed
from test_holdings_pair_forecasts import _later
from test_holdings_review_ui import _NOW, _open, _section, portfolio as portfolio


def test_owner_preview_rechecks_both_disclosures_and_baseline_before_lock(tmp_path, portfolio, monkeypatch):
    _, group, key, records, note = _seed(tmp_path, portfolio, monkeypatch)
    record = _record(_later)
    records[key] = record.saves[0], record.inventory
    monkeypatch.setattr(forecasts, "_now", lambda: _NOW)
    sources = {k: [s] for k, (s, _) in records.items()}
    monkeypatch.setattr(draft, "list_research_contexts", lambda **kw: sources[kw["ticker"], kw["sec_cik"]])
    notes = ui.load_disclosures()[0].copy()
    monkeypatch.setattr(draft, "load_disclosures", lambda *a, **kw: (notes, ()))
    app = _open(tmp_path)
    _section(app, "Financials")

    def run(label=None):
        if label:
            _widget(app.button, label).click()
        app.session_state["hp-expectations"] = True
        app.run()
        assert not app.exception

    run()
    _widget(app.selectbox, "US GAAP figure").select("Revenues")
    _widget(app.date_input, "Quarter starts").set_value(date(2027, 1, 1))
    _widget(app.date_input, "Quarter ends").set_value(date(2027, 3, 31))
    run()
    _widget(app.text_input, "My expectation in full USD").input("125")
    _widget(app.text_input, "Lowest expected USD").input("90")
    _widget(app.text_input, "Highest expected USD").input("150")
    _widget(app.selectbox, "Revisit if reported amount is").select("Above")
    _widget(app.text_input, "Review threshold in full USD").input("130")
    choose = _widget(app.selectbox, "Compare a previous pair warning (optional)")
    assert choose.value is None and len(choose.options) == 1
    choose.select_index(0)
    lock, preview = "Save my expectation", "Preview before locking"
    run(lock)
    assert not forecasts.expectations(tmp_path)[0] and any("pair comparison" in w.value for w in app.warning)
    run(preview)
    assert _table(app, "Where could my rule miss the pair warning?")[1] == [
        "(110 to 130]", "Warning", "Quiet", "Yes"]
    assert any(note.interpretation in t.value for t in app.text)
    peer = group.links[1].identity
    removed = notes.pop(peer)
    run(lock)
    assert not forecasts.expectations(tmp_path)[0] and any("Preview" in w.value for w in app.warning)
    notes[peer] = removed
    run(preview)
    saved = sources.pop(key)
    sources[key] = []
    run(lock)
    assert not forecasts.expectations(tmp_path)[0] and any("Preview" in w.value for w in app.warning)
    sources[key] = saved
    run(preview)
    run(lock)
    entry, = forecasts.expectations(tmp_path)[0]
    assert (entry.usd, entry.review_usd) == ("125", "130") and note.interpretation not in repr(entry)
