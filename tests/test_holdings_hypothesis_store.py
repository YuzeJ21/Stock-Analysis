"""Private business hypotheses use synthetic issuer identities and a temporary owner directory."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json

import pytest

from src import holdings_hypothesis_store as store
from src.personal_research_list import _json, remove_research_issuer
from test_holdings_profile import _add, _load, _path, _position, _save


QUESTION = "Infrastructure spending across holdings"
EVENT = "Cloud investment slows."
A = store.HypothesisLink("AAA", "0000000001", "Lower costs.", "Spending rises.", "a" * 64)
B = store.HypothesisLink("BBB", "0000000002", "Fewer orders.", "Bookings rise.", "b" * 64)


@pytest.fixture
def owner(tmp_path):
    for link in (A, B):
        _add(tmp_path, *link.identity)
    tracked = _add(tmp_path, "CCC", "0000000003")
    profile = _save(tmp_path, tracked, tuple(_position(i, 3, 40) for i in tracked))
    return tracked, profile, _path(tmp_path).with_name(store._FILE)


def _append(root, profile, links=(B, A), *, revision=None, event=EVENT):
    return store.save_hypothesis(root, QUESTION, event, links, profile_revision=profile.revision, revision=revision)


def test_reopen_only_owner_reasoning_and_issuer_fingerprints_across_position_and_evidence_changes(
        tmp_path, owner, monkeypatch):
    tracked, profile, path = owner
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(store, "_now", lambda: now)
    assert store.load_hypotheses(tmp_path) == ((), None)
    first = _append(tmp_path, profile)
    assert first.links == (A, B) and first.saved_at == now.isoformat()
    rows, revision = store.load_hypotheses(tmp_path)
    assert rows == (first,) and revision and path.stat().st_mode & 0o777 == 0o600
    packet = json.loads(path.read_bytes())
    assert packet["entries"] == [dict(question=QUESTION, event=EVENT, links=[vars(A), vars(B)], saved_at=first.saved_at)]
    assert _load(tmp_path, tracked) == profile
    now += timedelta(days=1)
    updated = _save(tmp_path, tracked, (_position(tracked[1]), _position(tracked[0], 8)))
    assert store.load_hypotheses(tmp_path) == (rows, revision)
    with pytest.raises(ValueError):
        _append(tmp_path, updated, (A, B), revision=revision)
    changed = replace(B, evidence_sha256="c" * 64)
    second = _append(tmp_path, updated, (changed, A), revision=revision)
    assert second.links == (A, changed)
    assert store.load_hypotheses(tmp_path)[0] == (first, second)
    before = path.read_bytes()
    now += timedelta(days=1)
    with pytest.raises(ValueError):
        _append(tmp_path, updated, revision=revision, event="A concurrent edit.")
    assert path.read_bytes() == before


def test_save_rechecks_confirmed_sheet_exact_membership_and_private_mode(tmp_path, owner, monkeypatch):
    tracked, profile, path = owner
    provisional = _save(tmp_path, tracked, profile.positions, confirmed=False)
    with pytest.raises(ValueError):
        _append(tmp_path, provisional)
    latest = _save(tmp_path, tracked, profile.positions)
    with pytest.raises(ValueError):
        _append(tmp_path, profile)
    with pytest.raises(ValueError):
        _append(tmp_path, latest, (A, replace(B, sec_cik="0000000009")))
    remaining = remove_research_issuer("local", "0000000003", project_root=tmp_path)
    unmatched = _load(tmp_path, remaining)
    assert unmatched.unmatched
    with pytest.raises(ValueError):
        _append(tmp_path, unmatched)
    monkeypatch.setenv("COMMERCIAL_RESEARCH_MODE", "true")
    with pytest.raises(ValueError):
        store.load_hypotheses(tmp_path)
    with pytest.raises(ValueError):
        _append(tmp_path, latest)
    assert not path.exists()


def test_reject_ambiguous_links_and_non_displayable_owner_inputs(tmp_path, owner):
    _, profile, path = owner
    for fields in (dict(ticker="aaa"), dict(sec_cik="0"), dict(role=" "), dict(test="a\nb"),
                   dict(evidence_sha256="X" * 64), dict(evidence_sha256="a" * 63)):
        with pytest.raises(ValueError):
            replace(A, **fields)
    for links in ((A,), [A, B], (A, vars(B)), (A, A), (A, replace(B, ticker=A.ticker)),
                  (A, replace(B, sec_cik=A.sec_cik))):
        with pytest.raises(ValueError):
            _append(tmp_path, profile, links)
    for event in ("", " padded", "x" * 241, 5):
        with pytest.raises(ValueError):
            _append(tmp_path, profile, event=event)
    assert not path.exists()


def test_reject_corrupt_unsafe_or_malformed_history_without_replacing_it(tmp_path, owner):
    _, profile, path = owner
    _append(tmp_path, profile)
    original = path.read_bytes()
    path.chmod(0o644)
    with pytest.raises(ValueError):
        store.load_hypotheses(tmp_path)
    path.chmod(0o600)
    for links in ([vars(B), vars(A)], [vars(A)] * 2, [vars(A), dict(vars(B), shares=10)],
                  [vars(A), dict(vars(B), role=None)]):
        packet = json.loads(original)
        del packet["sha256"]
        packet["entries"][0]["links"] = links
        bad = _json(dict(packet, sha256=sha256(_json(packet)).hexdigest()))
        path.write_bytes(bad)
        with pytest.raises(ValueError):
            store.load_hypotheses(tmp_path)
        with pytest.raises(ValueError):
            _append(tmp_path, profile)
        assert path.read_bytes() == bad
    path.write_bytes(original.replace(b"Cloud", b"Other"))
    with pytest.raises(ValueError):
        store.load_hypotheses(tmp_path)
