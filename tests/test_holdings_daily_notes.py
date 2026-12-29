"""Follow the original pair note to its operating evidence independently of price availability."""
from dataclasses import replace
from datetime import datetime

from src import holdings_gap_memory as memory
from src.holdings_private_history import publish_history
from src.holdings_sessions import adjacent_session
from src.personal_research_list import _list_directory
from test_holdings_business_review import _table, _widget
from test_holdings_daily_session import _button, _questions, _select
from test_holdings_review_ui import _open, portfolio as portfolio
from test_holdings_watchlist_fit import _shared_filing_setup

_TITLE = "Revisit FICT / MOCK after a filing · Note from "
_SAVED = "2025-08-18T01:00:00+00:00"


def _seed(tmp_path, portfolio, monkeypatch):
    profile, original, first, records, _ = _shared_filing_setup(tmp_path, portfolio, monkeypatch, prices="stale")
    row = original[0][0]
    day = datetime.fromisoformat(row.saved_at).date()
    for _ in range(6):
        day = adjacent_session(day, 1)
    note = memory.Note(row.saved_at, "FICT", "MOCK", str(day), 2, 1, "a"*64, "Private lesson.", _SAVED)
    with _list_directory(tmp_path) as fd:
        publish_history(fd, memory._FILE, memory._SCHEMA, (note,))
    return profile, row, first, records, note


def test_daily_reopens_original_note_on_checked_later_results_without_prices(tmp_path, portfolio, monkeypatch):
    _, group, _, _, note = _seed(tmp_path, portfolio, monkeypatch)
    app = _open(tmp_path)
    assert _button(app, _TITLE+_SAVED)
    assert all(note.interpretation not in t.value for t in app.text)
    app.button(key="hp-reading-start").click().run()
    selected = _select(app, _TITLE)
    _button(app, "Inspect this note and its filings").click().run()
    assert not app.exception and app.radio(key="hp-section").value == "Financials"
    assert any(note.interpretation in t.value for t in app.text)
    assert any(group.event in t.value for t in app.text)
    assert not any("Check another event." in t.value for t in app.text)
    table = _table(app, "Operating evidence around the saved interpretation")
    assert table[1][4] != "Unknown" and table[3][4] == "Unknown"
    assert "after note" in _widget(app.selectbox, "Inspect evidence from one side of the note").value
    app.button(key="hp-reading-back").click().run()
    assert _questions(app).value == selected and "hp-pair-evidence" not in app.session_state


def test_changed_filing_invalidates_old_target_and_newer_note_supersedes_original(tmp_path, portfolio, monkeypatch):
    _, _, first, records, note = _seed(tmp_path, portfolio, monkeypatch)
    app = _open(tmp_path)
    stale = _button(app, _TITLE+_SAVED)
    removed = records.pop(first)
    stale.click().run()
    assert not app.exception and any("filing evidence changed" in w.value for w in app.warning)
    assert not any(note.interpretation in t.value for t in app.text)
    records[first] = removed
    latest = replace(note, saved_at="2025-11-25T01:00:00+00:00", digest="b"*64)
    with _list_directory(tmp_path) as fd:
        publish_history(fd, memory._FILE, memory._SCHEMA, (note, latest))
    app = _open(tmp_path)
    assert not app.exception and not any(_TITLE in w.label for w in app.button)
