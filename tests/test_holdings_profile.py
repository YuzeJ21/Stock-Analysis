"""The Monitor position sheet belongs to one private tracked list."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal
from hashlib import sha256
import json
import os

import pytest
from streamlit.testing.v1 import AppTest

from src import holdings_profile as sheet
from src.personal_research_list import add_research_issuer, load_research_list, remove_research_issuer
from test_personal_research_list import search_session


def _add(root, ticker="FICT", cik="0000001234"):
    return add_research_issuer("local", ticker, cik, search_session((ticker, cik, False)), project_root=root)


def _save(root, tracked, positions, **kwargs):
    return sheet.save_positions("local", tracked, positions, project_root=root, **kwargs)


def _load(root, tracked):
    return sheet.load_position_profile("local", tracked, project_root=root)


def _position(issuer, shares=0.25, basis=None):
    return sheet.Position(issuer.ticker, issuer.sec_cik, shares, basis)


def _path(root):
    return root / "outputs/local/personal-research-lists/local.positions.json"


def _write_packet(root, packet):
    packet.pop("sha256", None)
    packet["sha256"] = sha256(sheet._json(packet)).hexdigest()
    path = _path(root)
    path.write_bytes(sheet._json(packet) + b"\n")
    path.chmod(0o600)


def test_v1_reads_without_migration_until_edit_and_keeps_provisional_versions(tmp_path):
    tracked = _add(tmp_path)
    row = _position(tracked[0], 1.3, 0)
    _write_packet(tmp_path, dict(schema="personal-positions-v1", profile_key="local",
                                  positions=[vars(row)], as_of="2025-02-12", confirmed=False))
    original_bytes = _path(tmp_path).read_bytes()
    loaded = _load(tmp_path, tracked)
    original = sheet.PositionSnapshot((row,), "2025-02-12", False)
    assert loaded.history == (original,)
    assert _path(tmp_path).read_bytes() == original_bytes
    correction = _save(tmp_path, tracked, (row,), as_of=original.as_of, revision=loaded.revision)
    revised = sheet.PositionSnapshot((row,), original.as_of, True)
    assert correction.history == (original, revised)
    assert sheet.position_changes(original, revised) == ()
    assert json.loads(_path(tmp_path).read_bytes())["schema"] == "personal-positions-v2"
    assert _save(tmp_path, tracked, (row,), as_of=original.as_of, revision=correction.revision) == correction
    edited = _position(tracked[0], 1.1, None)
    latest = _save(tmp_path, tracked, (edited,), as_of="2025-02-18", revision=correction.revision)
    assert _load(tmp_path, tracked) == latest
    assert latest.history == (original, revised, sheet.PositionSnapshot((edited,), "2025-02-18", True))
    change, = sheet.position_changes(revised, latest.history[-1])
    assert change.before == row and change.after == edited and change.shares_delta == Decimal("-0.2")
    with pytest.raises(ValueError):
        sheet.position_changes(latest.history[-1], revised)
    with pytest.raises(ValueError):
        _save(tmp_path, tracked, (), as_of="2025-02-15", revision=latest.revision)
    assert _load(tmp_path, tracked) == latest


def test_quantity_change_preserves_ticker_reassignment_and_basis_only_edits(tmp_path):
    _add(tmp_path)
    tracked = _add(tmp_path, "OTHER", "0000009999")
    rows = tuple(_position(issuer, 2) for issuer in tracked)
    _save(tmp_path, tracked, rows, as_of="2025-01-01")
    remove_research_issuer("local", "0000001234", project_root=tmp_path)
    changed = _add(tmp_path, "FICT", "0000002222")
    held = _load(tmp_path, changed)
    assert held.history[-1].positions == rows and len(held.unmatched) == 1
    replacement = tuple(_position(issuer, 2, 0) for issuer in changed)
    profile = _save(tmp_path, changed, replacement, as_of="2025-01-01",
                    revision=held.revision, remove_unmatched=True)
    delta = {item.identity: item for item in sheet.position_changes(*profile.history)}
    assert delta["FICT", "0000001234"].after is None
    assert delta["FICT", "0000001234"].shares_delta == -2
    assert delta["FICT", "0000002222"].before is None
    assert delta["FICT", "0000002222"].shares_delta == 2
    basis = delta["OTHER", "0000009999"]
    assert basis.shares_delta == 0 and basis.before.cost_basis is None and basis.after.cost_basis == 0
    empty = _save(tmp_path, changed, (), as_of="2025-01-02", revision=profile.revision)
    assert not empty.positions and len(empty.history) == 3
    assert all(change.after is None for change in sheet.position_changes(*empty.history[-2:]))


@pytest.mark.parametrize("fault", ("shape", "invalid_row", "identity", "out_of_order", "metadata", "too_many"))
def test_invalid_history_blocks_read_and_replacement(tmp_path, monkeypatch, fault):
    tracked = _add(tmp_path)
    _save(tmp_path, tracked, (_position(tracked[0]),), as_of="2025-01-01")
    _save(tmp_path, tracked, (_position(tracked[0], 2),), as_of="2025-01-02")
    packet = json.loads(_path(tmp_path).read_bytes())
    old = packet["history"][0]
    if fault == "shape":
        packet["history"] = old
    elif fault == "invalid_row":
        old["positions"][0]["shares"] = 0
    elif fault == "identity":
        old["positions"].append(old["positions"][0])
    elif fault == "out_of_order":
        old["as_of"] = "2025-01-03"
    elif fault == "metadata":
        old["profile_key"] = "default"
    else:
        monkeypatch.setattr(sheet, "_MAX_VERSIONS", 1)
    _write_packet(tmp_path, packet)
    original = _path(tmp_path).read_bytes()
    with pytest.raises(ValueError):
        _load(tmp_path, tracked)
    with pytest.raises(ValueError):
        _save(tmp_path, tracked, ())
    assert _path(tmp_path).read_bytes() == original


def test_history_capacity_does_not_evict_an_old_sheet(tmp_path, monkeypatch):
    tracked = _add(tmp_path)
    row = _position(tracked[0])
    saved = _save(tmp_path, tracked, (row,))
    monkeypatch.setattr(sheet, "_MAX_VERSIONS", 1)
    assert _save(tmp_path, tracked, (row,), revision=saved.revision) == saved
    with pytest.raises(sheet.PositionHistoryFull):
        _save(tmp_path, tracked, (), revision=saved.revision)
    assert _load(tmp_path, tracked) == saved
    monkeypatch.setattr(sheet, "_MAX_VERSIONS", 2)
    monkeypatch.setattr(sheet, "_MAX_BYTES", _path(tmp_path).stat().st_size)
    with pytest.raises(sheet.PositionHistoryFull):
        _save(tmp_path, tracked, (), revision=saved.revision)
    assert _load(tmp_path, tracked) == saved


def test_read_empty_writes_nothing_and_missing_basis_is_distinct_from_zero(tmp_path):
    assert not _load(tmp_path, ()).positions and not list(tmp_path.iterdir())
    _add(tmp_path)
    tracked = _add(tmp_path, "OTHER", "0000009999")
    rows = (_position(tracked[0], 1.23456789), _position(tracked[1], 3, 0))
    original = _save(tmp_path, tracked, rows, as_of="2025-02-12", confirmed=False, create_only=True)
    assert _path(tmp_path).stat().st_mode & 0o777 == 0o600
    assert _load(tmp_path, tracked) == original
    assert sheet.load_positions("local", tracked, project_root=tmp_path) == rows
    assert original.as_of == "2025-02-12" and not original.confirmed and not original.unmatched
    with pytest.raises(ValueError):
        _save(tmp_path, tracked, (), create_only=True)
    updated = _save(tmp_path, tracked, rows, revision=original.revision)
    assert updated.confirmed and updated.as_of == date.today().isoformat()
    assert load_research_list("local", project_root=tmp_path) == tracked


@pytest.mark.parametrize("shares,basis", [
    (0, 1), (-1, 0), (True, None), (None, 1), (float("inf"), None), (1e21, 1),
    ("1", 0), (1, -1), (1, False), (1, "2"), (1, float("nan")), (1, 1e-25),
])
def test_position_rejects_nonfinancial_inputs(shares, basis):
    with pytest.raises(ValueError):
        sheet.Position("FICT", "0000001234", shares, basis)


def test_list_changes_hold_totals_and_never_rebind_a_ticker(tmp_path):
    first = _add(tmp_path)
    row = _position(first[0])
    initial = _save(tmp_path, first, (row,))
    tracked = _add(tmp_path, "OTHER", "0000009999")
    assert _load(tmp_path, tracked).positions == (row,)
    with pytest.raises(ValueError):
        _save(tmp_path, first, (row,))
    with pytest.raises(ValueError):
        _save(tmp_path, tracked, (row,), revision=initial.revision)
    remove_research_issuer("local", row.sec_cik, project_root=tmp_path)
    changed = _add(tmp_path, "FICT", "0000004321")
    held = _load(tmp_path, changed)
    assert held.unmatched == (row,) and not held.positions
    with pytest.raises(ValueError):
        sheet.load_positions("local", changed, project_root=tmp_path)
    with pytest.raises(ValueError):
        _save(tmp_path, changed, (), revision=held.revision)
    with pytest.raises(ValueError):
        _save(tmp_path, changed, (row,), remove_unmatched=True, revision=held.revision)
    assert _load(tmp_path, changed) == held
    _save(tmp_path, changed, (), remove_unmatched=True, revision=held.revision)
    assert not _load(tmp_path, changed).unmatched


def test_reject_foreign_issuer_repetition_bad_dates_and_metadata(tmp_path):
    tracked = _add(tmp_path)
    row = _position(tracked[0])
    for rows in [(row, row), (sheet.Position("OTHER", row.sec_cik, 1),), ({"ticker": row.ticker},)]:
        with pytest.raises(ValueError):
            _save(tmp_path, tracked, rows)
    for options in ({"confirmed": 1}, {"as_of": "bad"}, {"as_of": (date.today() + timedelta(days=1)).isoformat()}):
        with pytest.raises(ValueError):
            _save(tmp_path, tracked, (row,), **options)
    assert not _path(tmp_path).exists()


@pytest.mark.parametrize("mode,value", [
    ("STOCK_RESEARCH_ACCESS_MODE", "workspace"), ("STOCK_RESEARCH_WORKSPACE_CONFIG", ""),
    ("COMMERCIAL_RESEARCH_MODE", "true"), ("COMMERCIAL_RESEARCH_MODE", "invalid"),
])
def test_private_read_and_write_denied_in_protected_modes(tmp_path, monkeypatch, mode, value):
    tracked = _add(tmp_path)
    _save(tmp_path, tracked, (_position(tracked[0]),))
    with pytest.raises(ValueError):
        sheet.load_positions("default", tracked, project_root=tmp_path)
    monkeypatch.setenv(mode, value)
    with pytest.raises(ValueError):
        _load(tmp_path, tracked)
    with pytest.raises(ValueError):
        _save(tmp_path, tracked, ())


@pytest.mark.parametrize("fault", ["damaged", "schema", "permissions", "symlink", "hardlink", "overflow"])
def test_unsafe_saved_positions_never_reopen_or_get_replaced(tmp_path, fault):
    tracked = _add(tmp_path)
    _save(tmp_path, tracked, (_position(tracked[0]),))
    path = _path(tmp_path)
    if fault == "damaged":
        path.write_text(path.read_text().replace("0.25", "0.75"))
    elif fault == "schema":
        packet = json.loads(path.read_text())
        packet.pop("sha256")
        packet["positions"][0]["extra"] = 1
        packet["sha256"] = sha256(sheet._json(packet)).hexdigest()
        path.write_text(json.dumps(packet))
    elif fault == "permissions":
        path.chmod(0o644)
    elif fault == "symlink":
        path.symlink_to(path.rename(path.with_suffix(".original")))
    elif fault == "hardlink":
        os.link(path, path.with_suffix(".link"))
    else:
        path.write_bytes(b"x" * 17000)
    before = path.read_bytes()
    with pytest.raises((ValueError, OSError)):
        _load(tmp_path, tracked)
    with pytest.raises((ValueError, OSError)):
        _save(tmp_path, tracked, ())
    assert path.read_bytes() == before


def test_one_concurrent_edit_wins_and_old_data_survives_failed_atomic_write(tmp_path, monkeypatch):
    tracked = _add(tmp_path)
    before = _load(tmp_path, tracked)

    def writer(quantity):
        try:
            return _save(tmp_path, tracked, (_position(tracked[0], quantity),), revision=before.revision)
        except ValueError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        saved = [result for result in pool.map(writer, (3, 4)) if result]
    assert saved == [_load(tmp_path, tracked)]

    def interrupted(*args, **kwargs):
        raise OSError("interrupted")

    monkeypatch.setattr(os, "replace", interrupted)
    with pytest.raises(OSError):
        _save(tmp_path, tracked, (_position(tracked[0], 5),), revision=saved[0].revision)
    assert _load(tmp_path, tracked) == saved[0]
    assert not list(_path(tmp_path).parent.glob("*.tmp"))


def _app():
    from pathlib import Path
    import streamlit as st
    from src.holdings_profile_ui import render_positions_editor
    from src.personal_research_list import load_research_list

    root = Path(st.session_state["root"])
    tracked = load_research_list("local", project_root=root)
    render_positions_editor(st, tracked, profile_key="local", project_root=root,
                            checks=st.session_state.get("test_checks"))


def _start(root):
    app = AppTest.from_function(_app, default_timeout=15)
    app.session_state["root"] = str(root)
    app.run()
    assert not app.exception
    return app


def test_editor_requires_explicit_submit_and_remembers_exact_quantities(tmp_path):
    tracked = _add(tmp_path)
    app = _start(tmp_path)
    app.text_input[0].set_value("1.23456789")
    app.text_input[1].set_value("0")
    assert not _path(tmp_path).exists()
    app.button[0].click().run()
    assert not app.exception and _load(tmp_path, tracked).positions == (_position(tracked[0], 1.23456789, 0),)
    reopened = _start(tmp_path)
    assert reopened.text_input[0].value == "1.23456789"
    reopened.text_input[1].set_value("")
    reopened.button[0].click().run()
    assert not reopened.exception and _load(tmp_path, tracked).positions[0].cost_basis is None


def test_editor_prevents_accidental_removal_and_malformed_inputs(tmp_path):
    tracked = _add(tmp_path)
    saved = _save(tmp_path, tracked, (_position(tracked[0]),), confirmed=False)
    app = _start(tmp_path)
    assert any("Provisional positions" in item.value for item in app.caption)
    for bad in ("", "-1", "0", "nan", "1e9999", "1e-9999", "2_5"):
        app.text_input[0].set_value(bad)
        app.button[0].click().run()
        assert not app.exception and app.error
        assert _load(tmp_path, tracked) == saved
    app.checkbox[0].check()
    app.button[0].click().run()
    assert not app.exception and not _load(tmp_path, tracked).positions


def test_editor_reconciles_only_by_explicit_removal_and_supports_thousands(tmp_path):
    tracked = _add(tmp_path)
    _save(tmp_path, tracked, (_position(tracked[0], 4),))
    remove_research_issuer("local", tracked[0].sec_cik, project_root=tmp_path)
    changed = _add(tmp_path, "FICT", "0000004321")
    app = _start(tmp_path)
    assert app.text_input[0].value == "" and app.warning and not app.button[0].disabled
    app.text_input[0].set_value("1,000.25")
    app.button[0].click().run()
    assert not app.exception and app.error and _load(tmp_path, changed).unmatched
    app.checkbox[0].check()
    app.button[0].click().run()
    updated = _load(tmp_path, changed)
    assert not app.exception and not updated.unmatched and updated.positions == (_position(changed[0], 1000.25),)


def test_stale_editor_does_not_overwrite_another_session(tmp_path):
    tracked = _add(tmp_path)
    _save(tmp_path, tracked, (_position(tracked[0]),))
    app = _start(tmp_path)
    app.text_input[0].set_value("7")
    other = _save(tmp_path, tracked, (_position(tracked[0], 50),))
    app.button[0].click().run()
    assert not app.exception and _load(tmp_path, tracked) == other
    assert app.text_input[0].value == "50"
