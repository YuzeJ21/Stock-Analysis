"""Private review progress follows documents and sheet edits, not refresh times."""
from datetime import timedelta

import pytest
from streamlit.testing.v1 import AppTest

from src import holdings_review_inbox as inbox
from src.online_filing_context import build_filing_inventory
from src.personal_research_list import FilingFollowUps, FilingInboxRow
from test_holdings_profile import _add, _load, _path, _position, _save
from test_online_filing_context import CIK, NOW, _filing, _inventory, _profile, _receipt
from test_personal_filing_check import _current_filing


KEY = ("FICT", CIK)


def _render():
    import streamlit as st
    from src.holdings_review_inbox import render_review_inbox

    st.session_state["hp-review-inbox"] = True
    render_review_inbox(st, **st.session_state["sample"])


def _app(scope):
    app = AppTest.from_function(_render, default_timeout=10)
    app.session_state["sample"] = scope
    app.run()
    assert not app.exception
    return app


@pytest.fixture
def scope(tmp_path):
    _add(tmp_path)
    tracked = _add(tmp_path, "UNHELD", "0000004321")
    profile = _save(tmp_path, tracked, (_position(tracked[0]),), as_of="2025-01-02", confirmed=False)
    return dict(issuers=tracked[:1], rows=[(i, FilingInboxRow(i, "one_saved_filing"), FilingFollowUps())
                                         for i in tracked], updates={}, checks={}, profile=profile,
                inventories={KEY: _inventory()}, project_root=tmp_path, today=NOW.date(), profile_key="local")


def _progress_path(root):
    return _path(root).with_name(inbox._FILE)


def _button(app, label):
    next(b for b in app.button if b.label == label).click().run()
    assert not app.exception


def test_late_discovery_reopens_offline_without_dismissing_warnings_or_confirming_positions(scope, tmp_path):
    position = _path(tmp_path).read_bytes()
    path = _progress_path(tmp_path)
    app = _app(scope)
    assert not path.exists()
    link, = app.get("link_button")
    assert "10-K filed 2026-03-01" in link.proto.label and "Observed 2026-11-08" in link.proto.label
    assert link.proto.url.endswith("/1234/000000123426000001/report.htm")
    _button(app, "Defer")
    assert "0 open · 1 deferred" in app.expander[0].label
    assert path.stat().st_mode & 0o777 == 0o600
    assert all(value not in path.read_text() for value in ("FICT", CIK, "http", "report.htm", "shares"))
    app = _app(scope)
    assert app.radio[0].value == "Deferred"
    _button(app, "Mark reviewed")
    assert _app(scope).radio[0].value == "Reviewed"
    _button(app, "Reopen")
    assert "1 open · 0 deferred" in _app(scope).expander[0].label
    assert _path(tmp_path).read_bytes() == position and not scope["profile"].confirmed


def test_same_document_survives_recheck_but_amendment_and_earlier_current_report_are_open(scope):
    old = _current_filing(8, "2026-07-01")
    _button(_app(scope), "Mark reviewed")
    stamped = dict(_receipt(_profile([_filing()])), observed_at="2026-11-09T12:00:00Z")
    later = NOW + timedelta(days=1)
    changed = build_filing_inventory(stamped, ticker="FICT", expected_cik=CIK, as_of=later)
    assert _app(dict(scope, today=later.date(), inventories={KEY: changed})).radio[0].value == "Reviewed"
    scope["inventories"] = {KEY: _inventory([_filing(), old, _filing(
        "2025-12-31", "2026-07-02", "0000001234-26-000002", "10-K/A")])}
    app = _app(scope)
    assert "2 open" in app.expander[0].label
    labels = [b.proto.label for b in app.get("link_button")]
    assert any("10-K/A" in text for text in labels) and any("8-K" in text for text in labels)
    app.radio[0].set_value("Reviewed").run()
    assert len(app.get("link_button")) == 1 and "10-K filed" in app.get("link_button")[0].proto.label


def test_changed_positions_have_separate_review_state_even_for_same_day_corrections(scope, tmp_path):
    tracked = tuple(i for i, _, _ in scope["rows"])
    _button(_app(scope), "Mark reviewed")
    for count, shares in enumerate((3, 6, 3), 1):
        scope["profile"] = _save(tmp_path, tracked, (_position(tracked[0], shares),), as_of="2025-02-12")
        app = _app(scope)
        assert "1 open" in app.expander[0].label and len(app.text) == 1
        assert f"→ {shares}" in app.text[0].value and f"Save {count + 1}" in app.text[0].value
        _button(app, "Mark reviewed")
    assert _load(tmp_path, tracked) == scope["profile"]


def test_stale_actions_cannot_write_after_another_review_or_sheet_save(scope, tmp_path):
    app = _app(scope)
    _button(_app(scope), "Defer")
    path = _progress_path(tmp_path)
    saved = path.read_bytes()
    _button(app, "Mark reviewed")
    assert path.read_bytes() == saved
    tracked = tuple(i for i, _, _ in scope["rows"])
    app = _app(scope)
    _save(tmp_path, tracked, (_position(tracked[0], 10),), as_of="2025-02-12")
    _button(app, "Mark reviewed")
    assert path.read_bytes() == saved and any("could not be saved" in w.value for w in app.warning)


def test_untrusted_document_wrong_profile_and_corrupt_or_unsafe_state_cannot_be_used(scope, tmp_path):
    assert not _app(dict(scope, profile_key="default")).button
    assert not _app(dict(scope, issuers=(scope["rows"][1][0],))).button
    inventory = _inventory()
    inventory["latest"]["annual"]["source_url"] = "https://example.invalid/"
    assert not _app(dict(scope, inventories={KEY: inventory})).button
    path = _progress_path(tmp_path)
    path.write_bytes(b"invalid private content")
    path.chmod(0o600)
    for _ in range(2):
        app = _app(scope)
        assert not app.button and not app.get("link_button")
        assert "could not be verified" in app.warning[0].value and "invalid private" not in app.warning[0].value
        path.unlink()
        path.symlink_to(_path(tmp_path))
    assert path.is_symlink()


def test_reopen_superseded_deferred_document_without_affecting_new_amendment(scope):
    _button(_app(scope), "Defer")
    scope["inventories"] = {KEY: _inventory([_filing(), _filing(
        "2025-12-31", "2026-07-02", "0000001234-26-000002", "10-K/A")])}
    app = _app(scope)
    assert "1 open · 1 deferred" in app.expander[0].label
    app.radio[0].set_value("Deferred").run()
    _button(app, "Reopen")
    assert "2 open · 0 deferred" in _app(scope).expander[0].label


def test_first_seen_current_report_is_rechecked_when_results_designation_changes(scope):
    scope["inventories"] = {KEY: _inventory([_current_filing(8, "2026-08-08")])}
    _button(_app(scope), "Mark reviewed")
    scope["inventories"] = {KEY: _inventory([_current_filing(8, "2026-08-08", items="2.02")])}
    app = _app(scope)
    assert "1 open" in app.expander[0].label
    assert "Item 2.02" in app.get("link_button")[0].proto.label
