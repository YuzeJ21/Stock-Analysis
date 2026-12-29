"""Owner baselines follow a registered question as a fictional portfolio changes."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from src import holdings_question_history as store
from src.holdings_business_question import parse
from test_holdings_profile import _add, _path, _position, _save

_QUESTION = "Did revenue rise and operating margin fall YoY?"
_OTHER = "Did net income fall QoQ?"


def _sheet(tmp_path, monkeypatch):
    start = datetime(2026, 1, 5, tzinfo=timezone.utc)
    times = (start + timedelta(seconds=i) for i in range(100))
    monkeypatch.setattr(store, "_now", lambda: next(times))
    _add(tmp_path)
    tracked = _add(tmp_path, "MOCK", "0000005678")
    profile = _save(tmp_path, tracked, tuple(_position(i, 12.345) for i in tracked), as_of="2025-11-15")
    first, second = profile.positions
    results = (store.Result(*first.identity, "Matches", "2025-09-30", "a"*64),
               store.Result(*second.identity, "Unknown", "", "b"*64))
    return tracked, profile, results


def test_follow_two_questions_replace_one_baseline_and_stop_only_the_other(tmp_path, monkeypatch):
    tracked, profile, results = _sheet(tmp_path, monkeypatch)
    raw = "Where did revenue grow while operating margin declined year over year?"
    assert store.canonical(parse(raw)) == _QUESTION
    assert store.canonical(parse("Net income fell sequentially.")) == _OTHER
    assert store.active(tmp_path) == ({}, None)
    store.save(tmp_path, profile.revision, None, None, _QUESTION, results)
    _, revision = store.history(tmp_path)
    store.save(tmp_path, profile.revision, revision, None, _OTHER, results)
    both, revision = store.active(tmp_path)
    assert set(both) == {_QUESTION, _OTHER}
    sheet = _save(tmp_path, tracked, profile.positions[:1], as_of="2025-12-01")
    changed = (replace(results[0], status="Counterexample", evidence="c"*64),)
    store.save(tmp_path, sheet.revision, revision, None, _QUESTION, changed)
    _, revision = store.active(tmp_path)
    store.save(tmp_path, sheet.revision, revision, None, _OTHER, ())
    current, _ = store.active(tmp_path)
    history, _ = store.history(tmp_path)
    assert current == {_QUESTION: history[2]}
    assert [row.results for row in history] == [results, results, changed, ()]
    private = _path(tmp_path).with_name(store._FILE)
    assert private.stat().st_mode & 0o777 == 0o600
    assert raw not in private.read_text() and "12.345" not in private.read_text()


def test_invalid_or_stale_results_never_replace_a_followed_question(tmp_path, monkeypatch):
    tracked, profile, results = _sheet(tmp_path, monkeypatch)
    store.save(tmp_path, profile.revision, None, None, _QUESTION, results)
    before, version = store.history(tmp_path)

    def rejected(rows, question=_QUESTION, sheet=profile.revision, revision=version, cache=None):
        with pytest.raises(ValueError):
            store.save(tmp_path, sheet, revision, cache, question, rows)

    rejected((), question=_OTHER)
    rejected((), cache=("stale",))
    rejected((), revision=None)
    rejected(results[::-1])
    rejected(results[:1])
    rejected((results[0], results[0]))
    rejected((results[0], replace(results[1], sec_cik="0000008765")))
    rejected((results[0], replace(results[1], end="2028-01-01")))
    rejected(results, question="Did revenue grow YoY?")
    rejected(results, question="Private explanation")
    for bad in (dict(evidence="private note"), dict(status="Maybe"), dict(end=""), dict(end="2025-02-30")):
        with pytest.raises(ValueError):
            replace(results[0], **bad)
    unconfirmed = _save(tmp_path, tracked, profile.positions, as_of=profile.as_of, confirmed=False)
    rejected(())
    rejected((), sheet=unconfirmed.revision)
    assert store.history(tmp_path) == (before, version)
    monkeypatch.setattr(store, "positions_enabled", lambda _: False)
    with pytest.raises(ValueError):
        store.active(tmp_path)


def test_restore_verifies_the_optional_question_history(tmp_path, monkeypatch):
    from src.local_profile_recovery import _verify_positions

    _, profile, results = _sheet(tmp_path, monkeypatch)
    store.save(tmp_path, profile.revision, None, None, _QUESTION, results)
    assert _verify_positions(tmp_path)[0] == len(profile.history)
    path = _path(tmp_path).with_name(store._FILE)
    path.write_bytes(path.read_bytes().replace(b"Matches", b"Unknown"))
    with pytest.raises(ValueError):
        _verify_positions(tmp_path)
