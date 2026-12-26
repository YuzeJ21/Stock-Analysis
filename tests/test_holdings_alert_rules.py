"""Private risk and P/E preferences must survive reopening without touching the shares."""
from hashlib import sha256
import json

import pytest

from src import holdings_alert_rules as rules
from src.holdings_profile import save_positions
from src.personal_research_list import _json
from test_holdings_events import KEY
from test_holdings_profile import _path


pytest_plugins = ("test_holdings_events",)
RISK = {"largest": "0", "top_two": "57.25", "drawdown": "18", "spy_beta": "1.345", "qqq_beta": "2"}
PE = {KEY: ("1.000001", "35.5")}


def _file(root):
    return _path(root).with_name(rules._FILE)


def test_only_explicit_edits_write_settings_and_stale_edits_are_rejected(tmp_path, sheet, portfolio):
    file = _file(tmp_path)
    original = _path(tmp_path).read_bytes()
    assert rules.load_rules(tmp_path) == ({}, {}, None) and not file.exists()
    rules.save_rules(tmp_path, sheet.revision, None, RISK, PE)
    risk, multiples, rev = rules.load_rules(tmp_path)
    assert (risk, multiples) == (RISK, PE)
    assert file.stat().st_mode & 0o777 == 0o600 and _path(tmp_path).read_bytes() == original
    data = file.read_bytes()
    assert b"shares" not in data and b"close" not in data
    with pytest.raises(ValueError):
        rules.save_rules(tmp_path, sheet.revision, None, {}, {})
    current = save_positions("local", portfolio[0], sheet.positions[1:], as_of="2026-12-14",
                             project_root=tmp_path, revision=sheet.revision)
    with pytest.raises(ValueError):
        rules.save_rules(tmp_path, sheet.revision, rev, {}, {})
    with pytest.raises(ValueError):
        rules.save_rules(tmp_path, current.revision, rev, {}, PE)
    assert file.read_bytes() == data
    rules.save_rules(tmp_path, current.revision, rev, {}, {})
    risk, multiples, rev = rules.load_rules(tmp_path)
    assert not risk and multiples == PE  # Dormant issuers cannot be edited as current holdings.
    rules.save_rules(tmp_path, current.revision, rev, {}, {}, remove_inactive=True)
    assert rules.load_rules(tmp_path)[:2] == ({}, {})


@pytest.mark.parametrize("risk,levels", [
    ({"top_two": "100.1"}, {}), ({"drawdown": "-10"}, {}), ({"largest": "20.001"}, {}),
    ({"spy_beta": "1.5555"}, {}), ({"anything": "2"}, {}), ({"qqq_beta": float("inf")}, {}),
    ({}, {KEY: (None, None)}), ({}, {KEY: ("3", "3.0")}), ({}, {KEY: ("5", "4")}),
    ({}, {KEY: ("0", None)}), ({}, {KEY: (None, "1e4")}), ({}, {KEY: ("1.1234567", None)}),
    ({}, {KEY: (None, "1000001")}), ({}, {("FICT", "0000009999"): ("1", "5")}),
])
def test_invalid_rules_or_reassigned_symbols_leave_settings_untouched(tmp_path, sheet, risk, levels):
    with pytest.raises(ValueError):
        rules.save_rules(tmp_path, sheet.revision, None, risk, levels)
    assert not _file(tmp_path).exists()


@pytest.mark.parametrize("fault", ["symlink", "content", "duplicate", "mode", "unknown", "invalid band"])
def test_never_replace_an_unverifiable_record(tmp_path, sheet, fault):
    file = _file(tmp_path)
    rules.save_rules(tmp_path, sheet.revision, None, RISK, PE)
    if fault == "symlink":
        file.rename(file.with_suffix(".original"))
        file.symlink_to(file.with_suffix(".original"))
    elif fault == "mode":
        file.chmod(0o644)
    elif fault == "content":
        file.write_bytes(file.read_bytes().replace(b"57.25", b"11.25"))
    else:
        raw = json.loads(file.read_bytes())
        raw.pop("sha256")
        if fault == "duplicate":
            raw["bands"] *= 2
        elif fault == "unknown":
            raw["extra"] = True
        else:
            raw["bands"][0][-1] = "0.5"
        file.write_bytes(_json(dict(raw, sha256=sha256(_json(raw)).hexdigest())))
    before = file.read_bytes()
    with pytest.raises(ValueError):
        rules.load_rules(tmp_path)
    with pytest.raises(ValueError):
        rules.save_rules(tmp_path, sheet.revision, None, {}, {})
    assert file.read_bytes() == before


def test_protected_modes_cannot_read_private_alerts(tmp_path, sheet, monkeypatch):
    rules.save_rules(tmp_path, sheet.revision, None, RISK, PE)
    _, _, revision = rules.load_rules(tmp_path)
    monkeypatch.setattr(rules, "positions_enabled", lambda _: False)
    with pytest.raises(ValueError):
        rules.load_rules(tmp_path)
    with pytest.raises(ValueError):
        rules.save_rules(tmp_path, sheet.revision, revision, {}, {})
